-- Sources a human (or an approved agent action) has paused.
-- The runner skips any source listed here.
CREATE TABLE IF NOT EXISTS paused_sources (
    source     TEXT PRIMARY KEY,
    reason     TEXT,
    event_id   BIGINT REFERENCES events(event_id),
    paused_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);