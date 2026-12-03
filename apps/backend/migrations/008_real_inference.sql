ALTER TABLE rag_queries
DROP CONSTRAINT IF EXISTS rag_queries_generation_provider_check;

ALTER TABLE rag_queries
DROP CONSTRAINT IF EXISTS rag_queries_generation_provider_nonempty;

ALTER TABLE rag_queries
ADD CONSTRAINT rag_queries_generation_provider_nonempty
CHECK (generation_provider <> '');

ALTER TABLE model_calls
ADD COLUMN IF NOT EXISTS generation_id text;

ALTER TABLE model_calls
ADD COLUMN IF NOT EXISTS time_to_first_token_ms integer
CHECK (time_to_first_token_ms IS NULL OR time_to_first_token_ms >= 0);

INSERT INTO schema_migrations (version) VALUES (8) ON CONFLICT DO NOTHING;
