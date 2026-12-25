CREATE TABLE IF NOT EXISTS investigation_tool_invocations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id uuid NOT NULL REFERENCES incidents(id),
    tool_name varchar(80) NOT NULL,
    arguments_hash char(64) NOT NULL,
    status varchar(20) NOT NULL CHECK (status IN ('running', 'completed', 'unavailable', 'failed')),
    evidence_id bigint REFERENCES incident_evidence(id),
    latency_ms integer,
    error text,
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);
CREATE INDEX IF NOT EXISTS investigation_tool_invocations_incident
ON investigation_tool_invocations (incident_id, started_at);

ALTER TABLE incidents ADD COLUMN IF NOT EXISTS diagnosis_started_at timestamptz;
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS diagnosis_completed_at timestamptz;

INSERT INTO schema_migrations (version) VALUES (12) ON CONFLICT DO NOTHING;
