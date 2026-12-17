-- Marks runs that were deliberate chaos tests, so they can be excluded
-- from "normal" history and cleaned up afterward.
ALTER TABLE pipeline_runs ADD COLUMN IF NOT EXISTS chaos_scenario TEXT;