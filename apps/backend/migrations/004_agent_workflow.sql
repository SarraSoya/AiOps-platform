CREATE TABLE IF NOT EXISTS incident_transitions (
    id bigserial PRIMARY KEY,
    incident_id uuid NOT NULL REFERENCES incidents(id),
    from_state varchar(40),
    to_state varchar(40) NOT NULL,
    actor varchar(80) NOT NULL,
    trace_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (incident_id, to_state, actor)
);

CREATE TABLE IF NOT EXISTS action_proposals (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id uuid NOT NULL REFERENCES incidents(id),
    action_hash char(64) NOT NULL UNIQUE,
    action_type varchar(80) NOT NULL,
    target jsonb NOT NULL,
    parameters jsonb NOT NULL,
    risk varchar(2) NOT NULL CHECK (risk IN ('R0','R1','R2','R3')),
    status varchar(30) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS approvals (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    proposal_id uuid NOT NULL REFERENCES action_proposals(id),
    action_hash char(64) NOT NULL,
    approved boolean NOT NULL,
    approver_reference text NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS action_executions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id uuid NOT NULL REFERENCES incidents(id),
    action_hash char(64) NOT NULL UNIQUE,
    outcome varchar(30) NOT NULL,
    result jsonb NOT NULL,
    rollback_result jsonb,
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);

CREATE TABLE IF NOT EXISTS verified_incident_memory (
    incident_id uuid PRIMARY KEY REFERENCES incidents(id),
    component varchar(80) NOT NULL,
    environment varchar(40) NOT NULL,
    failure_class varchar(80) NOT NULL,
    configuration_version text NOT NULL,
    summary text NOT NULL,
    embedding vector(384) NOT NULL,
    evidence_refs jsonb NOT NULL,
    action_outcomes jsonb NOT NULL,
    quality_score numeric(4,3) NOT NULL CHECK (quality_score BETWEEN 0 AND 1),
    human_reviewed boolean NOT NULL DEFAULT false,
    published_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS workflow_audit (
    id bigserial PRIMARY KEY,
    incident_id uuid NOT NULL REFERENCES incidents(id),
    event_type varchar(80) NOT NULL,
    actor varchar(80) NOT NULL,
    action_hash char(64),
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO schema_migrations (version) VALUES (4) ON CONFLICT DO NOTHING;
