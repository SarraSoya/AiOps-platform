from __future__ import annotations

import signal
import socket
import time
import os
import threading
from contextlib import contextmanager
from typing import Any

from .config import settings, validate_runtime_settings
from .db import connect, migrate
from .kube_executor import KubernetesHealthVerifier, KubernetesPodRecreator
from .workflow import postgres_workflow
from .workflow_repository import PostgresWorkflowRepository
from langgraph.types import Command
from .instrumentation import configure_structured_logging, configure_worker_opentelemetry, start_metrics_server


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
                lease_token=gen_random_uuid(),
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
            "SELECT id, component, state, resource_identity FROM incidents WHERE id=%s", (job["incident_id"],)
        ).fetchone()
        rows = connection.execute(
            "SELECT id, source, payload, collected_at FROM incident_evidence WHERE incident_id=%s ORDER BY collected_at LIMIT 20",
            (job["incident_id"],),
        ).fetchall()
        chaos_active = connection.execute(
            "SELECT EXISTS(SELECT 1 FROM chaos_experiments WHERE incident_id=%s "
            "AND state='ACTIVE' AND expires_at > now()) AS active",
            (job["incident_id"],),
        ).fetchone()["active"]
        action_safety = connection.execute(
            """
            SELECT
              EXISTS(SELECT 1 FROM action_executions
                     WHERE completed_at > now() - interval '5 minutes') AS cooldown_active,
              (SELECT count(*) < 3 FROM action_executions
               WHERE started_at > now() - interval '1 hour') AS action_budget_available
            """
        ).fetchone()
    if incident is None:
        raise RuntimeError("orchestration job references a missing incident")
    evidence = []
    for row in rows:
        payload = dict(row["payload"])
        # Intake evidence is indirect by default. Chaos truth and safety flags
        # are intentionally excluded from the model-visible evidence payload.
        evidence.append(
            {
                "id": str(row["id"]),
                "source": row["source"],
                "direct": bool(payload.get("direct", False)),
                "supports": bool(payload.get("supports", False)),
                "unhealthy": bool(payload.get("unhealthy", False)),
                "cause": payload.get("cause", "unverified alarm"),
                "available": True,
                "kind": "signal" if not str(row["source"]).startswith("tool:") else "tool",
                "collected_at": row["collected_at"].isoformat(),
                "data": payload,
            }
        )
    return {
        "incident_id": str(incident["id"]),
        "workflow_state": incident["state"],
        "component": incident["component"],
        "namespace": (incident.get("resource_identity") or {}).get("namespace", "unknown"),
        "evidence": evidence,
        "verification": {"healthy_windows": 3},
        "budget": {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
        "executed_action_ids": [],
        "safety_context": {
            "chaos_active": bool(chaos_active),
            "maintenance_active": (
                os.getenv("MAINTENANCE_MODE", "").strip().lower() == "true"
                if os.getenv("MAINTENANCE_MODE", "").strip().lower() in {"true", "false"}
                else None
            ),
            "cooldown_active": bool(action_safety["cooldown_active"]),
            "action_budget_available": bool(action_safety["action_budget_available"]),
        },
    }


def renew_lease(job: dict[str, Any], lease_seconds: int) -> bool:
    with connect() as connection:
        row = connection.execute(
            "UPDATE orchestration_jobs SET lease_expires_at=now()+make_interval(secs => %s), "
            "updated_at=now() WHERE id=%s AND status='processing' AND lease_owner=%s "
            "AND lease_token=%s RETURNING id",
            (lease_seconds, job["id"], job["lease_owner"], job["lease_token"]),
        ).fetchone()
    return row is not None


@contextmanager
def lease_heartbeat(job: dict[str, Any], lease_seconds: int):
    stopped = threading.Event()

    def renew() -> None:
        interval = max(1.0, lease_seconds / 3)
        while not stopped.wait(interval):
            if not renew_lease(job, lease_seconds):
                return

    thread = threading.Thread(target=renew, name=f"orchestration-lease-{job['id']}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(timeout=2)


def finish(job: dict[str, Any], result: dict[str, Any]) -> None:
    terminal = result.get("workflow_state", "INCONCLUSIVE")
    with connect() as connection:
        completed = connection.execute(
            "UPDATE orchestration_jobs SET status='completed', lease_owner=NULL, "
            "lease_token=NULL, lease_expires_at=NULL, updated_at=now() "
            "WHERE id=%s AND status='processing' AND lease_owner=%s AND lease_token=%s "
            "RETURNING incident_id",
            (job["id"], job["lease_owner"], job["lease_token"]),
        ).fetchone()
        if completed is None:
            raise RuntimeError("orchestration lease was fenced before completion")
        connection.execute(
            "UPDATE incidents SET state=%s, "
            "episode_closed_at=CASE WHEN %s='RESOLVED' THEN now() ELSE episode_closed_at END, "
            "updated_at=now() WHERE id=%s",
            (terminal, terminal, completed["incident_id"]),
        )


def await_approval(job: dict[str, Any]) -> None:
    with connect() as connection:
        updated = connection.execute(
            "UPDATE orchestration_jobs SET status='awaiting_approval', lease_owner=NULL, "
            "lease_token=NULL, lease_expires_at=NULL, updated_at=now() "
            "WHERE id=%s AND status='processing' AND lease_owner=%s AND lease_token=%s RETURNING id",
            (job["id"], job["lease_owner"], job["lease_token"]),
        ).fetchone()
        if updated is None:
            raise RuntimeError("orchestration lease was fenced before approval pause")


def fail(job: dict[str, Any], error: Exception) -> None:
    terminal = int(job["attempt_count"]) >= int(job["max_attempts"])
    with connect() as connection:
        updated = connection.execute(
            "UPDATE orchestration_jobs SET status=%s, last_error=%s, lease_owner=NULL, "
            "lease_token=NULL, lease_expires_at=NULL, next_attempt_at=now()+interval '10 seconds', updated_at=now() "
            "WHERE id=%s AND status='processing' AND lease_owner=%s AND lease_token=%s RETURNING id",
            (
                "failed" if terminal else "retry", str(error)[:1000], job["id"],
                job.get("lease_owner"), job.get("lease_token"),
            ),
        ).fetchone()
        if terminal and updated is not None:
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
        executor = KubernetesPodRecreator()
        lease_seconds = max(settings.lease_seconds, 300)
        with lease_heartbeat(job, lease_seconds):
            with postgres_workflow(
                executor=executor,
                verifier=KubernetesHealthVerifier(),
                repository=repository,
                preflight=executor.preflight,
            ) as graph:
                result = graph.invoke(
                    Command(resume=approval) if approval else state,
                    {"configurable": {"thread_id": str(job["incident_id"])}, "recursion_limit": 24},
                )
        if "__interrupt__" in result:
            await_approval(job)
        else:
            finish(job, result)
    except Exception as error:
        fail(job, error)
    return True


def main() -> None:
    validate_runtime_settings()
    configure_structured_logging()
    configure_worker_opentelemetry("agentops-orchestrator")
    start_metrics_server()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    migrate()
    while not stopping:
        if not process_one():
            time.sleep(2)


if __name__ == "__main__":
    main()
