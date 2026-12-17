"""Read-only tools the agent uses to investigate an event.

Every tool opens a READ-ONLY database connection, so Postgres itself
blocks any attempt to change data, no matter what the agent asks for.
Test metadata (chaos_scenario) is hidden so the agent can't see the answer.
"""

import json
import re
from datetime import date

import psycopg
from psycopg.rows import dict_row

from src.pipeline.checks import months_between
from src.pipeline.db import get_connection

RUN_COLUMNS = """run_id, source, started_at, finished_at, status, records_fetched,
                 records_valid, records_quarantined, error_type, error_message"""


def _conn():
    conn = get_connection()
    conn.read_only = True          # enforced by Postgres, not just by our code
    conn.row_factory = dict_row    # rows come back as dicts
    return conn


# ---------- Tools ----------

def get_event(event_id: int) -> dict:
    with _conn() as conn:
        event = conn.execute(
            """SELECT event_id, created_at, source, run_id, check_name, severity,
                      message, details, status
               FROM events WHERE event_id = %s""",
            (event_id,),
        ).fetchone()
        if not event:
            return {"error": f"No event with id {event_id}"}

        run, related = None, []
        if event["run_id"]:
            run = conn.execute(f"SELECT {RUN_COLUMNS} FROM pipeline_runs WHERE run_id = %s",
                               (event["run_id"],)).fetchone()
            related = conn.execute(
                """SELECT event_id, check_name, severity, message FROM events
                   WHERE run_id = %s AND event_id <> %s ORDER BY event_id""",
                (event["run_id"], event_id),
            ).fetchall()

    return {"event": event, "run": run, "other_events_same_run": related}


def get_recent_runs(source: str, limit: int = 10) -> dict:
    with _conn() as conn:
        runs = conn.execute(
            f"SELECT {RUN_COLUMNS} FROM pipeline_runs WHERE source = %s "
            "ORDER BY run_id DESC LIMIT %s",
            (source, min(limit, 20)),
        ).fetchall()
    return {"source": source, "runs": runs}


def get_quarantine_summary(run_id: int) -> dict:
    with _conn() as conn:
        reasons = conn.execute(
            """SELECT reason, COUNT(*) AS records,
                      (array_agg(record_id ORDER BY record_id))[1:5] AS sample_ids
               FROM quarantine WHERE run_id = %s
               GROUP BY reason ORDER BY records DESC LIMIT 10""",
            (run_id,),
        ).fetchall()
    return {"run_id": run_id, "total_quarantined": sum(r["records"] for r in reasons),
            "reasons": reasons}


def compare_fields(run_id: int) -> dict:
    """Field names in this run's raw yarn data vs. the last normal successful run."""
    with _conn() as conn:
        run = conn.execute("SELECT source FROM pipeline_runs WHERE run_id = %s",
                           (run_id,)).fetchone()
        if not run or run["source"] != "ravelry_yarns":
            return {"error": "compare_fields only works for ravelry_yarns runs"}

        baseline_id = conn.execute(
            """SELECT max(run_id) AS id FROM pipeline_runs
               WHERE source = 'ravelry_yarns' AND status = 'success'
                     AND run_id < %s AND chaos_scenario IS NULL""",
            (run_id,),
        ).fetchone()["id"]

        def fields(rid):
            rows = conn.execute(
                "SELECT DISTINCT jsonb_object_keys(payload) AS f FROM raw_yarns WHERE run_id = %s",
                (rid,),
            ).fetchall()
            return {r["f"] for r in rows}

        current = fields(run_id)
        baseline = fields(baseline_id) if baseline_id else set()

    return {"run_id": run_id, "baseline_run_id": baseline_id,
            "added": sorted(current - baseline), "removed": sorted(baseline - current),
            "fields_in_this_run": len(current)}


def get_fred_status(series_id: str, as_of: str | None = None) -> dict:
    """Latest stored month for a FRED series and its recent versions."""
    as_of_date = date.fromisoformat(as_of) if as_of else date.today()
    with _conn() as conn:
        latest = conn.execute(
            "SELECT max(obs_date) AS d FROM fred_latest WHERE series_id = %s AND value IS NOT NULL",
            (series_id,),
        ).fetchone()["d"]
        versions = conn.execute(
            """SELECT obs_date, value, realtime_start AS published, first_seen_run_id
               FROM fred_observations
               WHERE series_id = %s AND obs_date >= %s::date - interval '3 months'
               ORDER BY obs_date DESC, realtime_start DESC LIMIT 15""",
            (series_id, latest or as_of_date),
        ).fetchall()

    return {"series_id": series_id, "as_of": as_of_date,
            "latest_obs_date": latest,
            "months_behind": months_between(latest, as_of_date) if latest else None,
            "recent_versions": versions}


def run_readonly_sql(query: str) -> dict:
    """Ad-hoc SELECT for anything the other tools don't cover. Max 50 rows."""
    q = query.strip().rstrip(";")
    if ";" in q:
        return {"error": "Only one statement allowed."}
    if not re.match(r"(?is)^\s*(select|with)\b", q):
        return {"error": "Only SELECT queries are allowed."}
    if "chaos" in q.lower():
        return {"error": "Test metadata is not available to the agent."}

    try:
        with _conn() as conn:
            conn.execute("SET statement_timeout = '5s'")
            rows = conn.execute(f"SELECT * FROM ({q}) AS sub LIMIT 50").fetchall()
    except psycopg.Error as exc:
        return {"error": f"SQL error: {str(exc)[:300]}"}

    # Hide test metadata even if a query selects every column.
    rows = [{k: v for k, v in r.items() if k != "chaos_scenario"} for r in rows]
    return {"row_count": len(rows), "rows": rows}


# ---------- Tool definitions for the LLM ----------

TOOL_SCHEMAS = [
    {
        "name": "get_event",
        "description": "Get an event's full details, the pipeline run it belongs to, "
                       "and any other events from the same run. Start here.",
        "input_schema": {"type": "object",
                         "properties": {"event_id": {"type": "integer"}},
                         "required": ["event_id"]},
    },
    {
        "name": "get_recent_runs",
        "description": "Recent pipeline runs for a source (newest first): status, record counts, "
                       "error type and message. Use to see if a problem is new or recurring.",
        "input_schema": {"type": "object",
                         "properties": {"source": {"type": "string", "enum": ["ravelry_yarns", "fred"]},
                                        "limit": {"type": "integer", "default": 10}},
                         "required": ["source"]},
    },
    {
        "name": "get_quarantine_summary",
        "description": "Why records in a run failed validation, grouped by reason with sample ids.",
        "input_schema": {"type": "object",
                         "properties": {"run_id": {"type": "integer"}},
                         "required": ["run_id"]},
    },
    {
        "name": "compare_fields",
        "description": "Compare the field names in a Ravelry run's raw data with the last normal "
                       "run. Shows fields that were added or removed.",
        "input_schema": {"type": "object",
                         "properties": {"run_id": {"type": "integer"}},
                         "required": ["run_id"]},
    },
    {
        "name": "get_fred_status",
        "description": "Latest stored month for a FRED series, how many months behind it is, and "
                       "recent value versions (to spot revisions). Pass as_of (YYYY-MM-DD) to "
                       "evaluate as of the date a check ran, e.g. from an event's checked_on.",
        "input_schema": {"type": "object",
                         "properties": {"series_id": {"type": "string"},
                                        "as_of": {"type": "string"}},
                         "required": ["series_id"]},
    },
    {
        "name": "run_readonly_sql",
        "description": "Run one read-only SELECT against the database (max 50 rows). Tables: "
                       "pipeline_runs, events, raw_yarns(payload jsonb), clean_yarns, quarantine, "
                       "fred_observations, fred_latest. Use only if other tools don't cover it.",
        "input_schema": {"type": "object",
                         "properties": {"query": {"type": "string"}},
                         "required": ["query"]},
    },
]

TOOL_FUNCTIONS = {
    "get_event": get_event,
    "get_recent_runs": get_recent_runs,
    "get_quarantine_summary": get_quarantine_summary,
    "compare_fields": compare_fields,
    "get_fred_status": get_fred_status,
    "run_readonly_sql": run_readonly_sql,
}


def execute_tool(name: str, args: dict) -> str:
    """Run a tool by name and return its result as JSON text for the LLM."""
    if name not in TOOL_FUNCTIONS:
        return json.dumps({"error": f"Unknown tool {name}"})
    try:
        result = TOOL_FUNCTIONS[name](**args)
    except TypeError as exc:
        result = {"error": f"Bad arguments: {exc}"}
    return json.dumps(result, default=str)[:8000]  # cap size sent back to the LLM


# ---------- Manual check ----------

if __name__ == "__main__":
    import sys

    event_id = int(sys.argv[1])
    print(execute_tool("get_event", {"event_id": event_id}))