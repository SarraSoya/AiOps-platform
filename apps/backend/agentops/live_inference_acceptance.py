from __future__ import annotations

import json
import hashlib
import uuid

from .db import connect, migrate
from .workflow import build_workflow
from .workflow_repository import PostgresWorkflowRepository


def main() -> int:
    incident_id = str(uuid.uuid4())
    migrate()
    with connect() as connection:
        connection.execute(
            "INSERT INTO incidents "
            "(id, fingerprint, state, severity, component, title, last_event_at) "
            "VALUES (%s, %s, 'DETECTED', 'warning', 'rag-api', "
            "'live inference acceptance', now())",
            (incident_id, hashlib.sha256(f"live-inference:{incident_id}".encode()).hexdigest()),
        )
    executed: list[str] = []

    def forbidden_execution(_):
        executed.append("unexpected")
        raise AssertionError("live inference acceptance must not execute a remediation")

    graph = build_workflow(
        inference_mode="free",
        repository=PostgresWorkflowRepository(),
        executor=forbidden_execution,
        verifier=lambda _: (_ for _ in ()).throw(
            AssertionError("live inference acceptance must not verify a simulated action")
        ),
    )
    result = graph.invoke(
        {
            "incident_id": incident_id,
            "component": "rag-api",
            "requested_action_type": "scale_workload",
            "evidence": [
                {
                    "id": "acceptance-readiness-evidence",
                    "direct": True,
                    "supports": True,
                    "unhealthy": False,
                    "cause": "historical pod readiness signal under dry-run review",
                }
            ],
            "verification": {"healthy_windows": 0},
            "budget": {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
            "executed_action_ids": [],
        },
        {"configurable": {"thread_id": incident_id}, "recursion_limit": 24},
    )
    calls = result.get("model_calls", [])
    proposal = result.get("proposed_action", {})
    valid = (
        result.get("workflow_state") in {"ESCALATED", "AWAITING_APPROVAL"}
        and len(calls) == 2
        and {item.get("component") for item in calls}
        == {"investigation_agent", "remediation_agent"}
        and all(str(item.get("model", "")).endswith(":free") for item in calls)
        and all(item.get("provider") not in {None, "", "mock"} for item in calls)
        and all(item.get("cost_usd") == "0" for item in calls)
        and all(int(item.get("tool_calls", 0)) == 1 for item in calls)
        and proposal.get("action_type") != "invalid_model_proposal"
        and proposal.get("namespace") == "target-app"
        and proposal.get("workload") == "rag-api"
        and len(executed) == 0
    )
    print(
        json.dumps(
            {
                "status": "passed" if valid else "failed",
                "workflow_state": result.get("workflow_state"),
                "model_calls": calls,
                "proposed_action_type": proposal.get("action_type"),
                "execution_count": len(executed),
                "external_cost_usd": "0",
            },
            sort_keys=True,
        ),
        flush=True,
    )
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
