"""Connect the data quality checks to Postgres.

Fetches the numbers each check needs, runs the checks for a given run,
and saves any resulting events.
"""

from datetime import date

import yaml
from psycopg.types.json import Jsonb

from src.pipeline.checks import (
    Event,
    check_freshness,
    check_null_rates,
    check_revisions,
    check_row_count,
    check_schema_drift,
)
from src.pipeline.db import PROJECT_ROOT

CONFIG_FILE = PROJECT_ROOT / "config" / "pipelines.yaml"


def load_config() -> dict:
    return yaml.safe_load(CONFIG_FILE.read_text())["sources"]


# ---------- Helpers ----------

def _recent_counts(conn, source: str, run_id: int, n: int) -> list[int]:
    """Records fetched by the last n successful runs before this one."""
    rows = conn.execute(
        """SELECT records_fetched FROM pipeline_runs
            WHERE source = %s AND status = 'success' AND run_id < %s
                 AND records_fetched IS NOT NULL
                 AND chaos_scenario IS NULL
           ORDER BY run_id DESC LIMIT %s""",
        (source, run_id, n),
    ).fetchall()
    return [r[0] for r in rows]


def _previous_good_run(conn, source: str, run_id: int) -> int | None:
    return conn.execute(
        """SELECT max(run_id) FROM pipeline_runs
            WHERE source = %s AND status = 'success' AND run_id < %s
                 AND chaos_scenario IS NULL""",
        (source, run_id),
    ).fetchone()[0]


def _yarn_fields(conn, run_id: int) -> set[str]:
    """Every field name that appeared in this run's raw yarn records."""
    rows = conn.execute(
        "SELECT DISTINCT jsonb_object_keys(payload) FROM raw_yarns WHERE run_id = %s",
        (run_id,),
    ).fetchall()
    return {r[0] for r in rows}


# ---------- Checks per source ----------

def check_yarn_run(conn, run_id: int, cfg: dict) -> list[Event]:
    c = cfg["checks"]

    current = conn.execute(
        "SELECT records_fetched FROM pipeline_runs WHERE run_id = %s", (run_id,)
    ).fetchone()[0] or 0
    history = _recent_counts(conn, "ravelry_yarns", run_id, c["row_count"]["lookback_runs"])
    events = check_row_count(current, history,
                             c["row_count"]["max_drop_pct"], c["row_count"]["min_history"])

    records = [r[0] for r in conn.execute(
        "SELECT payload FROM raw_yarns WHERE run_id = %s", (run_id,)
    ).fetchall()]
    events += check_null_rates(records, c["null_rate"]["limits_pct"])

    current_fields = _yarn_fields(conn, run_id)
    if current_fields:
        prev = _previous_good_run(conn, "ravelry_yarns", run_id)
        baseline = _yarn_fields(conn, prev) if prev else None
        events += check_schema_drift(current_fields, baseline,
                                     c["schema_drift"]["required_fields"])
    return events


def check_fred_run(conn, run_id: int, cfg: dict, today: date | None = None) -> list[Event]:
    today = today or date.today()
    events = []

    for series_id in cfg["series"]:
        latest = conn.execute(
            "SELECT max(obs_date) FROM fred_latest WHERE series_id = %s AND value IS NOT NULL",
            (series_id,),
        ).fetchone()[0]
        events += check_freshness(series_id, latest, today,
                                  cfg["checks"]["freshness"]["max_months_behind"])

    # New versions stored in THIS run for months we had already stored in an EARLIER run.
    # (On the very first run everything is new, so nothing counts as a revision.)
    rows = conn.execute(
        """SELECT n.series_id, n.obs_date, prev.value, n.value, n.realtime_start
           FROM fred_observations n
           JOIN LATERAL (
               SELECT o.value FROM fred_observations o
               WHERE o.series_id = n.series_id AND o.obs_date = n.obs_date
                     AND o.realtime_start < n.realtime_start
                     AND o.first_seen_run_id < %s
               ORDER BY o.realtime_start DESC LIMIT 1
           ) prev ON true
           WHERE n.first_seen_run_id = %s
           ORDER BY n.series_id, n.obs_date""",
        (run_id, run_id),
    ).fetchall()
    revisions = [
        {"series_id": r[0], "obs_date": r[1], "old_value": r[2],
         "new_value": r[3], "realtime_start": r[4]}
        for r in rows
    ]
    events += check_revisions(revisions)
    return events


CHECKS_BY_SOURCE = {
    "ravelry_yarns": check_yarn_run,
    "fred": check_fred_run,
}


# ---------- Public functions ----------

def run_checks(conn, source: str, run_id: int, today: date | None = None) -> list[Event]:
    cfg = load_config()[source]
    if source == "fred":
        return check_fred_run(conn, run_id, cfg, today=today)
    return CHECKS_BY_SOURCE[source](conn, run_id, cfg)

def record_events(conn, source: str, run_id: int | None, events: list[Event]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO events (source, run_id, check_name, severity, message, details) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [(source, run_id, e.check_name, e.severity, e.message, Jsonb(e.details))
             for e in events],
        )