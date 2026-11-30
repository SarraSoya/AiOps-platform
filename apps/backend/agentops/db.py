from __future__ import annotations

import hashlib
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
                "SELECT id, filename, sha256, size_bytes, status, created_at, updated_at "
                "FROM documents ORDER BY created_at DESC"
            ).fetchall()
        )


def get_document(document_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        return connection.execute(
            "SELECT id, filename, sha256, size_bytes, status, created_at, updated_at "
            "FROM documents WHERE id = %s",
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
        connection.execute("DELETE FROM chunks WHERE document_id = %s", (job["document_id"],))
        for position, content in enumerate(chunks):
            chunk_id = uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"agentops/chunk/{job['document_id']}/{position}/{hashlib.sha256(content.encode()).hexdigest()}",
            )
            connection.execute(
                """
                INSERT INTO chunks (id, document_id, position, content, embedding, embedding_model)
                VALUES (%s, %s, %s, %s, %s::vector, %s)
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
        connection.execute(
            "UPDATE ingestion_jobs SET status='completed', lease_owner=NULL, "
            "lease_expires_at=NULL, updated_at=now() WHERE id=%s",
            (job["id"],),
        )
        connection.execute(
            "UPDATE documents SET status='ready', updated_at=now() WHERE id=%s",
            (job["document_id"],),
        )
    return len(chunks)


def fail_job(job: dict[str, Any], error: Exception) -> None:
    terminal = int(job["attempt_count"]) >= int(job["max_attempts"])
    with connect() as connection:
        connection.execute(
            """
            UPDATE ingestion_jobs
            SET status=%s, last_error=%s, lease_owner=NULL, lease_expires_at=NULL,
                next_attempt_at=now() + interval '5 seconds', updated_at=now()
            WHERE id=%s
            """,
            ("dead" if terminal else "retry", str(error)[:1000], job["id"]),
        )
        if terminal:
            connection.execute(
                "UPDATE documents SET status='failed', updated_at=now() WHERE id=%s",
                (job["document_id"],),
            )


def retrieve(question: str, limit: int = 5) -> list[dict[str, Any]]:
    vector = as_pgvector(embed(question, settings.embedding_dimensions))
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
                    LIMIT 20
                ), semantic AS (
                    SELECT id, row_number() OVER (ORDER BY embedding <=> %s::vector) AS rank
                    FROM chunks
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
                (question, question, vector, vector, limit),
            ).fetchall()
        )


def record_query(
    *, question: str, answer: str, citations: list[str], outcome: str
) -> str:
    query_id = uuid.uuid4()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO rag_queries (id, question, answer, citation_ids, outcome,
                                     generation_provider, external_cost_usd)
            VALUES (%s, %s, %s, %s::jsonb, %s, 'mock', 0)
            """,
            (query_id, question, answer, __import__("json").dumps(citations), outcome),
        )
    return str(query_id)


def record_model_call(result: GatewayResult, related_id: str | None = None) -> None:
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO model_calls
                (id, related_id, requested_mode, requested_model, actual_model,
                 provider, candidate_pool_hash, policy_revision, prompt_tokens,
                 completion_tokens, reported_cost_usd, latency_ms, retry_count, outcome)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'zero-cost-v1', %s, %s, %s, %s, %s, %s)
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
            ),
        )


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
                "SELECT id, action_hash, action_type, target, parameters, risk, status, created_at "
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
            "SELECT id, risk FROM action_proposals "
            "WHERE incident_id=%s AND action_hash=%s FOR UPDATE",
            (incident_id, action_hash),
        ).fetchone()
        if proposal is None:
            raise ValueError("proposal and action hash do not match this incident")
        if proposal["risk"] != "R2":
            raise ValueError("only R2 proposals use the approval endpoint")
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
            "UPDATE action_proposals SET status=%s, updated_at=now() WHERE id=%s",
            ("approved" if approved else "rejected", proposal["id"]),
        )
        connection.execute(
            "UPDATE orchestration_jobs SET status='pending', next_attempt_at=now(), "
            "lease_owner=NULL, lease_expires_at=NULL, updated_at=now() WHERE incident_id=%s",
            (incident_id,),
        )
        assert row is not None
        return row

