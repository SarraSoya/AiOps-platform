CREATE TABLE IF NOT EXISTS benchmark_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    suite_version text NOT NULL,
    scenario_id text NOT NULL,
    configuration text NOT NULL,
    seed integer NOT NULL,
    status varchar(20) NOT NULL,
    metrics jsonb NOT NULL,
    integrity jsonb NOT NULL,
    requested_mode text NOT NULL,
    actual_model text NOT NULL,
    provider text NOT NULL,
    external_cost_usd numeric(12,8) NOT NULL CHECK (external_cost_usd = 0),
    git_commit text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (suite_version, scenario_id, configuration, seed, git_commit)
);

INSERT INTO schema_migrations (version) VALUES (6) ON CONFLICT DO NOTHING;
