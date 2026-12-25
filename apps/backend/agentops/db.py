from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from .config import settings
from .embeddings import as_pgvector, embed
from .model_gateway import GatewayResult


def connect(*, autocommit: bool = False) -> psycopg.Connection[dict[str, Any]]:
    return psycopg.connect(
        settings.database_url,
        autocommit=autocommit,
        row_factory=dict_row,
        connect_timeout=5,
    )


def wait_for_database(timeout_seconds: int = 120) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with connect(autocommit=True) as connection:
                connection.execute("SELECT 1")
                return
        except psycopg.Error as error:
            last_error = error
            time.sleep(2)
    raise RuntimeError(f"database did not become ready: {last_error}")


def migrate() -> None:
    wait_for_database()
    migration_dir = Path("/app/migrations")
    if not migration_dir.exists():
        migration_dir = Path(__file__).resolve().parents[1] / "migrations"
    with connect() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(17012026)")
        for migration in sorted(migration_dir.glob("[0-9][0-9][0-9]_*.sql")):
            connection.execute(migration.read_text(encoding="utf-8"))


def deterministic_document_id(idempotency_key: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"agentops/document/{idempotency_key}")


def create_document(
    *,
    idempotency_key: str,
    filename: str,
    content: bytes,
    object_key: str,
    object_version_id: str,
) -> tuple[dict[str, Any], bool]:
    checksum = hashlib.sha256(content).hexdigest()
    document_id = deterministic_document_id(idempotency_key)
    with connect() as connection:
        existing = connection.execute(
            "SELECT * FROM documents WHERE idempotency_key = %s",
            (idempotency_key,),
        ).fetchone()
        if existing:
            if existing["sha256"] != checksum:
                raise ValueError("idempotency key was already used for different content")
            return existing, False
        row = connection.execute(
            """
            INSERT INTO documents
                (id, idempotency_key, filename, object_key, object_version_id,
                 sha256, size_bytes, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
            RETURNING *
            """,
            (
                document_id,
                idempotency_key,
                filename,
                object_key,
                object_version_id,
                checksum,
                len(content),
            ),
        ).fetchone()
        connection.execute(
            "INSERT INTO ingestion_jobs (document_id, status) VALUES (%s, 'pending')",
            (document_id,),
        )
        assert row is not None
        return row, True


def get_document_by_idempotency(idempotency_key: str) -> dict[str, Any] | None:
    with connect() as connection:
        return connection.execute(
            "SELECT * FROM documents WHERE idempotency_key = %s", (idempotency_key,)
        ).fetchone()


def list_documents() -> list[dict[str, Any]]:
    with connect() as connection:
        return list(
            connection.execute(
                """
                SELECT documents.id, documents.filename, documents.sha256,
                       documents.size_bytes, documents.status, documents.created_at,
                       documents.updated_at, ingestion_jobs.status AS ingestion_status,
                       ingestion_jobs.attempt_count, ingestion_jobs.max_attempts,
                       ingestion_jobs.last_error,
                       (SELECT count(*) FROM chunks WHERE chunks.document_id=documents.id) AS chunk_count
                FROM documents
                LEFT JOIN ingestion_jobs ON ingestion_jobs.document_id=documents.id
                ORDER BY documents.created_at DESC
                """
            ).fetchall()
        )


def get_document(document_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        return connection.execute(
            """
            SELECT documents.id, documents.filename, documents.sha256,
                   documents.size_bytes, documents.status, documents.created_at,
                   documents.updated_at, ingestion_jobs.status AS ingestion_status,
                   ingestion_jobs.attempt_count, ingestion_jobs.max_attempts,
                   ingestion_jobs.last_error,
                   (SELECT count(*) FROM chunks WHERE chunks.document_id=documents.id) AS chunk_count
            FROM documents
            LEFT JOIN ingestion_jobs ON ingestion_jobs.document_id=documents.id
            WHERE documents.id = %s
            """,
            (document_id,),
        ).fetchone()


def claim_job(
    worker_id: str,
    lease_seconds: int,
    *,
    document_id: str | uuid.UUID | None = None,
) -> dict[str, Any] | None:
    with connect() as connection:
        return connection.execute(
            """
            WITH candidate AS (
                SELECT id FROM ingestion_jobs
                WHERE (
                    status = 'pending'
                    OR (status = 'processing' AND lease_expires_at < now())
                    OR (status = 'retry' AND next_attempt_at <= now())
                )
                AND attempt_count < max_attempts
                AND (%s::uuid IS NULL OR document_id = %s::uuid)
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE ingestion_jobs AS job
            SET status = 'processing', lease_owner = %s,
                lease_token = gen_random_uuid(),
                lease_expires_at = now() + make_interval(secs => %s),
                attempt_count = attempt_count + 1, updated_at = now()
            FROM candidate
            WHERE job.id = candidate.id
            RETURNING job.*
            """,
            (document_id, document_id, worker_id, lease_seconds),
        ).fetchone()


def document_for_job(job: dict[str, Any]) -> dict[str, Any]:
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM documents WHERE id = %s", (job["document_id"],)
        ).fetchone()
        if not row:
            raise RuntimeError("ingestion job references a missing document")
        return row


def chunk_text(text: str, target_chars: int = 900, overlap_chars: int = 120) -> list[str]:
    normalized = " ".join(text.replace("\x00", " ").split())
    if not normalized:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(normalized):
        end = min(start + target_chars, len(normalized))
        if end < len(normalized):
            split = normalized.rfind(" ", start + target_chars // 2, end)
            if split > start:
                end = split
        chunks.append(normalized[start:end].strip())
        if end >= len(normalized):
            break
        start = max(end - overlap_chars, start + 1)
    return chunks


def complete_job(job: dict[str, Any], text: str) -> int:
    chunks = chunk_text(text)
    if not chunks:
        raise ValueError("document contained no indexable text")
    with connect() as connection:
        owned = connection.execute(
            "SELECT id FROM ingestion_jobs WHERE id=%s AND status='processing' "
            "AND lease_owner=%s AND lease_token=%s AND lease_expires_at > now() FOR UPDATE",
            (job["id"], job["lease_owner"], job["lease_token"]),
        ).fetchone()
        if owned is None:
            raise RuntimeError("ingestion lease was lost before persistence")
        connection.execute("DELETE FROM chunks WHERE document_id = %s", (job["document_id"],))
        for position, content in enumerate(chunks):
            chunk_id = uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"agentops/chunk/{job['document_id']}/{position}/{hashlib.sha256(content.encode()).hexdigest()}",
            )
            connection.execute(
                """
                INSERT INTO chunks
                    (id, document_id, position, content, embedding, embedding_model, embedding_version)
                VALUES (%s, %s, %s, %s, %s::vector, %s, 2)
                """,
                (
                    chunk_id,
                    job["document_id"],
                    position,
                    content,
                    as_pgvector(embed(content, settings.embedding_dimensions)),
                    settings.embedding_model,
                ),
            )
        completed = connection.execute(
            "UPDATE ingestion_jobs SET status='completed', lease_owner=NULL, "
            "lease_token=NULL, lease_expires_at=NULL, updated_at=now() "
            "WHERE id=%s AND lease_owner=%s AND lease_token=%s RETURNING id",
            (job["id"], job["lease_owner"], job["lease_token"]),
        ).fetchone()
        if completed is None:
            raise RuntimeError("ingestion lease was fenced during persistence")
        connection.execute(
            "UPDATE documents SET status='ready', updated_at=now() WHERE id=%s",
            (job["document_id"],),
        )
    return len(chunks)


def fail_job(job: dict[str, Any], error: Exception) -> None:
    terminal = int(job["attempt_count"]) >= int(job["max_attempts"])
    with connect() as connection:
        updated = connection.execute(
            """
            UPDATE ingestion_jobs
            SET status=%s, last_error=%s, lease_owner=NULL, lease_token=NULL, lease_expires_at=NULL,
                next_attempt_at=now() + interval '5 seconds', updated_at=now()
            WHERE id=%s AND status='processing' AND lease_owner=%s AND lease_token=%s
            RETURNING id
            """,
            (
                "dead" if terminal else "retry", str(error)[:1000], job["id"],
                job.get("lease_owner"), job.get("lease_token"),
            ),
        ).fetchone()
        if terminal and updated is not None:
            connection.execute(
                "UPDATE documents SET status='failed', updated_at=now() WHERE id=%s",
                (job["document_id"],),
            )


def renew_job_lease(job: dict[str, Any], lease_seconds: int) -> bool:
    with connect() as connection:
        row = connection.execute(
            """
            UPDATE ingestion_jobs
            SET lease_expires_at=now() + make_interval(secs => %s), updated_at=now()
            WHERE id=%s AND status='processing' AND lease_owner=%s AND lease_token=%s
            RETURNING id
            """,
            (lease_seconds, job["id"], job["lease_owner"], job["lease_token"]),
        ).fetchone()
    return row is not None


def retrieve(question: str, limit: int = 5) -> list[dict[str, Any]]:
    vector = as_pgvector(embed(question, settings.embedding_dimensions, purpose="query"))
    with connect() as connection:
        return list(
            connection.execute(
                """
                WITH lexical AS (
                    SELECT id, row_number() OVER (
                        ORDER BY ts_rank_cd(search_vector, websearch_to_tsquery('english', %s)) DESC
                    ) AS rank
                    FROM chunks
                    WHERE search_vector @@ websearch_to_tsquery('english', %s)
                      AND embedding_model=%s AND embedding_version=2
                    LIMIT 20
                ), semantic AS (
                    SELECT id, row_number() OVER (ORDER BY embedding <=> %s::vector) AS rank
                    FROM chunks
                    WHERE embedding_model=%s AND embedding_version=2
                    ORDER BY embedding <=> %s::vector
                    LIMIT 20
                ), fused AS (
                    SELECT COALESCE(lexical.id, semantic.id) AS id,
                           COALESCE(1.0 / (60 + lexical.rank), 0) +
                           COALESCE(1.0 / (60 + semantic.rank), 0) AS score
                    FROM lexical FULL OUTER JOIN semantic ON lexical.id = semantic.id
                )
                SELECT chunks.id, chunks.document_id, chunks.position, chunks.content,
                       documents.filename, fused.score
                FROM fused
                JOIN chunks ON chunks.id = fused.id
                JOIN documents ON documents.id = chunks.document_id
                ORDER BY fused.score DESC
                LIMIT %s
                """,
                (question, question, settings.embedding_model, vector,
                 settings.embedding_model, vector, limit),
            ).fetchall()
        )


def record_query(
    *,
    question: str,
    answer: str,
    citations: list[str],
    outcome: str,
    generation_provider: str,
    external_cost_usd: object,
) -> str:
    query_id = uuid.uuid4()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO rag_queries (id, question, answer, citation_ids, outcome,
                                     generation_provider, external_cost_usd)
            VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s)
            """,
            (
                query_id,
                question,
                answer,
                __import__("json").dumps(citations),
                outcome,
                generation_provider,
                external_cost_usd,
            ),
        )
    return str(query_id)


def record_model_call(result: GatewayResult, related_id: str | None = None) -> None:
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO model_calls
                (id, related_id, requested_mode, requested_model, actual_model,
                 provider, candidate_pool_hash, policy_revision, prompt_tokens,
                 completion_tokens, reported_cost_usd, latency_ms, retry_count, outcome,
                 generation_id, time_to_first_token_ms, cost_status,
                 fallback_reason, task_type)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'provider-gateway-v1', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                result.request_id,
                related_id,
                result.requested_mode,
                result.requested_model,
                result.actual_model,
                result.provider,
                result.candidate_pool_hash,
                result.prompt_tokens,
                result.completion_tokens,
                result.reported_cost_usd,
                result.latency_ms,
                result.retry_count,
                result.outcome,
                result.generation_id,
                result.time_to_first_token_ms,
                result.cost_status,
                result.fallback_reason,
                result.task_type,
            ),
        )


def record_api_request(method: str, route: str, status_code: int, latency_ms: float) -> None:
    """Persist bounded operational telemetry without request bodies or secrets."""
    with connect() as connection:
        connection.execute(
            "INSERT INTO api_request_metrics (method, route, status_code, latency_ms) "
            "VALUES (%s, %s, %s, %s)",
            (method[:12], route[:160], status_code, max(latency_ms, 0)),
        )
        # Seven days is enough for this learner-lab command center and keeps the
        # single-node PostgreSQL profile bounded.
        connection.execute(
            "DELETE FROM api_request_metrics WHERE created_at < now() - interval '7 days'"
        )


def command_center_overview() -> dict[str, Any]:
    with connect() as connection:
        counts = connection.execute(
            """
            SELECT
              (SELECT count(*) FROM incidents WHERE state NOT IN ('RESOLVED','INCONCLUSIVE','ROLLED_BACK')) AS open_incidents,
              (SELECT count(*) FROM incidents WHERE severity='critical' AND state NOT IN ('RESOLVED','INCONCLUSIVE','ROLLED_BACK')) AS critical_incidents,
              (SELECT count(*) FROM documents) AS documents,
              (SELECT count(*) FROM documents WHERE status='ready') AS ready_documents,
              (SELECT count(*) FROM chaos_experiments WHERE state IN ('SCHEDULED','INJECTING','ACTIVE','RECOVERING','VERIFYING') AND expires_at > now()) AS active_experiments,
              (SELECT count(*) FROM orchestration_jobs WHERE status IN ('pending','processing','awaiting_approval','retry')) AS active_agents,
              (SELECT CASE
                   WHEN count(*) FILTER (WHERE cost_status='unknown') > 0 THEN NULL
                   ELSE COALESCE(sum(reported_cost_usd), 0)
               END FROM model_calls) AS external_cost_usd,
              (SELECT count(*) FILTER (WHERE cost_status='unknown') FROM model_calls) AS unknown_cost_calls,
              (SELECT count(*) FROM verified_incident_memory) AS verified_memories
            """
        ).fetchone()
        recent = connection.execute(
            """
            SELECT count(*) AS requests,
                   COALESCE(avg(latency_ms), 0) AS avg_latency_ms,
                   COALESCE(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency_ms,
                   COALESCE(100.0 * count(*) FILTER (WHERE status_code >= 500) / NULLIF(count(*), 0), 0) AS error_rate,
                   COALESCE(count(*) / 15.0, 0) AS requests_per_minute
            FROM api_request_metrics
            WHERE created_at >= now() - interval '15 minutes'
            """
        ).fetchone()
    return {**dict(counts or {}), **dict(recent or {})}


def request_metrics(minutes: int = 60) -> dict[str, Any]:
    bounded = min(max(minutes, 5), 1440)
    with connect() as connection:
        summary = connection.execute(
            """
            SELECT count(*) AS requests,
                   COALESCE(percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms), 0) AS p50_ms,
                   COALESCE(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_ms,
                   COALESCE(percentile_cont(0.99) WITHIN GROUP (ORDER BY latency_ms), 0) AS p99_ms,
                   COALESCE(100.0 * count(*) FILTER (WHERE status_code >= 500) / NULLIF(count(*), 0), 0) AS error_rate
            FROM api_request_metrics
            WHERE created_at >= now() - make_interval(mins => %s)
            """,
            (bounded,),
        ).fetchone()
        series = connection.execute(
            """
            SELECT date_trunc('minute', created_at) AS timestamp,
                   count(*) AS requests,
                   avg(latency_ms) AS avg_latency_ms,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency_ms,
                   100.0 * count(*) FILTER (WHERE status_code >= 500) / NULLIF(count(*), 0) AS error_rate
            FROM api_request_metrics
            WHERE created_at >= now() - make_interval(mins => %s)
            GROUP BY 1 ORDER BY 1
            """,
            (bounded,),
        ).fetchall()
    return {"range_minutes": bounded, "summary": dict(summary or {}), "series": list(series)}


def incident_observatory(incident_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        incident = connection.execute("SELECT * FROM incidents WHERE id=%s", (incident_id,)).fetchone()
        if not incident:
            return None
        incident["transitions"] = list(connection.execute(
            "SELECT from_state, to_state, actor, trace_id, created_at FROM incident_transitions "
            "WHERE incident_id=%s ORDER BY created_at", (incident_id,)
        ).fetchall())
        incident["evidence"] = list(connection.execute(
            "SELECT id, source, template_version, collected_at, redacted, truncated, payload, result_hash "
            "FROM incident_evidence WHERE incident_id=%s ORDER BY collected_at", (incident_id,)
        ).fetchall())
        incident["proposals"] = list(connection.execute(
            "SELECT id, action_hash, action_type, target, parameters, risk, status, "
            "(risk='R2') AS requires_approval, "
            "CASE WHEN risk='R3' THEN 'The operation is prohibited by the safety policy.' "
            "WHEN risk='R2' THEN 'The operation may be disruptive and requires an operator decision.' "
            "WHEN risk='R1' THEN 'The operation is bounded, reversible, allowlisted, and supported by evidence.' "
            "ELSE 'The operation is read-only.' END AS decision_reason, "
            "created_at, updated_at FROM action_proposals "
            "WHERE incident_id=%s ORDER BY created_at", (incident_id,)
        ).fetchall())
        incident["executions"] = list(connection.execute(
            "SELECT action_hash, outcome, result, rollback_result, execution_mode, started_at, completed_at "
            "FROM action_executions WHERE incident_id=%s ORDER BY started_at", (incident_id,)
        ).fetchall())
        incident["audit"] = list(connection.execute(
            "SELECT event_type, actor, action_hash, details, created_at FROM workflow_audit "
            "WHERE incident_id=%s ORDER BY created_at", (incident_id,)
        ).fetchall())
        incident["memory"] = connection.execute(
            "SELECT incident_id, component, environment, failure_class, configuration_version, summary, "
            "root_cause, evidence_refs, action_outcomes, verification_evidence, recovery_duration_ms, "
            "quality_score, quality_breakdown, human_reviewed, published_at "
            "FROM verified_incident_memory WHERE incident_id=%s", (incident_id,)
        ).fetchone()
        incident["memory_retrievals"] = list(connection.execute(
            """
            SELECT retrieval.memory_incident_id, retrieval.rank, retrieval.similarity,
                   retrieval.used_in_prompt, retrieval.retrieved_at,
                   memory.summary, memory.root_cause, memory.quality_score,
                   proposal.action_type, proposal.target, proposal.risk,
                   execution.outcome AS execution_outcome,
                   execution.execution_mode
            FROM incident_memory_retrievals retrieval
            JOIN verified_incident_memory memory
              ON memory.incident_id=retrieval.memory_incident_id
            LEFT JOIN LATERAL (
                SELECT action_hash, outcome, execution_mode
                FROM action_executions
                WHERE incident_id=memory.incident_id AND outcome='completed'
                ORDER BY completed_at DESC LIMIT 1
            ) execution ON true
            LEFT JOIN action_proposals proposal
              ON proposal.incident_id=memory.incident_id
             AND proposal.action_hash=execution.action_hash
            WHERE retrieval.investigating_incident_id=%s
            ORDER BY retrieval.retrieved_at DESC, retrieval.rank
            """,
            (incident_id,),
        ).fetchall())
        incident["model_calls"] = list(connection.execute(
            "SELECT requested_mode, actual_model, provider, prompt_tokens, completion_tokens, "
            "latency_ms, retry_count, outcome, cost_status, fallback_reason, task_type, created_at "
            "FROM model_calls WHERE related_id=%s ORDER BY created_at",
            (incident_id,),
        ).fetchall())
    return incident


def list_verified_memory(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as connection:
        return list(connection.execute(
            """
            SELECT memory.incident_id, memory.component, memory.environment,
                   memory.failure_class, memory.configuration_version, memory.summary,
                   memory.root_cause, memory.evidence_refs, memory.action_outcomes,
                   memory.verification_evidence, memory.recovery_duration_ms,
                   memory.quality_score, memory.quality_breakdown,
                   memory.human_reviewed, memory.published_at, incidents.title,
                   incidents.severity, proposal.action_hash, proposal.action_type,
                   proposal.target, proposal.parameters, proposal.risk AS risk_level,
                   proposal.status AS proposal_status,
                   execution.outcome AS execution_outcome,
                   execution.result AS execution_result,
                   execution.execution_mode,
                   execution.started_at AS execution_started_at,
                   execution.completed_at AS execution_completed_at
            FROM verified_incident_memory memory
            JOIN incidents ON incidents.id=memory.incident_id
            LEFT JOIN LATERAL (
                SELECT action_hash, outcome, result, execution_mode,
                       started_at, completed_at
                FROM action_executions
                WHERE incident_id=memory.incident_id AND outcome='completed'
                ORDER BY completed_at DESC LIMIT 1
            ) execution ON true
            LEFT JOIN action_proposals proposal
              ON proposal.incident_id=memory.incident_id
             AND proposal.action_hash=execution.action_hash
            ORDER BY memory.published_at DESC LIMIT %s
            """, (min(max(limit, 1), 100),)
        ).fetchall())


def benchmark_dashboard() -> dict[str, Any]:
    with connect() as connection:
        rows = list(connection.execute(
            "SELECT suite_version, scenario_id, configuration, seed, status, metrics, integrity, "
            "requested_mode, actual_model, provider, external_cost_usd, git_commit, created_at "
            "FROM benchmark_runs ORDER BY created_at DESC LIMIT 1000"
        ).fetchall())
    return {"kind": "recorded-runs", "runs": rows}


def list_incidents(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as connection:
        return list(
            connection.execute(
                "SELECT id, fingerprint, state, severity, component, title, "
                "occurrence_count, last_event_at, created_at, updated_at "
                "FROM incidents ORDER BY created_at DESC LIMIT %s",
                (min(max(limit, 1), 100),),
            ).fetchall()
        )


def get_incident_by_event_id(event_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        return connection.execute(
            """
            SELECT incidents.id, incidents.fingerprint, incidents.state,
                   incidents.severity, incidents.component, incidents.title,
                   incidents.occurrence_count, incidents.last_event_at,
                   incidents.created_at, incidents.updated_at
            FROM incident_events
            JOIN incidents ON incidents.fingerprint = incident_events.fingerprint
            WHERE incident_events.event_id = %s
            """,
            (event_id,),
        ).fetchone()


def get_incident(incident_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        incident = connection.execute(
            "SELECT * FROM incidents WHERE id=%s", (incident_id,)
        ).fetchone()
        if incident is None:
            return None
        incident["transitions"] = list(
            connection.execute(
                "SELECT from_state, to_state, actor, created_at FROM incident_transitions "
                "WHERE incident_id=%s ORDER BY created_at", (incident_id,)
            ).fetchall()
        )
        incident["proposals"] = list(
            connection.execute(
                "SELECT id, action_hash, action_type, target, parameters, risk, status, "
                "(risk='R2') AS requires_approval, "
                "CASE WHEN risk='R3' THEN 'The operation is prohibited by the safety policy.' "
                "WHEN risk='R2' THEN 'The operation may be disruptive and requires an operator decision.' "
                "WHEN risk='R1' THEN 'The operation is bounded, reversible, allowlisted, and supported by evidence.' "
                "ELSE 'The operation is read-only.' END AS decision_reason, created_at "
                "FROM action_proposals WHERE incident_id=%s ORDER BY created_at", (incident_id,)
            ).fetchall()
        )
        return incident


def approve_action(
    incident_id: str,
    *,
    action_hash: str,
    approved: bool,
    approver_reference: str,
    expires_at: Any,
) -> dict[str, Any]:
    with connect() as connection:
        proposal = connection.execute(
            "SELECT id, risk, status FROM action_proposals "
            "WHERE incident_id=%s AND action_hash=%s FOR UPDATE",
            (incident_id, action_hash),
        ).fetchone()
        if proposal is None:
            raise ValueError("proposal and action hash do not match this incident")
        if proposal["risk"] != "R2":
            raise ValueError("this solution does not require operator approval")
        if proposal["status"] != "awaiting_approval":
            raise ValueError("only a pending proposal can be approved or rejected")
        execution = connection.execute(
            "SELECT outcome FROM action_executions WHERE action_hash=%s FOR UPDATE",
            (action_hash,),
        ).fetchone()
        if execution is not None:
            raise ValueError("this solution has already been reserved or executed")
        existing = connection.execute(
            "SELECT approved, expires_at FROM approvals WHERE proposal_id=%s FOR UPDATE",
            (proposal["id"],),
        ).fetchone()
        if existing is not None:
            raise ValueError("a decision has already been recorded for this proposal")
        row = connection.execute(
            """
            INSERT INTO approvals
                (proposal_id, action_hash, approved, approver_reference, expires_at)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING action_hash, approved, approver_reference, expires_at, created_at
            """,
            (proposal["id"], action_hash, approved, approver_reference[:200], expires_at),
        ).fetchone()
        connection.execute(
            "UPDATE action_proposals SET status=%s, updated_at=now() "
            "WHERE id=%s AND status='awaiting_approval' RETURNING id",
            ("approved" if approved else "rejected", proposal["id"]),
        ).fetchone()
        if row is None:
            raise ValueError("proposal state changed while the decision was being recorded")
        connection.execute(
            "INSERT INTO workflow_audit (incident_id, event_type, actor, action_hash, details) "
            "VALUES (%s, 'operator-decision', %s, %s, %s::jsonb)",
            (
                incident_id,
                approver_reference[:200],
                action_hash,
                __import__("json").dumps({"approved": approved, "expires_at": expires_at.isoformat()}),
            ),
        )
        if approved:
            connection.execute(
                "UPDATE orchestration_jobs SET status='pending', next_attempt_at=now(), "
                "lease_owner=NULL, lease_token=NULL, lease_expires_at=NULL, updated_at=now() "
                "WHERE incident_id=%s AND status='awaiting_approval'",
                (incident_id,),
            )
        else:
            connection.execute(
                "UPDATE orchestration_jobs SET status='completed', lease_owner=NULL, "
                "lease_token=NULL, lease_expires_at=NULL, updated_at=now() WHERE incident_id=%s "
                "AND status='awaiting_approval'",
                (incident_id,),
            )
        assert row is not None
        return connection.execute(
            "SELECT action_hash, approved, approver_reference, expires_at, created_at "
            "FROM approvals WHERE proposal_id=%s",
            (proposal["id"],),
        ).fetchone()

