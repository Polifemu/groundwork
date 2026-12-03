-- Minimal facts store for kn_facts (Hermes-compatible shape).
-- Idempotent: seeds only when the table is empty.
CREATE TABLE IF NOT EXISTS mem0 (
  id bigserial PRIMARY KEY,
  payload jsonb NOT NULL
);

CREATE INDEX IF NOT EXISTS mem0_fts_idx
  ON mem0 USING gin (
    to_tsvector('simple', coalesce(payload->>'text_lemmatized', payload->>'data'))
  );

INSERT INTO mem0 (payload)
SELECT value::jsonb
FROM (
  VALUES
    ('{"data":"Retries are capped at 4 attempts with exponential backoff.","text_lemmatized":"retry attempts exponential backoff","trust_score":0.95,"updated_at":"2026-12-01T00:00:00Z","agent_id":"groundwork","attributed_to":"memory/decisions/retry.md"}'),
    ('{"data":"Invoice approval SLA is 2 working days; the observed mean wait is 4.05 days.","text_lemmatized":"invoice approval sla 2 working days observed wait","trust_score":0.8,"updated_at":"2026-12-01T00:00:00Z","agent_id":"groundwork","attributed_to":"examples/sample-kb/process.md"}'),
    ('{"data":"Payment runs are Tuesday and Thursday.","text_lemmatized":"payment runs tuesday thursday","trust_score":0.9,"updated_at":"2026-12-01T00:00:00Z","agent_id":"groundwork","attributed_to":"examples/sample-kb/process.md"}')
) AS seed(value)
WHERE NOT EXISTS (SELECT 1 FROM mem0);
