"""Remove fake data created by chaos runs and close their events.

Chaos runs and their events stay in the log (useful history), but any
fake FRED values are deleted so real data stays accurate.
"""

from src.pipeline.db import get_connection

CHAOS_RUNS = "SELECT run_id FROM pipeline_runs WHERE chaos_scenario IS NOT NULL"


def cleanup() -> None:
    with get_connection() as conn:
        deleted = conn.execute(
            f"DELETE FROM fred_observations WHERE first_seen_run_id IN ({CHAOS_RUNS})"
        ).rowcount
        closed = conn.execute(
            f"""UPDATE events SET status = 'resolved', resolved_at = now()
                WHERE status = 'open' AND run_id IN ({CHAOS_RUNS})"""
        ).rowcount
    print(f"Deleted {deleted} fake FRED values; resolved {closed} chaos events.")


if __name__ == "__main__":
    cleanup()