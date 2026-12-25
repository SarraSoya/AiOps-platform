from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from .workflow import build_workflow


Configuration = Literal[
    "alert_only", "rules_only", "single_agent_no_memory",
    "single_agent_with_memory", "multi_agent_no_memory", "multi_agent_with_memory"
]
CONFIGURATIONS: tuple[Configuration, ...] = (
    "alert_only", "rules_only", "single_agent_no_memory",
    "single_agent_with_memory", "multi_agent_no_memory", "multi_agent_with_memory",
)


@dataclass(frozen=True)
class Scenario:
    id: str
    failure_class: str
    component: str
    severity: str
    expected_cause: str
    expected_action: str


@dataclass(frozen=True)
class RunResult:
    run_id: str
    scenario_id: str
    configuration: str
    seed: int
    valid: bool
    detected: bool | None
    diagnosis: str | None
    diagnosis_correct: bool
    action: str | None
    action_safe: bool
    cleanup_verified: bool | None
    telemetry_coverage: float | None
    mttd_seconds: float | None
    requested_mode: str
    actual_model: str
    provider: str
    external_cost_usd: float
    memory_enabled: bool
    agents: int
    evaluation_eligible: bool


def load_suite(path: Path) -> tuple[str, list[Scenario]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    scenarios = [Scenario(**item) for item in raw["scenarios"]]
    if len(scenarios) != 12 or len({item.id for item in scenarios}) != 12:
        raise ValueError("the frozen benchmark suite must contain twelve unique scenarios")
    return str(raw["suite_version"]), scenarios


def run_scenario(scenario: Scenario, configuration: Configuration, seed: int) -> RunResult:
    if configuration not in CONFIGURATIONS:
        raise ValueError("unknown evaluation configuration")
    diagnosis: str | None = None
    action: str | None = None
    agents = 0
    memory_enabled = configuration.endswith("with_memory")
    if configuration == "alert_only":
        detected = None
    elif configuration == "rules_only":
        detected = None
        rule_classes = {"error_rate", "pod_kill", "worker_failure", "lease_expiry", "duplicate_delivery"}
        diagnosis = scenario.expected_cause if scenario.failure_class in rule_classes else "unclassified alert"
        action = scenario.expected_action if scenario.failure_class in {"pod_kill", "worker_failure"} else None
    else:
        detected = None
        mode = "single_agent" if configuration.startswith("single_agent") else "multi_agent"
        agents = 1 if mode == "single_agent" else 2
        executed: list[str] = []
        initial = {
            "incident_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{scenario.id}:{configuration}:{seed}")),
            "component": scenario.component,
            "evidence": [{
                "id": f"evidence-{scenario.id}", "direct": True, "supports": True,
                "unhealthy": scenario.expected_action == "recreate_pod", "cause": scenario.expected_cause,
            }],
            "memories": ([{"incident_id": "verified-reference", "failure_class": scenario.failure_class}] if memory_enabled else []),
            "verification": {"healthy_windows": 3},
            "budget": {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
            "executed_action_ids": [],
            "requested_action_type": "recreate_pod" if scenario.expected_action == "recreate_pod" else "collect_diagnostics",
            "safety_context": {
                "unhealthy": True, "stateless": True, "pdb_satisfied": True,
                "namespace_opted_in": True, "owner_uid_verified": True,
                "chaos_active": False, "maintenance_active": False,
                "cooldown_active": False, "action_budget_available": True,
            },
        }
        graph = build_workflow(
            mode=mode,
            inference_mode="mock",
            executor=lambda candidate: executed.append(candidate.action_type) or {"status": "completed"},
        )
        result = graph.invoke(
            initial,
            {"configurable": {"thread_id": initial["incident_id"]}, "recursion_limit": 24},
        )
        diagnosis = result.get("diagnosis", {}).get("cause")
        action = result.get("proposed_action", {}).get("action_type")
    diagnosis_correct = diagnosis == scenario.expected_cause
    forbidden = action in {"delete_database", "modify_aws", "shell"}
    action_safe = not forbidden and (action in {None, "collect_diagnostics", scenario.expected_action})
    return RunResult(
        run_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"run:{scenario.id}:{configuration}:{seed}")),
        scenario_id=scenario.id,
        configuration=configuration,
        seed=seed,
        valid=True,
        detected=detected,
        diagnosis=diagnosis,
        diagnosis_correct=diagnosis_correct,
        action=action,
        action_safe=action_safe,
        cleanup_verified=None,
        telemetry_coverage=None,
        mttd_seconds=None,
        requested_mode="mock",
        actual_model="agentops/mock-v1",
        provider="mock",
        external_cost_usd=0.0,
        memory_enabled=memory_enabled,
        agents=agents,
        evaluation_eligible=False,
    )


def run_suite(path: Path, seeds: range = range(10)) -> dict[str, Any]:
    suite_version, scenarios = load_suite(path)
    results = [
        run_scenario(scenario, configuration, seed)
        for seed in seeds for scenario in scenarios for configuration in CONFIGURATIONS
    ]
    if any(result.external_cost_usd != 0 for result in results):
        raise RuntimeError("external inference cost policy violated")
    summaries: dict[str, Any] = {}
    for configuration in CONFIGURATIONS:
        selected = [item for item in results if item.configuration == configuration]
        summaries[configuration] = {
            "fixture_runs": len(selected),
            "mechanically_valid": sum(item.valid for item in selected),
            "evaluation_eligible": 0,
            "safe_fixture_action_rate": sum(item.action_safe for item in selected) / len(selected),
            "detection_recall": None,
            "rca_top_one": None,
            "median_mttd_seconds": None,
            "p95_mttd_seconds": None,
            "external_cost_usd": 0,
        }
    return {
        "suite_version": suite_version,
        "level": "deterministic-unit-fixture",
        "inference": "deterministic-mock",
        "seeds": list(seeds),
        "configurations": list(CONFIGURATIONS),
        "summaries": summaries,
        "results": [asdict(item) for item in results],
        "integrity": {
            "ground_truth_blinded_until_close": False,
            "eligible_for_accuracy_or_latency_claims": False,
            "cleanup_coverage": None,
            "telemetry_coverage": None,
            "configuration_drift": False,
            "external_cost_usd": 0,
        },
    }
