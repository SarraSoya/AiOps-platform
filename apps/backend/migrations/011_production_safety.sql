ALTER TABLE incidents DROP CONSTRAINT IF EXISTS incidents_fingerprint_key;
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS source varchar(40) NOT NULL DEFAULT 'legacy';
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS resource_identity jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS episode_started_at timestamptz;
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS episode_closed_at timestamptz;

UPDATE incidents SET episode_started_at=COALESCE(episode_started_at, created_at);
UPDATE incidents
SET episode_closed_at=COALESCE(episode_closed_at, updated_at)
WHERE state IN ('RESOLVED', 'CLOSED', 'ROLLED_BACK');
ALTER TABLE incidents ALTER COLUMN episode_started_at SET NOT NULL;
ALTER TABLE incidents ALTER COLUMN episode_started_at SET DEFAULT now();

CREATE UNIQUE INDEX IF NOT EXISTS incidents_one_open_episode_per_signal
ON incidents (fingerprint) WHERE episode_closed_at IS NULL;
CREATE INDEX IF NOT EXISTS incidents_signal_history
ON incidents (fingerprint, episode_started_at DESC);

ALTER TABLE incident_events ADD COLUMN IF NOT EXISTS incident_id uuid REFERENCES incidents(id);
ALTER TABLE incident_events ADD COLUMN IF NOT EXISTS source varchar(40) NOT NULL DEFAULT 'legacy';
ALTER TABLE incident_events ADD COLUMN IF NOT EXISTS signal_state varchar(20) NOT NULL DEFAULT 'ACTIVE';
ALTER TABLE incident_events ADD COLUMN IF NOT EXISTS observed_at timestamptz;
CREATE INDEX IF NOT EXISTS incident_events_incident_id ON incident_events (incident_id, observed_at);

ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS lease_token uuid;
ALTER TABLE orchestration_jobs ADD COLUMN IF NOT EXISTS lease_token uuid;

INSERT INTO schema_migrations (version) VALUES (11) ON CONFLICT DO NOTHING;
