from __future__ import annotations

import hashlib
import json
import os
import uuid

from .db import connect, migrate
from .kube_executor import KubernetesHealthVerifier, KubernetesPodRecreator
from .workflow import postgres_workflow
from .workflow_repository import PostgresWorkflowRepository


def main() -> int:
    if os.getenv("AGENTOPS_LIVE_R1_ACCEPTANCE") != "true":
        raise RuntimeError("live R1 acceptance requires an explicit environment gate")
    migrate()
    incident_id = uuid.uuid4()
    fingerprint = hashlib.sha256(f"phase9-r1:{incident_id}".encode()).hexdigest()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO incidents
                (id, fingerprint, state, severity, component, title, last_event_at)
            VALUES (%s, %s, 'DETECTED', 'critical', 'rag-api',
                    'phase9-live-r1', now())
            """,
            (incident_id, fingerprint),
        )
    initial = {
        "incident_id": str(incident_id),
        "component": "rag-api",
        "evidence": [{
            "id": "live-readiness",
            "direct": True,
            "supports": True,
            "unhealthy": True,
            "cause": "pod readiness failure",
        }],
        "verification": {"healthy_windows": 0},
        "budget": {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
        "executed_action_ids": [],
    }
    with postgres_workflow(
        executor=KubernetesPodRecreator(),
        verifier=KubernetesHealthVerifier(),
        repository=PostgresWorkflowRepository(),
    ) as graph:
        result = graph.invoke(
            initial,
            {"configurable": {"thread_id": str(incident_id)}, "recursion_limit": 24},
        )
    evidence = {
        "incident_id": str(incident_id),
        "state": result.get("workflow_state"),
        "verification": result.get("verification"),
        "memory_published": result.get("memory_published"),
        "external_cost_usd": 0,
    }
    print(json.dumps(evidence, sort_keys=True), flush=True)
    return 0 if result.get("workflow_state") == "RESOLVED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
