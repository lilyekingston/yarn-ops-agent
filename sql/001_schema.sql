-- One row per pipeline run: the agent's main source of truth later.
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id              BIGSERIAL PRIMARY KEY,
    source              TEXT NOT NULL,
    started_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at         TIMESTAMPTZ,
    status              TEXT NOT NULL DEFAULT 'running'
                        CHECK (status IN ('running', 'success', 'failed')),
    records_fetched     INT,
    records_valid       INT,
    records_quarantined INT,
    error_type          TEXT,
    error_message       TEXT
);

-- Exactly what the API returned, untouched. Lets you re-process or debug later.
CREATE TABLE IF NOT EXISTS raw_yarns (
    run_id      BIGINT NOT NULL REFERENCES pipeline_runs(run_id),
    yarn_id     INT NOT NULL,
    payload     JSONB NOT NULL,
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, yarn_id)
);

-- Validated, typed yarns. One row per yarn, updated on each run.
CREATE TABLE IF NOT EXISTS clean_yarns (
    yarn_id          INT PRIMARY KEY,
    name             TEXT NOT NULL,
    permalink        TEXT,
    company          TEXT,
    weight           TEXT NOT NULL,
    fibers           JSONB NOT NULL,
    discontinued     BOOLEAN,
    machine_washable BOOLEAN,
    grams            NUMERIC,
    yardage          NUMERIC,
    min_gauge        NUMERIC,
    max_gauge        NUMERIC,
    rating_average   NUMERIC,
    rating_count     INT,
    last_run_id      BIGINT REFERENCES pipeline_runs(run_id),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Records that failed validation, with the reason.
CREATE TABLE IF NOT EXISTS quarantine (
    id              BIGSERIAL PRIMARY KEY,
    run_id          BIGINT REFERENCES pipeline_runs(run_id),
    source          TEXT NOT NULL,
    record_id       TEXT,
    reason          TEXT NOT NULL,
    payload         JSONB,
    quarantined_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);