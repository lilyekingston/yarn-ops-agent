-- Every step the agent takes: each tool call, its diagnosis, each action,
-- and every time a guardrail blocks something. Regulated environments need this.
CREATE TABLE IF NOT EXISTS agent_actions (
    id          BIGSERIAL PRIMARY KEY,
    session_id  TEXT NOT NULL,
    event_id    BIGINT REFERENCES events(event_id),
    step        INT NOT NULL,
    kind        TEXT NOT NULL
                CHECK (kind IN ('tool_call', 'diagnosis', 'action', 'guardrail_block', 'approval')),
    name        TEXT,
    input       JSONB,
    output      JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);