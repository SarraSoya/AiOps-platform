CREATE TABLE IF NOT EXISTS model_calls (
    id uuid PRIMARY KEY,
    related_id text,
    requested_mode varchar(20) NOT NULL,
    requested_model text NOT NULL,
    actual_model text NOT NULL,
    provider text NOT NULL,
    candidate_pool_hash char(64),
    policy_revision varchar(40) NOT NULL,
    prompt_tokens integer NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens integer NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    reported_cost_usd numeric(12,8) NOT NULL CHECK (reported_cost_usd = 0),
    latency_ms integer NOT NULL CHECK (latency_ms >= 0),
    retry_count integer NOT NULL CHECK (retry_count BETWEEN 0 AND 3),
    outcome varchar(40) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO schema_migrations (version) VALUES (2) ON CONFLICT DO NOTHING;
