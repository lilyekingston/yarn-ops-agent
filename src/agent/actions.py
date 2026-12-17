"""The only actions the agent can cause. Each one is plain, predictable code."""

from psycopg.types.json import Jsonb  # noqa: F401  (kept for future actions)

from src.pipeline.db import PROJECT_ROOT, get_connection

ISSUES_DIR = PROJECT_ROOT / "issues"


def _set_status(event_id: int, status: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """UPDATE events SET status = %s,
                      resolved_at = CASE WHEN %s = 'resolved' THEN now() ELSE resolved_at END
               WHERE event_id = %s""",
            (status, status, event_id),
        )


def retry_run(event: dict, diagnosis: dict) -> dict:
    """Rerun the pipeline. If the rerun is clean, mark the event resolved."""
    from src.pipeline.runner import run_source  # imported here to avoid a circular import

    new_events = run_source(event["source"])
    still_failing = [e for e in new_events if e.severity in ("warning", "critical")]
    if not still_failing:
        _set_status(event["event_id"], "resolved")
    return {
        "retried_source": event["source"],
        "new_events": [f"[{e.severity}] {e.check_name}: {e.message}" for e in new_events],
        "resolved": not still_failing,
    }


def acknowledge_event(event: dict, diagnosis: dict) -> dict:
    _set_status(event["event_id"], "acknowledged")
    return {"acknowledged": event["event_id"], "note": diagnosis.get("note")}


def open_issue(event: dict, diagnosis: dict) -> dict:
    """Write an issue for a human. (Phase 6 will send this to GitHub Issues.)"""
    ISSUES_DIR.mkdir(exist_ok=True)
    path = ISSUES_DIR / f"event_{event['event_id']}.md"
    evidence = "\n".join(f"- {e}" for e in diagnosis.get("evidence", []))
    path.write_text(
        f"# [{event['severity'].upper()}] {event['source']}: {event['check_name']}\n\n"
        f"**Event:** {event['message']}\n\n"
        f"## Diagnosis\n{diagnosis.get('root_cause')}\n\n"
        f"**Category:** {diagnosis.get('category')}  \n"
        f"**Confidence:** {diagnosis.get('confidence')}\n\n"
        f"## Evidence\n{evidence}\n\n"
        f"## Notes\n{diagnosis.get('note')}\n"
    )
    _set_status(event["event_id"], "acknowledged")
    return {"issue_file": str(path.relative_to(PROJECT_ROOT))}


def pause_source(event: dict, diagnosis: dict) -> dict:
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO paused_sources (source, reason, event_id) VALUES (%s, %s, %s)
               ON CONFLICT (source) DO UPDATE
               SET reason = EXCLUDED.reason, event_id = EXCLUDED.event_id, paused_at = now()""",
            (event["source"], diagnosis.get("root_cause"), event["event_id"]),
        )
    _set_status(event["event_id"], "acknowledged")
    return {"paused": event["source"]}


ACTIONS = {
    "retry_run": retry_run,
    "acknowledge_event": acknowledge_event,
    "open_issue": open_issue,
    "pause_source": pause_source,
}


def run(name: str, event: dict, diagnosis: dict) -> dict:
    return ACTIONS[name](event, diagnosis)