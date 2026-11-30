from __future__ import annotations

import json
from typing import Any

from .db import connect
from .embeddings import as_pgvector, embed
from .policy import Action, Decision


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

    def execution(self, action_hash: str) -> dict[str, Any] | None:
        with connect() as connection:
            row = connection.execute(
                "SELECT outcome, result FROM action_executions WHERE action_hash=%s",
                (action_hash,),
            ).fetchone()
        if not row:
            return None
        value = dict(row)
        result = dict(value.get("result") or {})
        result.setdefault("status", value["outcome"])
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
        with connect() as connection:
            row = connection.execute(
                """
                UPDATE action_executions
                SET outcome=%s, result=%s::jsonb, completed_at=now()
                WHERE action_hash=%s AND outcome='reserved'
                RETURNING result
                """,
                (result.get("status", "completed"), json.dumps(result), action.action_hash),
            ).fetchone()
        if row is None:
            raise RuntimeError("execution reservation was lost")
        return dict(row["result"])

    def retrieve_memory(self, component: str, limit: int = 3) -> list[dict[str, Any]]:
        with connect() as connection:
            return list(
                connection.execute(
                    """
                    SELECT incident_id, summary, failure_class, configuration_version,
                           quality_score, action_outcomes
                    FROM verified_incident_memory
                    WHERE component=%s AND environment='learner-lab'
                    ORDER BY quality_score DESC, published_at DESC
                    LIMIT %s
                    """,
                    (component, min(max(limit, 1), 5)),
                ).fetchall()
            )

    def publish_memory(self, incident_id: str, component: str, diagnosis: dict[str, Any], execution: dict[str, Any]) -> None:
        summary = f"{diagnosis.get('cause', 'verified incident')} recovered by {execution.get('status', 'completed')}"
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO verified_incident_memory
                    (incident_id, component, environment, failure_class,
                     configuration_version, summary, embedding, evidence_refs,
                     action_outcomes, quality_score)
                VALUES (%s, %s, 'learner-lab', %s, 'mvp-v1', %s, %s::vector,
                        %s::jsonb, %s::jsonb, 1.0)
                ON CONFLICT (incident_id) DO NOTHING
                """,
                (
                    incident_id,
                    component,
                    diagnosis.get("cause", "unknown")[:80],
                    summary,
                    as_pgvector(embed(summary)),
                    json.dumps(diagnosis.get("supporting_evidence", [])),
                    json.dumps(execution),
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
