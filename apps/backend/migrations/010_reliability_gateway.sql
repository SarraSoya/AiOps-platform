-- Approval lifecycle, provider routing state, and truthful cost metadata.

CREATE UNIQUE INDEX IF NOT EXISTS one_decision_per_proposal
ON approvals (proposal_id);

ALTER TABLE model_calls
DROP CONSTRAINT IF EXISTS model_calls_reported_cost_usd_check;

ALTER TABLE model_calls
DROP CONSTRAINT IF EXISTS model_calls_reported_cost_usd_nonnegative;

ALTER TABLE model_calls
ALTER COLUMN reported_cost_usd DROP NOT NULL;

ALTER TABLE model_calls
ADD CONSTRAINT model_calls_reported_cost_usd_nonnegative
CHECK (reported_cost_usd IS NULL OR reported_cost_usd >= 0);

ALTER TABLE model_calls
ADD COLUMN IF NOT EXISTS cost_status varchar(20) NOT NULL DEFAULT 'known_zero'
CHECK (cost_status IN ('known_zero', 'estimated', 'unknown'));

ALTER TABLE model_calls
ADD COLUMN IF NOT EXISTS fallback_reason text;

ALTER TABLE model_calls
ADD COLUMN IF NOT EXISTS task_type varchar(40) NOT NULL DEFAULT 'general';

ALTER TABLE rag_queries
DROP CONSTRAINT IF EXISTS rag_queries_external_cost_usd_check;

ALTER TABLE rag_queries
DROP CONSTRAINT IF EXISTS rag_queries_external_cost_usd_nonnegative;

ALTER TABLE rag_queries
ALTER COLUMN external_cost_usd DROP NOT NULL;

ALTER TABLE rag_queries
ADD CONSTRAINT rag_queries_external_cost_usd_nonnegative
CHECK (external_cost_usd IS NULL OR external_cost_usd >= 0);

CREATE TABLE IF NOT EXISTS inference_provider_state (
    provider varchar(40) PRIMARY KEY,
    health varchar(20) NOT NULL DEFAULT 'unknown'
        CHECK (health IN ('healthy', 'degraded', 'unavailable', 'exhausted', 'disabled', 'unknown')),
    circuit_open_until timestamptz,
    quota_exhausted_until timestamptz,
    remaining_requests bigint CHECK (remaining_requests IS NULL OR remaining_requests >= 0),
    remaining_tokens bigint CHECK (remaining_tokens IS NULL OR remaining_tokens >= 0),
    latency_ewma_ms numeric(12,3) CHECK (latency_ewma_ms IS NULL OR latency_ewma_ms >= 0),
    consecutive_failures integer NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    last_error_code varchar(80),
    last_error_at timestamptz,
    last_success_at timestamptz,
    quota_reset_at timestamptz,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS operational_resets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    selection jsonb NOT NULL,
    deleted_counts jsonb NOT NULL,
    backup_reference text NOT NULL,
    backup_sha256 char(64) NOT NULL,
    operator_reference text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding_model varchar(120)
    NOT NULL DEFAULT 'agentops-hash-embedding-v1';
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding_version integer NOT NULL DEFAULT 1;
ALTER TABLE verified_incident_memory ADD COLUMN IF NOT EXISTS embedding_model varchar(120)
    NOT NULL DEFAULT 'agentops-hash-embedding-v1';
ALTER TABLE verified_incident_memory ADD COLUMN IF NOT EXISTS embedding_version integer NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS embedding_reindex_backups (
    run_id uuid NOT NULL,
    object_type varchar(20) NOT NULL CHECK (object_type IN ('chunk', 'memory')),
    object_id text NOT NULL,
    embedding vector(384) NOT NULL,
    embedding_model varchar(128) NOT NULL,
    embedding_version integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, object_type, object_id)
);

INSERT INTO schema_migrations (version) VALUES (10) ON CONFLICT DO NOTHING;
