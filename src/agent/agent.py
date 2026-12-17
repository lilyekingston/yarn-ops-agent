"""The on-call agent.

Investigates an event with read-only tools, submits a structured diagnosis,
then - only if the guardrails allow it - takes one runbook action.

Usage:
    python -m src.agent.agent 42             # one event, ask before risky actions
    python -m src.agent.agent --open         # up to 5 open events
    python -m src.agent.agent 42 --approve no
"""

import argparse
import json
import uuid

import anthropic
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

from src.agent import actions
from src.agent.guardrails import evaluate, load_runbook
from src.agent.tools import TOOL_SCHEMAS, execute_tool, get_event
from src.pipeline.db import get_connection

load_dotenv()

SYSTEM_PROMPT = """You are an on-call data reliability engineer for a small data platform with two pipelines:
- ravelry_yarns: pulls about 200 popular yarns from the Ravelry REST API, validates them, and loads them into Postgres.
- fred: pulls monthly textile Producer Price Index series from the FRED API and stores every published version of each value.

Data quality checks raise events: run_failed, row_count, null_rate, schema_drift, freshness, revision.

Your job: investigate ONE event, find the ROOT CAUSE, and recommend ONE action from the runbook.

How to work:
- Start with get_event. Look at the other events from the same run: one root cause often triggers several alarms. Identify the cause, not just the symptoms.
- Use get_recent_runs to see whether the problem is new or recurring.
- Base conclusions on concrete evidence from tool results (numbers, field names, error messages). Do not guess.
- Be efficient: 2-5 tool calls are usually enough.
- When done, call submit_diagnosis exactly once.

Choosing an action:
- Transient problems (rate limits, server errors, network issues) -> retry_run.
- Problems needing a human or a code change (bad credentials, upstream schema changes, systematically bad data) -> open_issue.
- Expected or harmless events (normal data revisions, new optional fields) -> acknowledge_event.
- pause_source only if continuing to run would cause harm, such as loading corrupted data. It always needs human approval.

Be honest about confidence. Below 0.7, a human will review your recommendation."""

CATEGORIES = [
    "credentials", "rate_limit", "upstream_schema_change", "upstream_data_quality",
    "partial_data", "late_release", "data_revision", "transient_error", "unknown",
]


def submit_tool(runbook: dict) -> dict:
    return {
        "name": "submit_diagnosis",
        "description": "Submit your final diagnosis and recommended action. Call exactly once.",
        "input_schema": {
            "type": "object",
            "properties": {
                "root_cause": {"type": "string", "description": "One or two sentences: what actually went wrong."},
                "category": {"type": "string", "enum": CATEGORIES},
                "evidence": {"type": "array", "items": {"type": "string"},
                             "description": "Specific facts from tool results supporting the root cause."},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "proposed_action": {"type": "string", "enum": list(runbook["actions"])},
                "action_reason": {"type": "string"},
                "note": {"type": "string", "description": "Text for the issue body or acknowledgement note."},
            },
            "required": ["root_cause", "category", "evidence", "confidence",
                         "proposed_action", "action_reason", "note"],
        },
    }


def runbook_summary(runbook: dict) -> str:
    lines = []
    for name, rules in runbook["actions"].items():
        approval = "auto-approved" if rules.get("auto_approve") else "needs human approval"
        extra = ""
        if rules.get("allowed_for_checks"):
            extra += f" Only for: {', '.join(rules['allowed_for_checks'])}."
        if rules.get("blocked_error_types"):
            extra += f" Never for: {', '.join(rules['blocked_error_types'])}."
        lines.append(f"- {name} ({rules.get('risk')} risk, {approval}): {rules['description']}{extra}")
    return "\n".join(lines)


def log_step(session_id, event_id, step, kind, name=None, input=None, output=None) -> None:
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO agent_actions (session_id, event_id, step, kind, name, input, output)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (session_id, event_id, step, kind, name,
             Jsonb(input) if input is not None else None,
             Jsonb(output) if output is not None else None),
        )


def _parse(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return {"text": text[:2000]}


# ---------- Investigation loop ----------

def investigate(event_id: int, runbook: dict, session_id: str) -> dict:
    client = anthropic.Anthropic()
    cfg = runbook["agent"]
    tools = TOOL_SCHEMAS + [submit_tool(runbook)]
    messages = [{
        "role": "user",
        "content": f"Investigate event {event_id}.\n\nRunbook actions you may propose:\n"
                   f"{runbook_summary(runbook)}",
    }]
    step = 0

    while True:
        out_of_budget = step >= cfg["max_tool_calls"]
        extra = {"tool_choice": {"type": "tool", "name": "submit_diagnosis"}} if out_of_budget else {}

        resp = client.messages.create(
            model=cfg["model"], max_tokens=1500, system=SYSTEM_PROMPT,
            tools=tools, messages=messages, **extra,
        )
        messages.append({"role": "assistant", "content": resp.content})
        tool_uses = [b for b in resp.content if b.type == "tool_use"]

        if not tool_uses:
            step += 1  # counts against the budget, so this can't loop forever
            messages.append({"role": "user",
                             "content": "Continue investigating with a tool, or call submit_diagnosis."})
            continue

        results = []
        for tu in tool_uses:
            if tu.name == "submit_diagnosis":
                log_step(session_id, event_id, step + 1, "diagnosis", tu.name, output=tu.input)
                return dict(tu.input)

            step += 1
            print(f"  [{step}] {tu.name}({json.dumps(tu.input)})")
            out = execute_tool(tu.name, tu.input)
            log_step(session_id, event_id, step, "tool_call", tu.name, tu.input, _parse(out))
            results.append({"type": "tool_result", "tool_use_id": tu.id, "content": out})

        if step >= cfg["max_tool_calls"]:
            results.append({"type": "text",
                            "text": "Tool budget reached. Call submit_diagnosis now with what you know."})
        messages.append({"role": "user", "content": results})


# ---------- Respond: investigate -> guardrails -> act ----------

def ask_approval(action: str, reason: str, mode: str) -> bool:
    if mode == "yes":
        return True
    if mode == "no":
        return False
    answer = input(f"\n  Approval needed for {action} ({reason}). Approve? [y/N] ")
    return answer.strip().lower() == "y"


def respond(event_id: int, runbook: dict, approve_mode: str = "ask") -> None:
    session_id = uuid.uuid4().hex[:8]
    info = get_event(event_id)
    if "error" in info:
        print(info["error"])
        return
    event = info["event"]
    if event["status"] != "open":
        print(f"Event {event_id} is already {event['status']}. Skipping.")
        return

    print(f"\n=== Event {event_id}: [{event['severity'].upper()}] {event['message']} ===")
    print(f"Session {session_id}. Investigating...")

    diagnosis = investigate(event_id, runbook, session_id)

    print(f"\n  Root cause: {diagnosis['root_cause']}")
    print(f"  Category:   {diagnosis['category']}  (confidence {diagnosis['confidence']})")
    for item in diagnosis["evidence"]:
        print(f"    - {item}")
    print(f"  Proposed:   {diagnosis['proposed_action']}: {diagnosis['action_reason']}")

    with get_connection() as conn:
        prior_retries = conn.execute(
            "SELECT count(*) FROM agent_actions WHERE event_id = %s "
            "AND kind = 'action' AND name = 'retry_run'",
            (event_id,),
        ).fetchone()[0]

    decision = evaluate(diagnosis, event, prior_retries, runbook)
    action = diagnosis["proposed_action"]

    if not decision.allowed:
        print(f"\n  BLOCKED by guardrails: {decision.reason}. Escalating to a human.")
        log_step(session_id, event_id, 0, "guardrail_block", action,
                 input=diagnosis, output={"reason": decision.reason})
        diagnosis = {**diagnosis, "note": f"The agent proposed {action}, but the runbook blocked it "
                                          f"({decision.reason}).\n\n{diagnosis['note']}"}
        action = "open_issue"

    elif decision.needs_approval:
        approved = ask_approval(action, decision.reason, approve_mode)
        log_step(session_id, event_id, 0, "approval", action,
                 input={"reason": decision.reason}, output={"approved": approved})
        if not approved:
            print("  Not approved. Event left open for a human.")
            return

    result = actions.run(action, event, diagnosis)
    log_step(session_id, event_id, 0, "action", action, input=diagnosis, output=result)
    print(f"\n  ACTION {action}: {json.dumps(result, default=str)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the on-call agent")
    parser.add_argument("event_id", nargs="?", type=int)
    parser.add_argument("--open", action="store_true", help="handle up to 5 open events")
    parser.add_argument("--approve", choices=["ask", "yes", "no"], default="ask")
    args = parser.parse_args()

    runbook = load_runbook()

    if args.open:
        with get_connection() as conn:
            ids = [r[0] for r in conn.execute(
                "SELECT event_id FROM events WHERE status = 'open' ORDER BY event_id DESC LIMIT 5"
            ).fetchall()]
        if not ids:
            print("No open events.")
        for event_id in ids:
            respond(event_id, runbook, args.approve)
    elif args.event_id:
        respond(args.event_id, runbook, args.approve)
    else:
        parser.error("give an event_id or --open")


if __name__ == "__main__":
    main()