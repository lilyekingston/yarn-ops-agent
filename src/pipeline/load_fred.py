"""Pipeline: fetch textile price indexes from FRED -> validate -> load.

Stores every version of every value, so revisions show up as new rows.
"""

import logging
from datetime import date

import yaml
from psycopg.types.json import Jsonb

from src.clients.fred import FredClient
from src.pipeline.db import PROJECT_ROOT, get_connection
from src.pipeline.models import validate_fred
from src.pipeline.runs import finish_run, start_run

logger = logging.getLogger(__name__)
SOURCE = "fred"
CONFIG_FILE = PROJECT_ROOT / "config" / "pipelines.yaml"


def months_ago(n: int) -> str:
    today = date.today()
    year, month = today.year, today.month - n
    while month <= 0:
        month += 12
        year -= 1
    return date(year, month, 1).isoformat()


def run(client=None) -> int:
    cfg = yaml.safe_load(CONFIG_FILE.read_text())["sources"]["fred"]
    client = client or FredClient()

    with get_connection() as conn:
        run_id = start_run(conn, SOURCE)
        logger.info("Started run %d", run_id)

        try:
            raw = []
            for series_id in cfg["series"]:
                rows = client.get_observations(series_id, months_ago(cfg["lookback_months"]))
                logger.info("Fetched %d observation versions for %s", len(rows), series_id)
                raw.extend(rows)

            valid, quarantined = validate_fred(raw)

            new_versions = 0
            with conn.cursor() as cur:
                for o in valid:
                    cur.execute(
                        "INSERT INTO fred_observations "
                        "(series_id, obs_date, value, realtime_start, first_seen_run_id) "
                        "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                        (o.series_id, o.obs_date, o.value, o.realtime_start, run_id),
                    )
                    new_versions += cur.rowcount  # 1 if new, 0 if already stored

                cur.executemany(
                    "INSERT INTO quarantine (run_id, source, record_id, reason, payload) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    [(run_id, SOURCE, q["id"], q["reason"], Jsonb(q["raw"])) for q in quarantined],
                )

            finish_run(conn, run_id, "success", len(raw), len(valid), len(quarantined))
            conn.commit()
            logger.info("Run %d succeeded: %d fetched, %d new versions stored, %d quarantined",
                        run_id, len(raw), new_versions, len(quarantined))

        except Exception as exc:
            conn.rollback()
            finish_run(conn, run_id, "failed",
                       error_type=type(exc).__name__, error_message=str(exc)[:500])
            conn.commit()
            logger.error("Run %d failed: %s: %s", run_id, type(exc).__name__, exc)
            raise

    return run_id


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run()