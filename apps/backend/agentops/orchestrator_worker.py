from __future__ import annotations

import signal
import socket
import time
from typing import Any

from .config import settings
from .db import connect, migrate
from .kube_executor import KubernetesHealthVerifier, KubernetesPodRecreator
from .workflow import postgres_workflow
from .workflow_repository import PostgresWorkflowRepository
from langgraph.types import Command


stopping = False


def stop(*_: object) -> None:
    global stopping
    stopping = True


def claim_job() -> dict[str, Any] | None:
    owner = f"{socket.gethostname()}:{__import__('os').getpid()}"
    with connect() as connection:
        return connection.execute(
            """
            WITH candidate AS (
                SELECT id FROM orchestration_jobs
                WHERE ((status IN ('pending','retry') AND next_attempt_at <= now())
                   OR (status='processing' AND lease_expires_at < now()))
                AND attempt_count < max_attempts
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED LIMIT 1
            )
            UPDATE orchestration_jobs job
            SET status='processing', lease_owner=%s,
                lease_expires_at=now() + make_interval(secs => %s),
                attempt_count=attempt_count + 1, updated_at=now()
            FROM candidate WHERE job.id=candidate.id
            RETURNING job.*
            """,
            (owner, max(settings.lease_seconds, 300)),
        ).fetchone()


def load_state(job: dict[str, Any]) -> dict[str, Any]:
    with connect() as connection:
        incident = connection.execute(
            "SELECT id, component, state FROM incidents WHERE id=%s", (job["incident_id"],)
        ).fetchone()
        rows = connection.execute(
            "SELECT id, source, payload FROM incident_evidence WHERE incident_id=%s ORDER BY collected_at LIMIT 8",
            (job["incident_id"],),
        ).fetchall()
        chaos_active = connection.execute(
            "SELECT EXISTS(SELECT 1 FROM chaos_experiments WHERE incident_id=%s "
            "AND state='ACTIVE' AND expires_at > now()) AS active",
            (job["incident_id"],),
        ).fetchone()["active"]
    if incident is None:
        raise RuntimeError("orchestration job references a missing incident")
    evidence = []
    for row in rows:
        payload = dict(row["payload"])
        # Alarm intake is indirect by default. Only explicitly collected and
        # labelled evidence may authorize a mutation.
        evidence.append(
            {
                "id": str(row["id"]),
                "source": row["source"],
                "direct": bool(payload.get("direct", False)),
                "supports": bool(payload.get("supports", False)),
                "unhealthy": bool(payload.get("unhealthy", False)),
                "chaos_active": bool(chaos_active),
                "cause": payload.get("cause", "unverified alarm"),
            }
        )
    return {
        "incident_id": str(incident["id"]),
        "workflow_state": incident["state"],
        "component": incident["component"],
        "evidence": evidence,
        "verification": {"healthy_windows": 3},
        "budget": {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
        "executed_action_ids": [],
    }


def finish(job_id: int, result: dict[str, Any]) -> None:
    terminal = result.get("workflow_state", "INCONCLUSIVE")
    with connect() as connection:
        connection.execute(
            "UPDATE orchestration_jobs SET status='completed', lease_owner=NULL, "
            "lease_expires_at=NULL, updated_at=now() WHERE id=%s",
            (job_id,),
        )
        connection.execute(
            "UPDATE incidents SET state=%s, updated_at=now() "
            "WHERE id=(SELECT incident_id FROM orchestration_jobs WHERE id=%s)",
            (terminal, job_id),
        )


def await_approval(job_id: int) -> None:
    with connect() as connection:
        connection.execute(
            "UPDATE orchestration_jobs SET status='awaiting_approval', lease_owner=NULL, "
            "lease_expires_at=NULL, updated_at=now() WHERE id=%s", (job_id,)
        )


def fail(job: dict[str, Any], error: Exception) -> None:
    terminal = int(job["attempt_count"]) >= int(job["max_attempts"])
    with connect() as connection:
        connection.execute(
            "UPDATE orchestration_jobs SET status=%s, last_error=%s, lease_owner=NULL, "
            "lease_expires_at=NULL, next_attempt_at=now()+interval '10 seconds', updated_at=now() WHERE id=%s",
            ("failed" if terminal else "retry", str(error)[:1000], job["id"]),
        )
        if terminal:
            connection.execute(
                "INSERT INTO incident_transitions "
                "(incident_id, from_state, to_state, actor) "
                "SELECT id, state, 'ESCALATED', 'inference-failure-policy' "
                "FROM incidents WHERE id=%s "
                "ON CONFLICT (incident_id, to_state, actor) DO NOTHING",
                (job["incident_id"],),
            )
            connection.execute(
                "UPDATE incidents SET state='ESCALATED', updated_at=now() WHERE id=%s",
                (job["incident_id"],),
            )


def process_one() -> bool:
    job = claim_job()
    if job is None:
        return False
    try:
        state = load_state(job)
        repository = PostgresWorkflowRepository()
        approval = repository.approval(str(job["incident_id"]))
        with postgres_workflow(
            executor=KubernetesPodRecreator(),
            verifier=KubernetesHealthVerifier(),
            repository=repository,
        ) as graph:
            result = graph.invoke(
                Command(resume=approval) if approval else state,
                {"configurable": {"thread_id": str(job["incident_id"])}, "recursion_limit": 24},
            )
        if "__interrupt__" in result:
            await_approval(job["id"])
        else:
            finish(job["id"], result)
    except Exception as error:
        fail(job, error)
    return True


def main() -> None:
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    migrate()
    while not stopping:
        if not process_one():
            time.sleep(2)


if __name__ == "__main__":
    main()
