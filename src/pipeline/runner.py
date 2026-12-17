"""Run a pipeline, then its data quality checks, and record any events.

Usage:
    python -m src.pipeline.runner ravelry_yarns
    python -m src.pipeline.runner fred
    python -m src.pipeline.runner all
    python -m src.pipeline.runner --chaos ravelry_missing_fibers
"""

import argparse
import logging
import sys
from datetime import date, datetime, timedelta, timezone

from src.chaos.scenarios import SCENARIOS
from src.pipeline import load_fred, load_yarns
from src.pipeline.checks import Event
from src.pipeline.db import get_connection
from src.pipeline.quality import record_events, run_checks

logger = logging.getLogger(__name__)

PIPELINES = {
    "ravelry_yarns": load_yarns.run,
    "fred": load_fred.run,
}


def _failed_run_since(conn, source: str, since: datetime) -> int | None:
    """The run that just failed, if it got far enough to be logged."""
    return conn.execute(
        """SELECT max(run_id) FROM pipeline_runs
           WHERE source = %s AND status = 'failed' AND started_at >= %s""",
        (source, since),
    ).fetchone()[0]


def _tag_chaos(conn, run_id: int | None, chaos_name: str | None) -> None:
    if chaos_name and run_id:
        conn.execute("UPDATE pipeline_runs SET chaos_scenario = %s WHERE run_id = %s",
                     (chaos_name, run_id))


def run_source(source: str, client=None, today: date | None = None,
               chaos_name: str | None = None) -> list[Event]:
    with get_connection() as conn:
        paused = conn.execute("SELECT reason FROM paused_sources WHERE source = %s",
                              (source,)).fetchone()
    if paused:
        print(f"{source} is paused ({paused[0]}). Skipping.")
        return []
    started = datetime.now(timezone.utc)

    try:
        run_id = PIPELINES[source](client=client)
    except Exception as exc:
        event = Event(
            "run_failed", "critical",
            f"{source} run failed: {type(exc).__name__}",
            {"error_type": type(exc).__name__, "error_message": str(exc)[:500]},
        )
        with get_connection() as conn:
            failed_id = _failed_run_since(conn, source, started)
            _tag_chaos(conn, failed_id, chaos_name)
            record_events(conn, source, failed_id, [event])
        return [event]

    with get_connection() as conn:
        _tag_chaos(conn, run_id, chaos_name)
        events = run_checks(conn, source, run_id, today=today)
        record_events(conn, source, run_id, events)
    return events


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pipelines and quality checks")
    parser.add_argument("source", nargs="?", choices=[*PIPELINES, "all"])
    parser.add_argument("--chaos", choices=list(SCENARIOS),
                        help="inject a deliberate failure scenario")
    args = parser.parse_args()

    if args.chaos:
        scenario = SCENARIOS[args.chaos]
        print(f"CHAOS: {scenario.description}")
        print(f"Expected alarm: {scenario.expected_check}")
        today = date.today() + timedelta(days=scenario.today_shift_days) if scenario.today_shift_days else None
        runs = [(scenario.source, scenario.make_client(), today, scenario.name)]
    elif args.source:
        sources = list(PIPELINES) if args.source == "all" else [args.source]
        runs = [(s, None, None, None) for s in sources]
    else:
        parser.error("give a source (ravelry_yarns, fred, all) or --chaos SCENARIO")

    any_critical = False
    for source, client, today, chaos_name in runs:
        events = run_source(source, client=client, today=today, chaos_name=chaos_name)
        print(f"\n{source}: {len(events)} event(s)")
        for e in events:
            print(f"  [{e.severity.upper()}] {e.check_name}: {e.message}")
        any_critical |= any(e.severity == "critical" for e in events)

    return 1 if any_critical else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.exit(main())