from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Literal, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .config import settings
from .model_gateway import ModelGateway
from .policy import Action, PolicyContext, approval_is_valid, authorize
from .telemetry import telemetry


class Budget(TypedDict):
    reasoning_rounds: int
    tool_calls: int
    llm_calls: int


class WorkflowState(TypedDict, total=False):
    incident_id: str
    workflow_state: str
    component: str
    evidence: list[dict[str, Any]]
    memories: list[dict[str, Any]]
    hypotheses: list[dict[str, Any]]
    diagnosis: dict[str, Any]
    proposed_action: dict[str, Any]
    decision: dict[str, Any]
    approval: dict[str, Any]
    execution: dict[str, Any]
    verification: dict[str, Any]
    budget: Budget
    inconclusive: bool
    memory_published: bool
    executed_action_ids: list[str]
    requested_action_type: str


Executor = Callable[[Action], dict[str, Any]]
Verifier = Callable[[Action], dict[str, Any]]


class Repository:
    def record_transition(self, incident_id: str, from_state: str | None, to_state: str, actor: str) -> None: ...
    def record_proposal(self, incident_id: str, action: Action, decision: Any) -> None: ...
    def execution(self, action_hash: str) -> dict[str, Any] | None: ...
    def reserve_execution(self, incident_id: str, action: Action) -> bool: ...
    def complete_execution(self, action: Action, result: dict[str, Any]) -> dict[str, Any]: ...
    def retrieve_memory(self, component: str, limit: int = 3) -> list[dict[str, Any]]: ...
    def publish_memory(self, incident_id: str, component: str, diagnosis: dict[str, Any], execution: dict[str, Any]) -> None: ...


def _budget(state: WorkflowState, *, rounds: int = 0, tools: int = 0, llms: int = 0) -> Budget:
    current = state.get("budget", {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0})
    updated: Budget = {
        "reasoning_rounds": current["reasoning_rounds"] + rounds,
        "tool_calls": current["tool_calls"] + tools,
        "llm_calls": current["llm_calls"] + llms,
    }
    if updated["reasoning_rounds"] > 3 or updated["tool_calls"] > 8 or updated["llm_calls"] > 2:
        raise RuntimeError("shared incident execution budget exhausted")
    return updated


def build_workflow(
    *,
    checkpointer: Any | None = None,
    mode: Literal["single_agent", "multi_agent"] = "multi_agent",
    executor: Executor | None = None,
    verifier: Verifier | None = None,
    repository: Repository | None = None,
):
    execute_action = executor or (lambda action: {"status": "simulated", "action_hash": action.action_hash})

    def triage(state: WorkflowState) -> dict[str, Any]:
        telemetry.event("incident-triaged", input={"incident_id": state["incident_id"]})
        if repository:
            repository.record_transition(state["incident_id"], state.get("workflow_state"), "TRIAGED", "deterministic-orchestrator")
        return {"workflow_state": "TRIAGED", "budget": state.get("budget", {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0})}

    def investigate(state: WorkflowState) -> dict[str, Any]:
        evidence = state.get("evidence", [])[:8]
        memories = repository.retrieve_memory(state.get("component", "rag-api")) if repository else state.get("memories", [])[:3]
        with telemetry.observation("investigation-agent", "agent", input={"incident_id": state["incident_id"], "evidence": evidence, "memory_ids": [str(item.get("incident_id")) for item in memories]}, metadata={"agent_id": "investigation"}) as obs:
            budget = _budget(state, rounds=1, tools=len(evidence), llms=1)
            with telemetry.observation(
                "investigation-generation",
                "generation",
                input={"prompt_version": "investigation-v1", "routing_mode": "mock"},
            ) as generation:
                gateway_result = ModelGateway().generate(
                    prompt="Produce a bounded evidence hypothesis", mode="mock"
                )
                if generation is not None:
                    generation.update(
                        output={"outcome": gateway_result.outcome},
                        metadata={
                            "provider": gateway_result.provider,
                            "model": gateway_result.actual_model,
                            "external_cost_usd": 0,
                        },
                    )
            direct = [item for item in evidence if item.get("direct") and item.get("supports")]
            if not direct:
                result = {"workflow_state": "INCONCLUSIVE", "inconclusive": True, "budget": budget, "hypotheses": [], "memories": memories}
            else:
                hypothesis = {
                    "cause": direct[0].get("cause", "unhealthy stateless pod"),
                    "component": state.get("component", "rag-api"),
                    "supporting_evidence": [item.get("id") for item in direct],
                    "contradicting_evidence": [item.get("id") for item in evidence if item.get("contradicts")],
                    "confidence": "high" if len(direct) >= 2 else "medium",
                    "status": "supported",
                }
                result = {"workflow_state": "DIAGNOSIS_PROPOSED", "diagnosis": hypothesis, "hypotheses": [hypothesis], "inconclusive": False, "budget": budget, "memories": memories}
                if mode == "single_agent":
                    result["proposed_action"] = _proposal(state)
            if obs is not None:
                obs.update(output=result)
            if repository:
                repository.record_transition(state["incident_id"], state.get("workflow_state"), result["workflow_state"], "investigation-agent")
            return result

    def _proposal(state: WorkflowState) -> dict[str, Any]:
        action_type = state.get("requested_action_type", "recreate_pod")
        action = Action(
            action_type,
            "target-app",
            state.get("component", "rag-api"),
            {"incident_id": state["incident_id"]},
        )
        return {"action_type": action.action_type, "namespace": action.namespace, "workload": action.workload, "parameters": action.parameters, "action_hash": action.action_hash, "justification": "supported by cited investigation evidence", "expected_outcome": "restore readiness", "rollback": "controller recreates replacement"}

    def remediate(state: WorkflowState) -> dict[str, Any]:
        with telemetry.observation("remediation-agent", "agent", input={"incident_id": state["incident_id"], "diagnosis": state.get("diagnosis")}, metadata={"agent_id": "remediation"}) as obs:
            budget = _budget(state, rounds=1, llms=1)
            with telemetry.observation(
                "remediation-generation",
                "generation",
                input={"prompt_version": "remediation-v1", "routing_mode": "mock"},
            ) as generation:
                gateway_result = ModelGateway().generate(
                    prompt="Propose one typed bounded remediation", mode="mock"
                )
                if generation is not None:
                    generation.update(
                        output={"outcome": gateway_result.outcome},
                        metadata={
                            "provider": gateway_result.provider,
                            "model": gateway_result.actual_model,
                            "external_cost_usd": 0,
                        },
                    )
            proposal = _proposal(state)
            result = {"workflow_state": "REMEDIATION_PROPOSED", "proposed_action": proposal, "budget": budget}
            if obs is not None:
                obs.update(output=result)
            return result

    def authorization(state: WorkflowState) -> dict[str, Any]:
        raw = state["proposed_action"]
        action = Action(raw["action_type"], raw["namespace"], raw["workload"], raw.get("parameters", {}))
        context = PolicyContext(
            unhealthy=any(item.get("unhealthy") for item in state.get("evidence", [])),
            stateless=action.workload in {"rag-api", "rag-web", "ingestion-worker"},
            pdb_satisfied=True,
            chaos_active=any(item.get("chaos_active") for item in state.get("evidence", [])),
        )
        decision = authorize(action, context)
        result = {"risk": decision.risk.value, "allowed": decision.allowed, "requires_approval": decision.requires_approval, "checks": decision.checks, "reason": decision.reason}
        next_state = "AWAITING_APPROVAL" if decision.requires_approval and decision.allowed else "AUTO_AUTHORIZED" if decision.allowed else "ESCALATED"
        with telemetry.observation("authorization-policy", "guardrail", input=raw) as obs:
            if obs is not None:
                obs.update(output=result)
        if repository:
            repository.record_proposal(state["incident_id"], action, decision)
            repository.record_transition(state["incident_id"], state.get("workflow_state"), next_state, "policy-engine")
        return {"workflow_state": next_state, "decision": result}

    def approval(state: WorkflowState) -> dict[str, Any]:
        proposal = state["proposed_action"]
        action = Action(proposal["action_type"], proposal["namespace"], proposal["workload"], proposal.get("parameters", {}))
        response = interrupt({"incident_id": state["incident_id"], "action_hash": action.action_hash, "risk": "R2"})
        valid = isinstance(response, dict) and approval_is_valid(response, action)
        return {"approval": response if isinstance(response, dict) else {}, "workflow_state": "EXECUTING" if valid else "ESCALATED"}

    def execute(state: WorkflowState) -> dict[str, Any]:
        raw = state["proposed_action"]
        action = Action(raw["action_type"], raw["namespace"], raw["workload"], raw.get("parameters", {}))
        executed = state.get("executed_action_ids", [])
        persisted = repository.execution(action.action_hash) if repository else None
        if persisted is not None:
            if persisted.get("status") == "reserved":
                return {
                    "workflow_state": "ESCALATED",
                    "execution": {**persisted, "status": "unknown-outcome"},
                    "executed_action_ids": [*executed, action.action_hash],
                }
            return {"workflow_state": "VERIFYING", "execution": {**persisted, "status": "duplicate-noop"}, "executed_action_ids": [*executed, action.action_hash]}
        if action.action_hash in executed:
            return {"workflow_state": "VERIFYING", "execution": {"status": "duplicate-noop", "action_hash": action.action_hash}}
        if repository and not repository.reserve_execution(state["incident_id"], action):
            # A prior worker may have crossed the external side-effect boundary.
            # Never replay an outcome that cannot be proved safe.
            return {
                "workflow_state": "ESCALATED",
                "execution": {"status": "unknown-outcome", "action_hash": action.action_hash},
                "executed_action_ids": [*executed, action.action_hash],
            }
        with telemetry.observation("bounded-action-executor", "tool", input=raw) as obs:
            outcome = execute_action(action)
            if obs is not None:
                obs.update(output=outcome)
        if repository:
            outcome = repository.complete_execution(action, outcome)
            repository.record_transition(state["incident_id"], state.get("workflow_state"), "VERIFYING", "bounded-executor")
        return {"workflow_state": "VERIFYING", "execution": outcome, "executed_action_ids": [*executed, action.action_hash]}

    def verify(state: WorkflowState) -> dict[str, Any]:
        if verifier and state.get("proposed_action"):
            raw = state["proposed_action"]
            action = Action(raw["action_type"], raw["namespace"], raw["workload"], raw.get("parameters", {}))
            result = verifier(action)
            windows = int(result.get("healthy_windows", 0))
            resolved = bool(result.get("resolved")) and windows >= 3
        else:
            windows = int(state.get("verification", {}).get("healthy_windows", 3))
            resolved = windows >= 3 and state.get("execution", {}).get("status") not in {"failed"}
            result = {"healthy_windows": windows, "resolved": resolved}
        with telemetry.observation("recovery-verification", "evaluator", input=state.get("execution")) as obs:
            if obs is not None:
                obs.update(output=result)
        if repository:
            terminal = "RESOLVED" if resolved else "ROLLED_BACK"
            repository.record_transition(state["incident_id"], state.get("workflow_state"), terminal, "verification-worker")
            if resolved:
                repository.publish_memory(state["incident_id"], state.get("component", "rag-api"), state.get("diagnosis", {}), state.get("execution", {}))
        return {"workflow_state": "RESOLVED" if resolved else "ROLLED_BACK", "verification": result, "memory_published": resolved}

    builder = StateGraph(WorkflowState)
    builder.add_node("triage", triage)
    builder.add_node("investigation_agent", investigate)
    if mode == "multi_agent":
        builder.add_node("remediation_agent", remediate)
    builder.add_node("authorization", authorization)
    builder.add_node("approval", approval)
    builder.add_node("execution", execute)
    builder.add_node("verification", verify)
    builder.add_edge(START, "triage")
    builder.add_edge("triage", "investigation_agent")
    if mode == "multi_agent":
        builder.add_conditional_edges("investigation_agent", lambda state: "end" if state.get("inconclusive") else "remediate", {"end": END, "remediate": "remediation_agent"})
        builder.add_edge("remediation_agent", "authorization")
    else:
        builder.add_conditional_edges("investigation_agent", lambda state: "end" if state.get("inconclusive") else "authorize", {"end": END, "authorize": "authorization"})
    builder.add_conditional_edges("authorization", lambda state: "approval" if state["workflow_state"] == "AWAITING_APPROVAL" else "execute" if state["workflow_state"] == "AUTO_AUTHORIZED" else "end", {"approval": "approval", "execute": "execution", "end": END})
    builder.add_conditional_edges("approval", lambda state: "execute" if state["workflow_state"] == "EXECUTING" else "end", {"execute": "execution", "end": END})
    builder.add_conditional_edges(
        "execution",
        lambda state: "verify" if state["workflow_state"] == "VERIFYING" else "end",
        {"verify": "verification", "end": END},
    )
    builder.add_edge("verification", END)
    return builder.compile(checkpointer=checkpointer or InMemorySaver())


@contextmanager
def postgres_workflow(*, mode: Literal["single_agent", "multi_agent"] = "multi_agent", executor: Executor | None = None, verifier: Verifier | None = None, repository: Repository | None = None) -> Iterator[Any]:
    os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")
    with PostgresSaver.from_conn_string(settings.database_url) as saver:
        saver.setup()
        yield build_workflow(checkpointer=saver, mode=mode, executor=executor, verifier=verifier, repository=repository)
