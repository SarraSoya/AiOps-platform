CREATE TABLE IF NOT EXISTS api_request_metrics (
    id bigserial PRIMARY KEY,
    method varchar(12) NOT NULL,
    route varchar(160) NOT NULL,
    status_code integer NOT NULL CHECK (status_code BETWEEN 100 AND 599),
    latency_ms numeric(12,3) NOT NULL CHECK (latency_ms >= 0),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS api_request_metrics_time_idx
ON api_request_metrics (created_at DESC);

ALTER TABLE chaos_experiments
ADD COLUMN IF NOT EXISTS incident_id uuid REFERENCES incidents(id);

INSERT INTO schema_migrations (version) VALUES (7) ON CONFLICT DO NOTHING;
