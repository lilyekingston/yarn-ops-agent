"""Start/finish entries in pipeline_runs - shared by every pipeline."""


def start_run(conn, source: str) -> int:
    run_id = conn.execute(
        "INSERT INTO pipeline_runs (source) VALUES (%s) RETURNING run_id", (source,)
    ).fetchone()[0]
    conn.commit()  # save immediately, so the run is logged even if it fails later
    return run_id


def finish_run(conn, run_id, status, fetched=None, valid=None, quarantined=None,
               error_type=None, error_message=None) -> None:
    conn.execute(
        """UPDATE pipeline_runs
           SET finished_at = now(), status = %s, records_fetched = %s,
               records_valid = %s, records_quarantined = %s,
               error_type = %s, error_message = %s
           WHERE run_id = %s""",
        (status, fetched, valid, quarantined, error_type, error_message, run_id),
    )