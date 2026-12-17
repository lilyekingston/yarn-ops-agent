"""Data quality checks.

Each check is a pure function: it takes numbers or records plus thresholds
and returns a list of Events. No database access happens here, which makes
every check easy to test with fake data.
"""

from dataclasses import dataclass, field
from datetime import date
from statistics import mean


@dataclass
class Event:
    check_name: str
    severity: str          # "info", "warning", or "critical"
    message: str
    details: dict = field(default_factory=dict)


# ---------- Row count ----------

def check_row_count(current: int, history: list[int], max_drop_pct: float,
                    min_history: int = 3) -> list[Event]:
    """Alarm if this run fetched far fewer records than recent runs."""
    if current == 0:
        return [Event("row_count", "critical", "Run fetched 0 records",
                      {"current": 0, "history": history})]

    if len(history) < min_history:
        return []  # not enough past runs to know what "normal" is

    avg = mean(history)
    if avg == 0:
        return []

    drop_pct = round((avg - current) / avg * 100, 1)
    if drop_pct > max_drop_pct:
        return [Event(
            "row_count", "warning",
            f"Fetched {current} records, {drop_pct}% below the recent average of {avg:.0f}",
            {"current": current, "recent_average": round(avg, 1), "drop_pct": drop_pct,
             "threshold_pct": max_drop_pct, "history": history},
        )]
    return []


# ---------- Null rate ----------

def _is_empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def check_null_rates(records: list[dict], limits_pct: dict[str, float]) -> list[Event]:
    """Alarm if too many records are missing an important field."""
    if not records:
        return []

    events = []
    for field_name, max_pct in limits_pct.items():
        empty = sum(1 for r in records if _is_empty(r.get(field_name)))
        pct = round(empty / len(records) * 100, 1)
        if pct > max_pct:
            events.append(Event(
                "null_rate", "warning",
                f"{pct}% of records have no {field_name} (limit {max_pct}%)",
                {"field": field_name, "empty": empty, "total": len(records),
                 "pct": pct, "threshold_pct": max_pct},
            ))
    return events


# ---------- Schema drift ----------

def check_schema_drift(current_fields: set[str], baseline_fields: set[str] | None,
                       required: list[str]) -> list[Event]:
    """Alarm if the API's fields changed compared to the last good run."""
    events = []

    missing_required = sorted(set(required) - current_fields)
    if missing_required:
        events.append(Event(
            "schema_drift", "critical",
            f"Required fields missing from response: {', '.join(missing_required)}",
            {"missing_required": missing_required},
        ))

    if baseline_fields:
        removed = sorted(baseline_fields - current_fields - set(required))
        added = sorted(current_fields - baseline_fields)
        if removed:
            events.append(Event(
                "schema_drift", "warning",
                f"Fields no longer returned: {', '.join(removed)}",
                {"removed": removed},
            ))
        if added:
            events.append(Event(
                "schema_drift", "info",
                f"New fields appeared: {', '.join(added)}",
                {"added": added},
            ))
    return events


# ---------- Freshness ----------

def months_between(earlier: date, later: date) -> int:
    return (later.year - earlier.year) * 12 + (later.month - earlier.month)


def check_freshness(series_id: str, latest_obs: date | None, today: date,
                    max_months_behind: int) -> list[Event]:
    """Alarm if a monthly series hasn't published recent data."""
    if latest_obs is None:
        return [Event("freshness", "critical", f"No data stored for {series_id}",
                      {"series_id": series_id})]

    behind = months_between(latest_obs, today)
    if behind > max_months_behind:
        return [Event(
            "freshness", "warning",
            f"{series_id}: newest value is for {latest_obs:%B %Y}, "
            f"{behind} months behind (limit {max_months_behind})",
            {"series_id": series_id, "latest_obs_date": latest_obs.isoformat(),
             "months_behind": behind, "threshold_months": max_months_behind,
             "checked_on": today.isoformat()},
        )]
    return []


# ---------- Revisions ----------

def check_revisions(revisions: list[dict]) -> list[Event]:
    """One info event per value that changed since we last stored it.

    Each revision dict has: series_id, obs_date, old_value, new_value, realtime_start.
    """
    events = []
    for r in revisions:
        events.append(Event(
            "revision", "info",
            f"{r['series_id']} {r['obs_date']:%B %Y} revised from "
            f"{r['old_value']} to {r['new_value']}",
            {"series_id": r["series_id"],
             "obs_date": r["obs_date"].isoformat(),
             "old_value": float(r["old_value"]) if r["old_value"] is not None else None,
             "new_value": float(r["new_value"]) if r["new_value"] is not None else None,
             "revised_on": r["realtime_start"].isoformat()},
        ))
    return events