-- One row per (series, month, version). A revised value adds a new row
-- with a later realtime_start instead of overwriting the old one.
CREATE TABLE IF NOT EXISTS fred_observations (
    series_id         TEXT NOT NULL,
    obs_date          DATE NOT NULL,
    value             NUMERIC,
    realtime_start    DATE NOT NULL,
    first_seen_run_id BIGINT REFERENCES pipeline_runs(run_id),
    loaded_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (series_id, obs_date, realtime_start)
);

-- The current value of each month (latest version only).
CREATE OR REPLACE VIEW fred_latest AS
SELECT DISTINCT ON (series_id, obs_date)
       series_id, obs_date, value, realtime_start
FROM fred_observations
ORDER BY series_id, obs_date, realtime_start DESC;