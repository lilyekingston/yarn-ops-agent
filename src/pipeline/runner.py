"""Run a pipeline, then its data quality checks, and record any events.

Usage:
    python -m src.pipeline.runner ravelry_yarns
    python -m src.pipeline.runner fred
    python -m src.pipeline.runner all
"""

import argparse
import logging
import sys
from datetime import datetime, timezone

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


def run_source(source: str) -> list[Event]:
    started = datetime.now(timezone.utc)

    try:
        run_id = PIPELINES[source]()
    except Exception as exc:
        # The pipeline crashed: record that as a critical event.
        event = Event(
            "run_failed", "critical",
            f"{source} run failed: {type(exc).__name__}",
            {"error_type": type(exc).__name__, "error_message": str(exc)[:500]},
        )
        with get_connection() as conn:
            record_events(conn, source, _failed_run_since(conn, source, started), [event])
        return [event]

    # The pipeline succeeded: now check whether the data looks right.
    with get_connection() as conn:
        events = run_checks(conn, source, run_id)
        record_events(conn, source, run_id, events)
    return events


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pipelines and quality checks")
    parser.add_argument("source", choices=[*PIPELINES, "all"])
    args = parser.parse_args()

    sources = list(PIPELINES) if args.source == "all" else [args.source]
    any_critical = False

    for source in sources:
        events = run_source(source)
        print(f"\n{source}: {len(events)} event(s)")
        for e in events:
            print(f"  [{e.severity.upper()}] {e.message}")
        any_critical |= any(e.severity == "critical" for e in events)

    # Exit code 1 if anything critical happened - schedulers and CI use this.
    return 1 if any_critical else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.exit(main())