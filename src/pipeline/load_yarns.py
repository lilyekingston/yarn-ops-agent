"""Pipeline: fetch yarns from Ravelry -> validate -> load into Postgres.

Every run is logged in pipeline_runs, including failures, so the agent
can later see what happened and when.
"""

import logging

from psycopg.types.json import Jsonb

from src.clients.ravelry import RavelryClient
from src.pipeline.db import get_connection
from src.pipeline.models import validate_yarns

logger = logging.getLogger(__name__)
SOURCE = "ravelry_yarns"

UPSERT_CLEAN = """
INSERT INTO clean_yarns (
    yarn_id, name, permalink, company, weight, fibers, discontinued,
    machine_washable, grams, yardage, min_gauge, max_gauge,
    rating_average, rating_count, last_run_id, updated_at
) VALUES (
    %(yarn_id)s, %(name)s, %(permalink)s, %(company)s, %(weight)s, %(fibers)s,
    %(discontinued)s, %(machine_washable)s, %(grams)s, %(yardage)s,
    %(min_gauge)s, %(max_gauge)s, %(rating_average)s, %(rating_count)s,
    %(run_id)s, now()
)
ON CONFLICT (yarn_id) DO UPDATE SET
    name = EXCLUDED.name,
    permalink = EXCLUDED.permalink,
    company = EXCLUDED.company,
    weight = EXCLUDED.weight,
    fibers = EXCLUDED.fibers,
    discontinued = EXCLUDED.discontinued,
    machine_washable = EXCLUDED.machine_washable,
    grams = EXCLUDED.grams,
    yardage = EXCLUDED.yardage,
    min_gauge = EXCLUDED.min_gauge,
    max_gauge = EXCLUDED.max_gauge,
    rating_average = EXCLUDED.rating_average,
    rating_count = EXCLUDED.rating_count,
    last_run_id = EXCLUDED.last_run_id,
    updated_at = now();
"""


from src.pipeline.runs import start_run, finish_run


def run(page_size: int = 50, max_pages: int = 4, client=None) -> int:
    client = client or RavelryClient()

    with get_connection() as conn:
        run_id = start_run(conn, SOURCE)
        logger.info("Started run %d", run_id)

        try:
            summaries = client.search_yarns(page_size=page_size, max_pages=max_pages)
            raw = client.get_yarns([y["id"] for y in summaries])
            valid, quarantined = validate_yarns(raw)

            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO raw_yarns (run_id, yarn_id, payload) VALUES (%s, %s, %s) "
                    "ON CONFLICT DO NOTHING",
                    [(run_id, r["id"], Jsonb(r)) for r in raw if r.get("id") is not None],
                )

                clean_rows = []
                for yarn in valid:
                    row = yarn.model_dump()
                    row["yarn_id"] = row.pop("id")
                    row["fibers"] = Jsonb(row["fibers"])
                    row["run_id"] = run_id
                    clean_rows.append(row)
                cur.executemany(UPSERT_CLEAN, clean_rows)

                cur.executemany(
                    "INSERT INTO quarantine (run_id, source, record_id, reason, payload) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    [(run_id, SOURCE, str(q["id"]), q["reason"], Jsonb(q["raw"])) for q in quarantined],
                )

            finish_run(conn, run_id, "success", len(raw), len(valid), len(quarantined))
            conn.commit()  # all-or-nothing: data and run status saved together
            logger.info("Run %d succeeded: %d fetched, %d valid, %d quarantined",
                        run_id, len(raw), len(valid), len(quarantined))

        except Exception as exc:
            conn.rollback()  # undo any partial data from this run
            finish_run(conn, run_id, "failed",
                       error_type=type(exc).__name__, error_message=str(exc)[:500])
            conn.commit()
            logger.error("Run %d failed: %s: %s", run_id, type(exc).__name__, exc)
            raise

    return run_id


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run()