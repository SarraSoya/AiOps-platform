CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version integer PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS documents (
    id uuid PRIMARY KEY,
    idempotency_key varchar(128) NOT NULL UNIQUE,
    filename varchar(255) NOT NULL,
    object_key text NOT NULL UNIQUE,
    object_version_id text NOT NULL,
    sha256 char(64) NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 26214400),
    status varchar(20) NOT NULL CHECK (status IN ('pending', 'ready', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    id bigserial PRIMARY KEY,
    document_id uuid NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
    status varchar(20) NOT NULL CHECK (status IN ('pending', 'processing', 'retry', 'completed', 'dead')),
    attempt_count integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 5),
    lease_owner varchar(128),
    lease_expires_at timestamptz,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ingestion_jobs_claim_idx
ON ingestion_jobs (status, next_attempt_at, lease_expires_at, created_at);

CREATE TABLE IF NOT EXISTS chunks (
    id uuid PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    position integer NOT NULL,
    content text NOT NULL,
    search_vector tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    embedding vector(384) NOT NULL,
    embedding_model varchar(128) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, position)
);

CREATE INDEX IF NOT EXISTS chunks_search_idx ON chunks USING gin (search_vector);

CREATE TABLE IF NOT EXISTS rag_queries (
    id uuid PRIMARY KEY,
    question text NOT NULL,
    answer text NOT NULL,
    citation_ids jsonb NOT NULL,
    outcome varchar(30) NOT NULL,
    generation_provider varchar(30) NOT NULL CHECK (generation_provider = 'mock'),
    external_cost_usd numeric(12,8) NOT NULL CHECK (external_cost_usd = 0),
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO schema_migrations (version) VALUES (1) ON CONFLICT DO NOTHING;

