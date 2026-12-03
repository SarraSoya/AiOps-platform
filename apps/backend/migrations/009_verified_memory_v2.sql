ALTER TABLE action_executions
ADD COLUMN IF NOT EXISTS execution_mode varchar(20) NOT NULL DEFAULT 'simulated';

ALTER TABLE action_executions
DROP CONSTRAINT IF EXISTS action_executions_execution_mode_check;

ALTER TABLE action_executions
ADD CONSTRAINT action_executions_execution_mode_check
CHECK (execution_mode IN ('simulated', 'kubernetes'));

UPDATE action_executions
SET execution_mode = 'kubernetes'
WHERE result ? 'pod' AND result ? 'uid';

ALTER TABLE verified_incident_memory
ADD COLUMN IF NOT EXISTS root_cause text;

ALTER TABLE verified_incident_memory
ADD COLUMN IF NOT EXISTS verification_evidence jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE verified_incident_memory
ADD COLUMN IF NOT EXISTS recovery_duration_ms bigint
CHECK (recovery_duration_ms IS NULL OR recovery_duration_ms >= 0);

ALTER TABLE verified_incident_memory
ADD COLUMN IF NOT EXISTS quality_breakdown jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE verified_incident_memory
ADD COLUMN IF NOT EXISTS retrieval_text text;

UPDATE verified_incident_memory
SET root_cause = COALESCE(root_cause, failure_class),
    retrieval_text = COALESCE(retrieval_text, summary),
    quality_breakdown = CASE
        WHEN quality_breakdown = '{}'::jsonb
        THEN jsonb_build_object('legacy_score', quality_score)
        ELSE quality_breakdown
    END;

WITH legacy AS (
    SELECT memory.incident_id,
           LEAST(jsonb_array_length(memory.evidence_refs), 3) / 3.0 * 0.30 AS evidence_score,
           CASE WHEN execution.outcome='completed' THEN 0.15 ELSE 0 END AS outcome_score,
           CASE WHEN execution.execution_mode='kubernetes' THEN 0.15 ELSE 0.05 END AS provenance_score,
           CASE WHEN incidents.state='RESOLVED' THEN 0.20 ELSE 0 END AS verification_score,
           GREATEST(
               0,
               EXTRACT(EPOCH FROM (COALESCE(execution.completed_at, memory.published_at)-incidents.created_at))*1000
           )::bigint AS duration_ms,
           proposal.action_type,
           proposal.target,
           execution.execution_mode,
           incidents.state
    FROM verified_incident_memory memory
    JOIN incidents ON incidents.id=memory.incident_id
    LEFT JOIN LATERAL (
        SELECT action_hash, outcome, execution_mode, completed_at
        FROM action_executions
        WHERE incident_id=memory.incident_id AND outcome='completed'
        ORDER BY completed_at DESC LIMIT 1
    ) execution ON true
    LEFT JOIN action_proposals proposal
      ON proposal.incident_id=memory.incident_id
     AND proposal.action_hash=execution.action_hash
)
UPDATE verified_incident_memory memory
SET quality_score = ROUND((legacy.evidence_score + legacy.outcome_score +
                           legacy.provenance_score + legacy.verification_score)::numeric, 3),
    quality_breakdown = jsonb_build_object(
        'supporting_evidence', ROUND(legacy.evidence_score::numeric, 3),
        'diagnostic_confidence', 0,
        'successful_execution', legacy.outcome_score,
        'execution_provenance', legacy.provenance_score,
        'recovery_verification', legacy.verification_score,
        'legacy_metadata_missing', jsonb_build_array('diagnostic_confidence')
    ),
    verification_evidence = jsonb_build_object(
        'resolved', legacy.state='RESOLVED',
        'minimum_healthy_windows', 3,
        'source', 'verified-memory-v1-publication-gate'
    ),
    recovery_duration_ms = legacy.duration_ms,
    summary = 'Root cause: ' || COALESCE(memory.root_cause, memory.failure_class) ||
              '. Recovered ' || COALESCE(legacy.target->>'workload', memory.component) ||
              ' by ' || replace(COALESCE(legacy.action_type, 'unknown_action'), '_', ' ') ||
              ' through ' || CASE WHEN legacy.execution_mode='kubernetes'
                                  THEN 'the Kubernetes API' ELSE 'a simulated executor' END ||
              '; the verified-memory publication gate confirmed recovery in ' ||
              ROUND(legacy.duration_ms / 1000.0, 1) || ' seconds.'
FROM legacy
WHERE memory.incident_id=legacy.incident_id;

UPDATE verified_incident_memory
SET retrieval_text = root_cause || ' ' || component || ' ' || summary;

CREATE TABLE IF NOT EXISTS incident_memory_retrievals (
    investigating_incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    memory_incident_id uuid NOT NULL REFERENCES verified_incident_memory(incident_id) ON DELETE CASCADE,
    query_hash char(64) NOT NULL,
    rank smallint NOT NULL CHECK (rank BETWEEN 1 AND 5),
    similarity numeric(6,5) NOT NULL CHECK (similarity BETWEEN -1 AND 1),
    used_in_prompt boolean NOT NULL DEFAULT true,
    retrieved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (investigating_incident_id, memory_incident_id, query_hash)
);

CREATE INDEX IF NOT EXISTS verified_incident_memory_embedding_hnsw_idx
ON verified_incident_memory USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS incident_memory_retrievals_investigation_idx
ON incident_memory_retrievals (investigating_incident_id, retrieved_at DESC);

INSERT INTO schema_migrations (version) VALUES (9) ON CONFLICT DO NOTHING;
