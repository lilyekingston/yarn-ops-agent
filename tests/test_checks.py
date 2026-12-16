"""Tests for data quality checks, using small fake inputs."""

from datetime import date

from src.pipeline.checks import (
    check_freshness,
    check_null_rates,
    check_revisions,
    check_row_count,
    check_schema_drift,
)


# ----- Row count -----

def test_row_count_normal():
    assert check_row_count(200, [200, 195, 205], max_drop_pct=30) == []


def test_row_count_big_drop_is_warning():
    events = check_row_count(100, [200, 200, 200], max_drop_pct=30)
    assert len(events) == 1
    assert events[0].severity == "warning"
    assert events[0].details["drop_pct"] == 50.0


def test_row_count_zero_is_critical():
    events = check_row_count(0, [], max_drop_pct=30)
    assert events[0].severity == "critical"


def test_row_count_waits_for_history():
    assert check_row_count(10, [200], max_drop_pct=30, min_history=3) == []


# ----- Null rate -----

def test_null_rate_at_limit_is_ok():
    records = [{"yarn_weight": {"name": "DK"}}] * 19 + [{"yarn_weight": None}]  # 5%
    assert check_null_rates(records, {"yarn_weight": 5}) == []


def test_null_rate_over_limit():
    records = [{"yarn_fibers": [{"fiber": "Wool"}]}] * 18 + [{"yarn_fibers": []}] * 2  # 10%
    events = check_null_rates(records, {"yarn_fibers": 5})
    assert len(events) == 1
    assert events[0].details["field"] == "yarn_fibers"
    assert events[0].details["pct"] == 10.0


# ----- Schema drift -----

def test_missing_required_field_is_critical():
    events = check_schema_drift({"id", "name"}, None, ["id", "name", "yarn_weight"])
    assert events[0].severity == "critical"
    assert "yarn_weight" in events[0].details["missing_required"]


def test_removed_and_added_fields():
    events = check_schema_drift(
        current_fields={"id", "name", "brand_new_field"},
        baseline_fields={"id", "name", "wpi"},
        required=["id", "name"],
    )
    severities = {e.severity: e for e in events}
    assert severities["warning"].details["removed"] == ["wpi"]
    assert severities["info"].details["added"] == ["brand_new_field"]


def test_no_drift():
    fields = {"id", "name", "yarn_weight"}
    assert check_schema_drift(fields, fields, ["id"]) == []


# ----- Freshness -----

def test_fresh_data_is_ok():
    assert check_freshness("PCU313313", date(2026, 10, 1), date(2026, 12, 16), 2) == []


def test_stale_data_is_warning():
    events = check_freshness("PCU313313", date(2026, 8, 1), date(2026, 12, 16), 2)
    assert events[0].severity == "warning"
    assert events[0].details["months_behind"] == 4


def test_no_data_is_critical():
    events = check_freshness("PCU313313", None, date(2026, 12, 16), 2)
    assert events[0].severity == "critical"


# ----- Revisions -----

def test_revision_event():
    events = check_revisions([{
        "series_id": "PCU313313",
        "obs_date": date(2025, 6, 1),
        "old_value": 171.2,
        "new_value": 171.6,
        "realtime_start": date(2025, 10, 15),
    }])
    assert len(events) == 1
    assert events[0].severity == "info"
    assert "revised from 171.2 to 171.6" in events[0].message