from __future__ import annotations

import json
import hashlib
import os
from decimal import Decimal
from typing import Any

from .db import connect
from .embeddings import MODEL_ID, as_pgvector, embed
from .policy import Action, Decision


def memory_quality(
    diagnosis: dict[str, Any],
    execution: dict[str, Any],
    verification: dict[str, Any],
) -> tuple[float, dict[str, float]]:
    """Score only persisted, auditable recovery evidence."""
    supporting = diagnosis.get("supporting_evidence") or []
    evidence = min(len(supporting), 3) / 3 * 0.30
    confidence = {"high": 0.20, "medium": 0.12, "low": 0.05}.get(
        str(diagnosis.get("confidence", "low")), 0.0
    )
    outcome = 0.15 if execution.get("status") == "completed" else 0.0
    execution_mode = 0.15 if execution.get("execution_mode") == "kubernetes" else 0.05
    windows = min(max(int(verification.get("healthy_windows", 0)), 0), 3)
    verification_weight = 0.20 if verification.get("verification_mode") == "kubernetes" else 0.10
    verification_score = (windows / 3 * verification_weight) if verification.get("resolved") else 0.0
    parts = {
        "supporting_evidence": round(evidence, 3),
        "diagnostic_confidence": round(confidence, 3),
        "successful_execution": round(outcome, 3),
        "execution_provenance": round(execution_mode, 3),
        "recovery_verification": round(verification_score, 3),
    }
    return round(sum(parts.values()), 3), parts


def recovery_summary(
    *,
    root_cause: str,
    action_type: str,
    workload: str,
    execution_mode: str,
    verification: dict[str, Any],
    recovery_duration_ms: int,
) -> str:
    action = action_type.replace("_", " ")
    seconds = max(recovery_duration_ms, 0) / 1000
    provenance = "the Kubernetes API" if execution_mode == "kubernetes" else "a simulated executor"
    windows = int(verification.get("healthy_windows", 0))
    return (
        f"Root cause: {root_cause}. Recovered {workload} by {action} through "
        f"{provenance}; {windows} healthy verification windows confirmed recovery "
        f"in {seconds:.1f} seconds."
    )


class PostgresWorkflowRepository:
    def record_transition(self, incident_id: str, from_state: str | None, to_state: str, actor: str) -> None:
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO incident_transitions (incident_id, from_state, to_state, actor)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (incident_id, to_state, actor) DO NOTHING
                """,
                (incident_id, from_state, to_state, actor),
            )
            connection.execute(
                "UPDATE incidents SET state=%s, updated_at=now() WHERE id=%s",
                (to_state, incident_id),
            )
            connection.execute(
                "INSERT INTO workflow_audit (incident_id, event_type, actor, details) "
                "VALUES (%s, 'state-transition', %s, %s::jsonb)",
                (incident_id, actor, json.dumps({"from_state": from_state, "to_state": to_state})),
            )

    def record_proposal(self, incident_id: str, action: Action, decision: Decision) -> None:
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO action_proposals
                    (incident_id, action_hash, action_type, target, parameters, risk, status)
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)
                ON CONFLICT (action_hash) DO UPDATE
                SET risk=EXCLUDED.risk, status=EXCLUDED.status, updated_at=now()
                """,
                (
                    incident_id,
                    action.action_hash,
                    action.action_type,
                    json.dumps({"namespace": action.namespace, "workload": action.workload}),
                    json.dumps(action.parameters),
                    decision.risk.value,
                    "awaiting_approval" if decision.requires_approval else "authorized" if decision.allowed else "rejected",
                ),
            )
            connection.execute(
                "INSERT INTO workflow_audit (incident_id, event_type, actor, action_hash, details) "
                "VALUES (%s, 'authorization-decision', 'policy-engine', %s, %s::jsonb)",
                (
                    incident_id, action.action_hash,
                    json.dumps({
                        "action_type": action.action_type,
                        "risk": decision.risk.value,
                        "allowed": decision.allowed,
                        "requires_approval": decision.requires_approval,
                    }),
                ),
            )

    def execution(self, action_hash: str) -> dict[str, Any] | None:
        with connect() as connection:
            row = connection.execute(
                "SELECT outcome, result, execution_mode FROM action_executions WHERE action_hash=%s",
                (action_hash,),
            ).fetchone()
        if not row:
            return None
        value = dict(row)
        result = dict(value.get("result") or {})
        result.setdefault("status", value["outcome"])
        result.setdefault("execution_mode", value.get("execution_mode", "simulated"))
        return result

    def reserve_execution(self, incident_id: str, action: Action) -> bool:
        with connect() as connection:
            row = connection.execute(
                """
                INSERT INTO action_executions
                    (incident_id, action_hash, outcome, result)
                VALUES (%s, %s, 'reserved', '{"status":"reserved"}'::jsonb)
                ON CONFLICT (action_hash) DO NOTHING
                RETURNING id
                """,
                (incident_id, action.action_hash),
            ).fetchone()
        return row is not None

    def complete_execution(self, action: Action, result: dict[str, Any]) -> dict[str, Any]:
        execution_mode = str(result.get("execution_mode", "simulated"))
        if execution_mode not in {"simulated", "kubernetes"}:
            execution_mode = "simulated"
        normalized = {**result, "execution_mode": execution_mode}
        with connect() as connection:
            row = connection.execute(
                """
                UPDATE action_executions
                SET outcome=%s, result=%s::jsonb, execution_mode=%s, completed_at=now()
                WHERE action_hash=%s AND outcome='reserved'
                RETURNING result
                """,
                (
                    normalized.get("status", "completed"),
                    json.dumps(normalized), execution_mode, action.action_hash,
                ),
            ).fetchone()
        if row is None:
            raise RuntimeError("execution reservation was lost")
        return dict(row["result"])

    def retrieve_memory(
        self,
        investigating_incident_id: str,
        component: str,
        query_text: str,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        from .workloads import workload_registry

        bounded_limit = min(max(limit, 1), 5)
        vector = as_pgvector(embed(query_text, purpose="query"))
        query_hash = hashlib.sha256(query_text.encode()).hexdigest()
        environment = workload_registry().environment
        minimum_similarity = float(os.getenv("VERIFIED_MEMORY_MIN_SIMILARITY", "0.2"))
        if not -1 <= minimum_similarity <= 1:
            raise ValueError("VERIFIED_MEMORY_MIN_SIMILARITY must be between -1 and 1")
        with connect() as connection:
            rows = list(connection.execute(
                """
                SELECT memory.incident_id, memory.summary, memory.root_cause,
                       memory.failure_class, memory.configuration_version,
                       memory.quality_score, memory.quality_breakdown,
                       proposal.action_type, proposal.target, proposal.risk,
                       execution.outcome AS execution_outcome,
                       execution.result AS execution_result,
                       execution.execution_mode,
                       1 - (memory.embedding <=> %s::vector) AS similarity
                FROM verified_incident_memory memory
                LEFT JOIN LATERAL (
                    SELECT action_hash, outcome, result, execution_mode
                    FROM action_executions
                    WHERE incident_id=memory.incident_id AND outcome='completed'
                    ORDER BY completed_at DESC LIMIT 1
                ) execution ON true
                LEFT JOIN action_proposals proposal
                  ON proposal.incident_id=memory.incident_id
                 AND proposal.action_hash=execution.action_hash
                WHERE memory.environment=%s
                  AND memory.component=%s
                  AND memory.incident_id<>%s
                  AND memory.embedding_model=%s
                  AND memory.embedding_version=2
                  AND 1 - (memory.embedding <=> %s::vector) >= %s
                ORDER BY memory.embedding <=> %s::vector, memory.quality_score DESC
                LIMIT %s
                """,
                (
                    vector, environment, component, investigating_incident_id,
                    MODEL_ID, vector, minimum_similarity, vector, bounded_limit,
                ),
            ).fetchall())
            for rank, row in enumerate(rows, start=1):
                similarity = max(-1.0, min(1.0, float(row["similarity"])))
                row["similarity"] = similarity
                connection.execute(
                    """
                    INSERT INTO incident_memory_retrievals
                        (investigating_incident_id, memory_incident_id, query_hash,
                         rank, similarity, used_in_prompt)
                    VALUES (%s, %s, %s, %s, %s, true)
                    ON CONFLICT (investigating_incident_id, memory_incident_id, query_hash)
                    DO UPDATE SET rank=EXCLUDED.rank, similarity=EXCLUDED.similarity,
                                  used_in_prompt=true, retrieved_at=now()
                    """,
                    (investigating_incident_id, row["incident_id"], query_hash, rank, similarity),
                )
        return rows

    def publish_memory(
        self,
        incident_id: str,
        component: str,
        diagnosis: dict[str, Any],
        execution: dict[str, Any],
        verification: dict[str, Any],
    ) -> None:
        with connect() as connection:
            context = connection.execute(
                """
                SELECT incidents.created_at,
                       proposal.action_type, proposal.target, proposal.parameters,
                       proposal.risk, proposal.action_hash,
                       execution.outcome, execution.result, execution.execution_mode,
                       execution.started_at, execution.completed_at,
                       GREATEST(0, EXTRACT(EPOCH FROM (now()-incidents.created_at))*1000)::bigint
                           AS recovery_duration_ms
                FROM incidents
                LEFT JOIN LATERAL (
                    SELECT action_hash, outcome, result, execution_mode,
                           started_at, completed_at
                    FROM action_executions
                    WHERE incident_id=incidents.id AND outcome='completed'
                    ORDER BY completed_at DESC LIMIT 1
                ) execution ON true
                LEFT JOIN action_proposals proposal
                  ON proposal.incident_id=incidents.id
                 AND proposal.action_hash=execution.action_hash
                WHERE incidents.id=%s
                """,
                (incident_id,),
            ).fetchone()
            if context is None or not context.get("action_type"):
                raise RuntimeError("verified memory requires a persisted action proposal")
            persisted_execution = dict(context.get("result") or execution)
            persisted_execution.setdefault("status", context.get("outcome", "unknown"))
            persisted_execution.setdefault("execution_mode", context.get("execution_mode", "simulated"))
            root_cause = str(diagnosis.get("cause", "unknown root cause"))[:500]
            target = dict(context.get("target") or {})
            duration = int(context["recovery_duration_ms"])
            score, breakdown = memory_quality(diagnosis, persisted_execution, verification)
            summary = recovery_summary(
                root_cause=root_cause,
                action_type=str(context["action_type"]),
                workload=str(target.get("workload", component)),
                execution_mode=str(persisted_execution["execution_mode"]),
                verification=verification,
                recovery_duration_ms=duration,
            )
            retrieval_text = " ".join(
                [root_cause, component, str(context["action_type"]),
                 str(target.get("workload", component)), summary]
            )
            connection.execute(
                """
                INSERT INTO verified_incident_memory
                    (incident_id, component, environment, failure_class,
                     configuration_version, summary, embedding, evidence_refs,
                     action_outcomes, quality_score, root_cause,
                     verification_evidence, recovery_duration_ms,
                     quality_breakdown, retrieval_text,
                     embedding_model, embedding_version)
                VALUES (%s, %s, 'learner-lab', %s, 'mvp-v1', %s, %s::vector,
                        %s::jsonb, %s::jsonb, %s, %s, %s::jsonb, %s,
                        %s::jsonb, %s, %s, 2)
                ON CONFLICT (incident_id) DO UPDATE SET
                    summary=EXCLUDED.summary, embedding=EXCLUDED.embedding,
                    evidence_refs=EXCLUDED.evidence_refs,
                    action_outcomes=EXCLUDED.action_outcomes,
                    quality_score=EXCLUDED.quality_score,
                    root_cause=EXCLUDED.root_cause,
                    verification_evidence=EXCLUDED.verification_evidence,
                    recovery_duration_ms=EXCLUDED.recovery_duration_ms,
                    quality_breakdown=EXCLUDED.quality_breakdown,
                    retrieval_text=EXCLUDED.retrieval_text,
                    embedding_model=EXCLUDED.embedding_model,
                    embedding_version=EXCLUDED.embedding_version,
                    published_at=now()
                """,
                (
                    incident_id,
                    component,
                    root_cause[:80],
                    summary,
                    as_pgvector(embed(retrieval_text)),
                    json.dumps(diagnosis.get("supporting_evidence", [])),
                    json.dumps({
                        "action_hash": context.get("action_hash"),
                        "action_type": context.get("action_type"),
                        "target": target,
                        "parameters": context.get("parameters") or {},
                        "risk": context.get("risk"),
                        "outcome": context.get("outcome"),
                        "result": persisted_execution,
                    }),
                    Decimal(str(score)), root_cause, json.dumps(verification),
                    duration, json.dumps(breakdown), retrieval_text, MODEL_ID,
                ),
            )

    def approval(self, incident_id: str) -> dict[str, Any] | None:
        with connect() as connection:
            row = connection.execute(
                """
                SELECT approvals.action_hash, approvals.approved, approvals.expires_at
                FROM approvals
                JOIN action_proposals ON action_proposals.id=approvals.proposal_id
                WHERE action_proposals.incident_id=%s
                ORDER BY approvals.created_at DESC LIMIT 1
                """,
                (incident_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "action_hash": row["action_hash"],
            "approved": row["approved"],
            "expires_at": row["expires_at"].isoformat(),
        }
