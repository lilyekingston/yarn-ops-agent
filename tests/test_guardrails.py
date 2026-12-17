"""Guardrail tests: the AI's proposals must not get past these rules."""

from src.agent.guardrails import evaluate

RUNBOOK = {
    "agent": {"min_confidence_for_auto": 0.7},
    "actions": {
        "retry_run": {"auto_approve": True, "max_per_event": 2,
                      "allowed_for_checks": ["run_failed", "row_count"],
                      "blocked_error_types": ["AuthError"]},
        "open_issue": {"auto_approve": True},
        "pause_source": {"auto_approve": False},
    },
}


def event(check="run_failed", error_type="RateLimitError", status="open"):
    return {"check_name": check, "status": status, "details": {"error_type": error_type}}


def proposal(action, confidence=0.9):
    return {"proposed_action": action, "confidence": confidence}


def test_retry_rate_limit_is_allowed():
    d = evaluate(proposal("retry_run"), event(), 0, RUNBOOK)
    assert d.allowed and not d.needs_approval


def test_retry_auth_error_is_blocked():
    d = evaluate(proposal("retry_run"), event(error_type="AuthError"), 0, RUNBOOK)
    assert not d.allowed and "AuthError" in d.reason


def test_retry_schema_drift_is_blocked():
    d = evaluate(proposal("retry_run"), event(check="schema_drift"), 0, RUNBOOK)
    assert not d.allowed


def test_retry_limit():
    d = evaluate(proposal("retry_run"), event(), 2, RUNBOOK)
    assert not d.allowed and "limit" in d.reason


def test_unknown_action_is_blocked():
    d = evaluate(proposal("delete_everything"), event(), 0, RUNBOOK)
    assert not d.allowed


def test_high_risk_action_needs_approval():
    d = evaluate(proposal("pause_source"), event(), 0, RUNBOOK)
    assert d.allowed and d.needs_approval


def test_low_confidence_needs_approval():
    d = evaluate(proposal("open_issue", confidence=0.4), event(), 0, RUNBOOK)
    assert d.allowed and d.needs_approval


def test_closed_event_is_blocked():
    d = evaluate(proposal("open_issue"), event(status="resolved"), 0, RUNBOOK)
    assert not d.allowed