CREATE TABLE IF NOT EXISTS chaos_experiments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    manifest_hash char(64) NOT NULL UNIQUE,
    manifest jsonb NOT NULL,
    signature char(64) NOT NULL,
    approval_hash char(64) NOT NULL,
    state varchar(30) NOT NULL,
    started_at timestamptz,
    expires_at timestamptz NOT NULL,
    cleanup_verified boolean NOT NULL DEFAULT false,
    failure_reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_chaos_experiment
ON chaos_experiments ((true))
WHERE state IN ('SCHEDULED','INJECTING','ACTIVE','RECOVERING','VERIFYING');

CREATE TABLE IF NOT EXISTS chaos_ground_truth (
    experiment_id uuid PRIMARY KEY REFERENCES chaos_experiments(id),
    protected_payload jsonb NOT NULL,
    revealed_at timestamptz
);

CREATE TABLE IF NOT EXISTS chaos_audit (
    id bigserial PRIMARY KEY,
    experiment_id uuid NOT NULL REFERENCES chaos_experiments(id),
    event_type varchar(60) NOT NULL,
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO schema_migrations (version) VALUES (5) ON CONFLICT DO NOTHING;
