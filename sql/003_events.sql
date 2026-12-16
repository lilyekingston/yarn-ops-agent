-- Every alarm (failed run or failed check) becomes one row here.
-- In Phase 5, each open event is the starting point for the AI agent.
CREATE TABLE IF NOT EXISTS events (
    event_id     BIGSERIAL PRIMARY KEY,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    source       TEXT NOT NULL,
    run_id       BIGINT REFERENCES pipeline_runs(run_id),
    check_name   TEXT NOT NULL,
    severity     TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
    message      TEXT NOT NULL,
    details      JSONB NOT NULL DEFAULT '{}',
    status       TEXT NOT NULL DEFAULT 'open'
                 CHECK (status IN ('open', 'acknowledged', 'resolved')),
    resolved_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS events_open_idx ON events (status, created_at);