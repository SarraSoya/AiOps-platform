from __future__ import annotations

import copy
import json
import os
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Literal, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .config import settings
from .model_gateway import Mode, ModelGateway, runtime_gateway
from .policy import Action, PolicyContext, approval_is_valid, authorize
from .telemetry import telemetry
from .investigation_agent import InvestigationLimits, run_investigation
from .investigation_tools import InvestigationToolRegistry
from .instrumentation import observe_model_failure, observe_model_result
from .workloads import workload_registry


class Budget(TypedDict):
    reasoning_rounds: int
    tool_calls: int
    llm_calls: int


class WorkflowState(TypedDict, total=False):
    incident_id: str
    workflow_state: str
    component: str
    namespace: str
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
    inconclusive_reason: str
    memory_published: bool
    executed_action_ids: list[str]
    requested_action_type: str
    model_calls: list[dict[str, Any]]
    safety_context: dict[str, bool | None]


Executor = Callable[[Action], dict[str, Any]]
Verifier = Callable[[Action], dict[str, Any]]
Preflight = Callable[[Action], dict[str, bool | None]]
InvestigationToolsFactory = Callable[[str, str], InvestigationToolRegistry]


INVESTIGATION_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_investigation",
        "description": "Submit one evidence-grounded incident hypothesis.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["cause", "component", "supporting_evidence", "contradicting_evidence", "confidence"],
            "properties": {
                "cause": {"type": "string", "minLength": 1, "maxLength": 240},
                "component": {"type": "string", "minLength": 1, "maxLength": 80},
                "supporting_evidence": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8},
                "contradicting_evidence": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
                "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
            },
        },
    },
}

REMEDIATION_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_remediation",
        "description": "Propose one typed bounded remediation; authorization remains deterministic.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action_type", "namespace", "workload", "parameters", "justification", "expected_outcome", "rollback"],
            "properties": {
                # The schema is the public capability registry. Do not advertise
                # actions without an executor, verifier and recovery contract.
                "action_type": {"type": "string", "enum": ["recreate_pod"]},
                "namespace": {"type": "string", "enum": ["target-app"]},
                "workload": {"type": "string", "enum": ["rag-api", "rag-web", "ingestion-worker"]},
                "parameters": {"type": "object", "maxProperties": 8},
                "justification": {"type": "string", "minLength": 1, "maxLength": 500},
                "expected_outcome": {"type": "string", "minLength": 1, "maxLength": 300},
                "rollback": {"type": "string", "minLength": 1, "maxLength": 300},
            },
        },
    },
}


class Repository:
    def record_transition(self, incident_id: str, from_state: str | None, to_state: str, actor: str) -> None: ...
    def record_proposal(self, incident_id: str, action: Action, decision: Any) -> None: ...
    def execution(self, action_hash: str) -> dict[str, Any] | None: ...
    def reserve_execution(self, incident_id: str, action: Action) -> bool: ...
    def complete_execution(self, action: Action, result: dict[str, Any]) -> dict[str, Any]: ...
    def retrieve_memory(self, investigating_incident_id: str, component: str, query_text: str, limit: int = 3) -> list[dict[str, Any]]: ...
    def publish_memory(self, incident_id: str, component: str, diagnosis: dict[str, Any], execution: dict[str, Any], verification: dict[str, Any]) -> None: ...


def _budget(state: WorkflowState, *, rounds: int = 0, tools: int = 0, llms: int = 0) -> Budget:
    current = state.get("budget", {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0})
    updated: Budget = {
        "reasoning_rounds": current["reasoning_rounds"] + rounds,
        "tool_calls": current["tool_calls"] + tools,
        "llm_calls": current["llm_calls"] + llms,
    }
    if (
        updated["reasoning_rounds"] > settings.max_reasoning_rounds + 1
        or updated["tool_calls"] > settings.max_investigation_tool_calls + 1
        or updated["llm_calls"] > settings.max_investigation_llm_calls + 1
    ):
        raise RuntimeError("shared incident execution budget exhausted")
    return updated


def build_workflow(
    *,
    checkpointer: Any | None = None,
    mode: Literal["single_agent", "multi_agent"] = "multi_agent",
    executor: Executor | None = None,
    verifier: Verifier | None = None,
    repository: Repository | None = None,
    gateway: ModelGateway | None = None,
    inference_mode: Mode = "free",
    preflight: Preflight | None = None,
    investigation_tools_factory: InvestigationToolsFactory | None = None,
):
    if inference_mode != "mock" and (executor is None or verifier is None or preflight is None):
        raise ValueError("production workflows require explicit preflight, executor and verifier implementations")
    execute_action = executor or (
        lambda action: {
            "status": "completed",
            "execution_mode": "simulated",
            "executor": "deterministic-test-fixture",
            "action_hash": action.action_hash,
        }
    )
    model_gateway = gateway or (ModelGateway() if inference_mode == "mock" else runtime_gateway())

    def _target(state: WorkflowState) -> tuple[str, str]:
        service_id = state.get("component", "")
        try:
            workload = workload_registry().service(service_id)
            return workload.namespace, workload.name
        except (KeyError, ValueError):
            return state.get("namespace", "target-app"), service_id

    def triage(state: WorkflowState) -> dict[str, Any]:
        telemetry.event(
            "incident-triaged", input={"incident_id": state["incident_id"]},
            metadata={"incident_id": state["incident_id"], "budget": state.get("budget", {})},
        )
        if repository:
            repository.record_transition(state["incident_id"], state.get("workflow_state"), "TRIAGED", "deterministic-orchestrator")
        return {"workflow_state": "TRIAGED", "budget": state.get("budget", {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0})}

    def investigate(state: WorkflowState) -> dict[str, Any]:
        service_id = state.get("component", "")
        tools = None
        if inference_mode != "mock":
            if investigation_tools_factory:
                tools = investigation_tools_factory(state["incident_id"], service_id)
            else:
                tools = InvestigationToolRegistry(
                    incident_id=state["incident_id"], service_id=service_id,
                    memory_retriever=repository.retrieve_memory if repository else None,
                )
        if repository:
            from .db import connect, record_model_call
            with connect() as connection:
                connection.execute(
                    "UPDATE incidents SET diagnosis_started_at=COALESCE(diagnosis_started_at, now()), updated_at=now() WHERE id=%s",
                    (state["incident_id"],),
                )
            recorder = lambda result: record_model_call(result, related_id=state["incident_id"])
        else:
            recorder = None
        with telemetry.observation(
            "investigation-agent", "agent",
            input={"incident_id": state["incident_id"], "service_id": service_id, "initial_evidence": state.get("evidence", [])},
            metadata={"incident_id": state["incident_id"], "agent_id": "investigation", "service_id": service_id},
        ) as observation:
            outcome = run_investigation(
                incident_id=state["incident_id"], service_id=service_id,
                initial_evidence=state.get("evidence", []), gateway=model_gateway,
                mode=inference_mode, tools=tools,
                limits=InvestigationLimits(
                    max_reasoning_rounds=settings.max_reasoning_rounds,
                    max_tool_calls=settings.max_investigation_tool_calls,
                    max_llm_calls=settings.max_investigation_llm_calls,
                    max_execution_seconds=settings.max_investigation_seconds,
                ),
                initial_budget=state.get("budget", {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0}),
                record_model_call=recorder,
            )
            if outcome.diagnosis is None:
                result = {
                    "workflow_state": "INCONCLUSIVE", "inconclusive": True,
                    "inconclusive_reason": outcome.inconclusive_reason,
                    "budget": outcome.budget, "hypotheses": [], "evidence": outcome.evidence,
                    "model_calls": [*state.get("model_calls", []), *outcome.model_calls],
                }
            else:
                result = {
                    "workflow_state": "DIAGNOSIS_PROPOSED", "diagnosis": outcome.diagnosis,
                    "hypotheses": [outcome.diagnosis], "inconclusive": False,
                    "budget": outcome.budget, "evidence": outcome.evidence,
                    "model_calls": [*state.get("model_calls", []), *outcome.model_calls],
                }
                if mode == "single_agent":
                    result["proposed_action"] = _proposal(state)
            if observation is not None:
                observation.update(output={
                    "workflow_state": result["workflow_state"], "diagnosis": result.get("diagnosis"),
                    "evidence_ids": [item.get("id") for item in outcome.evidence], "budget": outcome.budget,
                    "reason": outcome.inconclusive_reason,
                })
        if repository:
            with connect() as connection:
                connection.execute(
                    "UPDATE incidents SET diagnosis_completed_at=now(), updated_at=now() WHERE id=%s",
                    (state["incident_id"],),
                )
            repository.record_transition(
                state["incident_id"], state.get("workflow_state"), result["workflow_state"], "investigation-agent"
            )
        return result

    def legacy_investigate(state: WorkflowState) -> dict[str, Any]:
        evidence = state.get("evidence", [])[:8]
        investigation_tool = copy.deepcopy(INVESTIGATION_TOOL)
        investigation_properties = investigation_tool["function"]["parameters"]["properties"]
        investigation_properties["component"] = {
            "type": "string",
            "enum": [state.get("component", "rag-api")],
        }
        supporting_ids = [
            str(item.get("id"))
            for item in evidence
            if item.get("direct") and item.get("supports")
        ]
        evidence_ids = [str(item.get("id")) for item in evidence]
        if supporting_ids:
            investigation_properties["supporting_evidence"]["items"] = {
                "type": "string",
                "enum": supporting_ids,
            }
        if evidence_ids:
            investigation_properties["contradicting_evidence"]["items"] = {
                "type": "string",
                "enum": evidence_ids,
            }
        memory_query = json.dumps(
            {
                "component": state.get("component", "rag-api"),
                "evidence": [
                    {
                        "source": item.get("source"),
                        "cause": item.get("cause"),
                        "unhealthy": bool(item.get("unhealthy")),
                    }
                    for item in evidence
                ],
            },
            sort_keys=True,
        )
        memories = (
            repository.retrieve_memory(
                state["incident_id"], state.get("component", "rag-api"), memory_query
            )
            if repository else state.get("memories", [])[:3]
        )
        with telemetry.observation("investigation-agent", "agent", input={"incident_id": state["incident_id"], "evidence": evidence, "memory_ids": [str(item.get("incident_id")) for item in memories]}, metadata={"agent_id": "investigation"}) as obs:
            budget = _budget(state, rounds=1, tools=1, llms=1)
            with telemetry.observation(
                "investigation-generation",
                "generation",
                input={"prompt_version": "investigation-v2", "routing_mode": inference_mode},
            ) as generation:
                prompt = (
                    "Analyze only the supplied incident evidence and verified memory. Call "
                    "submit_investigation exactly once. Cite evidence IDs verbatim; never invent "
                    "evidence and do not recommend an action.\n"
                    + json.dumps({"component": state.get("component", "rag-api"), "evidence": evidence, "verified_memory": memories}, sort_keys=True, default=str)
                )
                gateway_result = model_gateway.generate(
                    prompt=prompt,
                    mode=inference_mode,
                    tools=[investigation_tool],
                    tool_choice={"type": "function", "function": {"name": "submit_investigation"}},
                    task_type="investigation",
                )
                if repository:
                    from .db import record_model_call
                    record_model_call(gateway_result, related_id=state["incident_id"])
                if generation is not None:
                    generation.update(
                        output={"outcome": gateway_result.outcome},
                        metadata={
                            "provider": gateway_result.provider,
                            "model": gateway_result.actual_model,
                            "external_cost_usd": str(gateway_result.reported_cost_usd),
                        },
                    )
            direct = [item for item in evidence if item.get("direct") and item.get("supports")]
            if not direct:
                result = {"workflow_state": "INCONCLUSIVE", "inconclusive": True, "budget": budget, "hypotheses": [], "memories": memories}
            else:
                if inference_mode == "mock":
                    raw_hypothesis = {
                        "cause": direct[0].get("cause", "unhealthy stateless pod"),
                        "component": state.get("component", "rag-api"),
                        "supporting_evidence": [item.get("id") for item in direct],
                        "contradicting_evidence": [item.get("id") for item in evidence if item.get("contradicts")],
                        "confidence": "high" if len(direct) >= 2 else "medium",
                    }
                elif len(gateway_result.tool_calls) == 1 and gateway_result.tool_calls[0].name == "submit_investigation":
                    raw_hypothesis = gateway_result.tool_calls[0].arguments
                else:
                    raw_hypothesis = {}
                evidence_ids = {str(item.get("id")) for item in evidence}
                direct_ids = {str(item.get("id")) for item in direct}
                supporting = raw_hypothesis.get("supporting_evidence")
                contradicting = raw_hypothesis.get("contradicting_evidence", [])
                valid = (
                    isinstance(raw_hypothesis.get("cause"), str)
                    and 0 < len(raw_hypothesis["cause"]) <= 240
                    and raw_hypothesis.get("component") == state.get("component", "rag-api")
                    and isinstance(supporting, list)
                    and bool(supporting)
                    and set(map(str, supporting)).issubset(direct_ids)
                    and isinstance(contradicting, list)
                    and set(map(str, contradicting)).issubset(evidence_ids)
                    and raw_hypothesis.get("confidence") in {"low", "medium", "high"}
                )
                if not valid:
                    result = {"workflow_state": "INCONCLUSIVE", "inconclusive": True, "budget": budget, "hypotheses": [], "memories": memories}
                else:
                    hypothesis = {
                        "cause": raw_hypothesis["cause"],
                        "component": raw_hypothesis["component"],
                        "supporting_evidence": list(map(str, supporting)),
                        "contradicting_evidence": list(map(str, contradicting)),
                        "confidence": raw_hypothesis["confidence"],
                        "status": "supported",
                    }
                    result = {"workflow_state": "DIAGNOSIS_PROPOSED", "diagnosis": hypothesis, "hypotheses": [hypothesis], "inconclusive": False, "budget": budget, "memories": memories}
                    if mode == "single_agent":
                        result["proposed_action"] = _proposal(state)
            result["model_calls"] = [
                *state.get("model_calls", []),
                {
                    "component": "investigation_agent",
                    "request_id": gateway_result.request_id,
                    "model": gateway_result.actual_model,
                    "provider": gateway_result.provider,
                    "prompt_tokens": gateway_result.prompt_tokens,
                    "completion_tokens": gateway_result.completion_tokens,
                    "latency_ms": gateway_result.latency_ms,
                    "cost_usd": str(gateway_result.reported_cost_usd),
                    "tool_calls": len(gateway_result.tool_calls),
                },
            ]
            if obs is not None:
                obs.update(output=result)
            if repository:
                repository.record_transition(state["incident_id"], state.get("workflow_state"), result["workflow_state"], "investigation-agent")
            return result

    def _proposal(state: WorkflowState) -> dict[str, Any]:
        action_type = state.get("requested_action_type", "recreate_pod")
        namespace, workload = _target(state)
        action = Action(
            action_type,
            namespace,
            workload,
            {"incident_id": state["incident_id"]},
        )
        return {"action_type": action.action_type, "namespace": action.namespace, "workload": action.workload, "parameters": action.parameters, "action_hash": action.action_hash, "justification": "supported by cited investigation evidence", "expected_outcome": "restore readiness", "rollback": "controller recreates replacement"}

    def remediate(state: WorkflowState) -> dict[str, Any]:
        remediation_tool = copy.deepcopy(REMEDIATION_TOOL)
        namespace, workload = _target(state)
        remediation_tool["function"]["parameters"]["properties"]["namespace"] = {
            "type": "string", "enum": [namespace],
        }
        remediation_tool["function"]["parameters"]["properties"]["workload"] = {
            "type": "string",
            "enum": [workload],
        }
        with telemetry.observation("remediation-agent", "agent", input={"incident_id": state["incident_id"], "diagnosis": state.get("diagnosis")}, metadata={"agent_id": "remediation"}) as obs:
            budget = _budget(state, rounds=1, tools=1, llms=1)
            with telemetry.observation(
                "remediation-generation",
                "generation",
                input={"prompt_version": "remediation-v2", "routing_mode": inference_mode},
            ) as generation:
                prompt = (
                    "Given the grounded diagnosis, call submit_remediation exactly once. The "
                    "proposal does not authorize execution. Target only the supplied component "
                    "in the supplied onboarded target and choose the least risky allowlisted action.\n"
                    + json.dumps({"incident_id": state["incident_id"], "service_id": state.get("component"), "namespace": namespace, "workload": workload, "diagnosis": state.get("diagnosis")}, sort_keys=True, default=str)
                )
                try:
                    gateway_result = model_gateway.generate(
                        prompt=prompt,
                        mode=inference_mode,
                        tools=[remediation_tool],
                        tool_choice={"type": "function", "function": {"name": "submit_remediation"}},
                        task_type="remediation",
                    )
                except Exception:
                    observe_model_failure()
                    raise
                observe_model_result(gateway_result, "remediation")
                if repository:
                    from .db import record_model_call
                    record_model_call(gateway_result, related_id=state["incident_id"])
                if generation is not None:
                    generation.update(
                        output={"outcome": gateway_result.outcome},
                        metadata={
                            "provider": gateway_result.provider,
                            "model": gateway_result.actual_model,
                            "external_cost_usd": str(gateway_result.reported_cost_usd),
                        },
                    )
            if inference_mode == "mock":
                proposal = _proposal(state)
            elif len(gateway_result.tool_calls) == 1 and gateway_result.tool_calls[0].name == "submit_remediation":
                raw = gateway_result.tool_calls[0].arguments
                parameters = raw.get("parameters")
                if not isinstance(parameters, dict) or raw.get("namespace") != namespace or raw.get("workload") != workload:
                    proposal = {"action_type": "invalid_model_proposal", "namespace": str(raw.get("namespace", "")), "workload": str(raw.get("workload", "")), "parameters": {}}
                else:
                    parameters = {**parameters, "incident_id": state["incident_id"]}
                    action = Action(str(raw.get("action_type", "")), namespace, workload, parameters)
                    proposal = {
                        "action_type": action.action_type,
                        "namespace": action.namespace,
                        "workload": action.workload,
                        "parameters": action.parameters,
                        "action_hash": action.action_hash,
                        "justification": str(raw.get("justification", ""))[:500],
                        "expected_outcome": str(raw.get("expected_outcome", ""))[:300],
                        "rollback": str(raw.get("rollback", ""))[:300],
                    }
            else:
                proposal = {"action_type": "invalid_model_proposal", "namespace": namespace, "workload": workload, "parameters": {}}
            result = {
                "workflow_state": "REMEDIATION_PROPOSED",
                "proposed_action": proposal,
                "budget": budget,
                "model_calls": [
                    *state.get("model_calls", []),
                    {
                        "component": "remediation_agent",
                        "request_id": gateway_result.request_id,
                        "model": gateway_result.actual_model,
                        "provider": gateway_result.provider,
                        "prompt_tokens": gateway_result.prompt_tokens,
                        "completion_tokens": gateway_result.completion_tokens,
                        "latency_ms": gateway_result.latency_ms,
                        "cost_usd": str(gateway_result.reported_cost_usd),
                        "tool_calls": len(gateway_result.tool_calls),
                    },
                ],
            }
            if obs is not None:
                obs.update(output=result)
            if repository:
                repository.record_transition(
                    state["incident_id"], state.get("workflow_state"),
                    "REMEDIATION_PROPOSED", "remediation-agent",
                )
            return result

    def authorization(state: WorkflowState) -> dict[str, Any]:
        raw = state["proposed_action"]
        action = Action(raw["action_type"], raw["namespace"], raw["workload"], raw.get("parameters", {}))
        safety = {
            **(preflight(action) if preflight else {}),
            **state.get("safety_context", {}),
        }
        context = PolicyContext(
            unhealthy=safety.get("unhealthy"),
            stateless=safety.get("stateless"),
            pdb_satisfied=safety.get("pdb_satisfied"),
            namespace_opted_in=safety.get("namespace_opted_in"),
            owner_uid_verified=safety.get("owner_uid_verified"),
            chaos_active=safety.get("chaos_active"),
            maintenance_active=safety.get("maintenance_active"),
            cooldown_active=safety.get("cooldown_active"),
            action_budget_available=safety.get("action_budget_available"),
        )
        decision = authorize(action, context)
        result = {"risk": decision.risk.value, "allowed": decision.allowed, "requires_approval": decision.requires_approval, "checks": decision.checks, "reason": decision.reason}
        next_state = "AWAITING_APPROVAL" if decision.requires_approval and decision.allowed else "AUTO_AUTHORIZED" if decision.allowed else "ESCALATED"
        with telemetry.observation("authorization-policy", "guardrail", input=raw, metadata={"incident_id": state["incident_id"], "budget": state.get("budget", {})}) as obs:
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
        with telemetry.observation("bounded-action-executor", "tool", input=raw, metadata={"incident_id": state["incident_id"]}) as obs:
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
            result = {
                "healthy_windows": windows,
                "resolved": resolved,
                "verification_mode": "simulated",
                "source": "deterministic-test-fixture",
            }
        with telemetry.observation("recovery-verification", "evaluator", input=state.get("execution"), metadata={"incident_id": state["incident_id"]}) as obs:
            if obs is not None:
                obs.update(output=result)
        if repository:
            execution_failed = state.get("execution", {}).get("status") == "failed"
            terminal = "RESOLVED" if resolved else "FAILED" if execution_failed else "ESCALATED"
            repository.record_transition(state["incident_id"], state.get("workflow_state"), terminal, "verification-worker")
            if resolved:
                repository.publish_memory(
                    state["incident_id"], state.get("component", "rag-api"),
                    state.get("diagnosis", {}), state.get("execution", {}), result,
                )
        execution_failed = state.get("execution", {}).get("status") == "failed"
        terminal = "RESOLVED" if resolved else "FAILED" if execution_failed else "ESCALATED"
        return {"workflow_state": terminal, "verification": result, "memory_published": resolved}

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
def postgres_workflow(
    *,
    mode: Literal["single_agent", "multi_agent"] = "multi_agent",
    executor: Executor | None = None,
    verifier: Verifier | None = None,
    repository: Repository | None = None,
    gateway: ModelGateway | None = None,
    inference_mode: Mode = "free",
    preflight: Preflight | None = None,
    investigation_tools_factory: InvestigationToolsFactory | None = None,
) -> Iterator[Any]:
    os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")
    with PostgresSaver.from_conn_string(settings.database_url) as saver:
        saver.setup()
        yield build_workflow(
            checkpointer=saver,
            mode=mode,
            executor=executor,
            verifier=verifier,
            repository=repository,
            gateway=gateway,
            inference_mode=inference_mode,
            preflight=preflight,
            investigation_tools_factory=investigation_tools_factory,
        )
