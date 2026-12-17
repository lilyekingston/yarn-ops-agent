"""Deterministic rules that decide whether the agent's proposed action may run.

No AI here: plain Python reads runbook.yaml and returns a decision.
The agent can propose anything; only this code decides what happens.
"""

from dataclasses import dataclass

import yaml

from src.pipeline.db import PROJECT_ROOT

RUNBOOK_FILE = PROJECT_ROOT / "config" / "runbook.yaml"


@dataclass
class Decision:
    allowed: bool
    needs_approval: bool
    reason: str


def load_runbook() -> dict:
    return yaml.safe_load(RUNBOOK_FILE.read_text())


def evaluate(proposal: dict, event: dict, prior_retries: int, runbook: dict) -> Decision:
    action = proposal.get("proposed_action")
    rules = runbook["actions"].get(action)

    if rules is None:
        return Decision(False, False, f"'{action}' is not in the runbook")

    if event.get("status") != "open":
        return Decision(False, False, f"event is already {event.get('status')}")

    if action == "retry_run":
        allowed_checks = rules.get("allowed_for_checks")
        if allowed_checks and event["check_name"] not in allowed_checks:
            return Decision(False, False,
                            f"retry_run is not allowed for {event['check_name']} events")

        error_type = (event.get("details") or {}).get("error_type")
        if error_type in rules.get("blocked_error_types", []):
            return Decision(False, False, f"retry_run is blocked for {error_type}")

        if prior_retries >= rules.get("max_per_event", 1):
            return Decision(False, False,
                            f"retry limit reached ({prior_retries} of {rules['max_per_event']})")

    needs_approval = not rules.get("auto_approve", False)
    reason = "runbook requires human approval" if needs_approval else "allowed by runbook"

    threshold = runbook["agent"]["min_confidence_for_auto"]
    if proposal.get("confidence", 0) < threshold:
        needs_approval = True
        reason = f"confidence {proposal.get('confidence')} is below {threshold}"

    return Decision(True, needs_approval, reason)