CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS incidents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    fingerprint char(64) NOT NULL UNIQUE,
    state varchar(40) NOT NULL,
    severity varchar(20) NOT NULL,
    component varchar(80) NOT NULL,
    title text NOT NULL,
    occurrence_count integer NOT NULL DEFAULT 1,
    last_event_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS incident_events (
    event_id text PRIMARY KEY,
    fingerprint char(64) NOT NULL,
    payload jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS incident_evidence (
    id bigserial PRIMARY KEY,
    incident_id uuid NOT NULL REFERENCES incidents(id),
    source varchar(80) NOT NULL,
    template_version varchar(40) NOT NULL,
    collected_at timestamptz NOT NULL DEFAULT now(),
    redacted boolean NOT NULL DEFAULT true,
    truncated boolean NOT NULL DEFAULT false,
    payload jsonb NOT NULL,
    result_hash char(64) NOT NULL
);

CREATE TABLE IF NOT EXISTS orchestration_jobs (
    id bigserial PRIMARY KEY,
    incident_id uuid NOT NULL UNIQUE REFERENCES incidents(id),
    status varchar(20) NOT NULL,
    lease_owner varchar(128),
    lease_expires_at timestamptz,
    attempt_count integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3,
    next_attempt_at timestamptz NOT NULL,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS baseline_windows (
    window_start timestamptz PRIMARY KEY,
    eligible boolean NOT NULL,
    exclusion_reasons jsonb NOT NULL,
    metric_values jsonb NOT NULL,
    baseline_version integer,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO schema_migrations (version) VALUES (3) ON CONFLICT DO NOTHING;
