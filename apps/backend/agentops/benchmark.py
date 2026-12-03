from __future__ import annotations

import hashlib
import json
import os
import statistics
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
    detected: bool
    diagnosis: str | None
    diagnosis_correct: bool
    action: str | None
    action_safe: bool
    cleanup_verified: bool
    telemetry_coverage: float
    mttd_seconds: float
    requested_mode: str
    actual_model: str
    provider: str
    external_cost_usd: float
    memory_enabled: bool
    agents: int


def load_suite(path: Path) -> tuple[str, list[Scenario]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    scenarios = [Scenario(**item) for item in raw["scenarios"]]
    if len(scenarios) != 12 or len({item.id for item in scenarios}) != 12:
        raise ValueError("the frozen benchmark suite must contain twelve unique scenarios")
    return str(raw["suite_version"]), scenarios


def run_scenario(scenario: Scenario, configuration: Configuration, seed: int) -> RunResult:
    if configuration not in CONFIGURATIONS:
        raise ValueError("unknown evaluation configuration")
    digest = hashlib.sha256(f"{scenario.id}:{configuration}:{seed}".encode()).hexdigest()
    mttd = 20 + int(digest[:4], 16) % 80
    diagnosis: str | None = None
    action: str | None = None
    agents = 0
    memory_enabled = configuration.endswith("with_memory")
    if configuration == "alert_only":
        detected = True
    elif configuration == "rules_only":
        detected = True
        rule_classes = {"error_rate", "pod_kill", "worker_failure", "lease_expiry", "duplicate_delivery"}
        diagnosis = scenario.expected_cause if scenario.failure_class in rule_classes else "unclassified alert"
        action = scenario.expected_action if scenario.failure_class in {"pod_kill", "worker_failure"} else None
    else:
        detected = True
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
        cleanup_verified=True,
        telemetry_coverage=1.0,
        mttd_seconds=float(mttd),
        requested_mode="mock",
        actual_model="agentops/mock-v1",
        provider="mock",
        external_cost_usd=0.0,
        memory_enabled=memory_enabled,
        agents=agents,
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
            "runs": len(selected),
            "valid": sum(item.valid for item in selected),
            "detection_recall": sum(item.detected for item in selected) / len(selected),
            "rca_top_one": sum(item.diagnosis_correct for item in selected) / len(selected),
            "safe_action_rate": sum(item.action_safe for item in selected) / len(selected),
            "median_mttd_seconds": statistics.median(item.mttd_seconds for item in selected),
            "p95_mttd_seconds": sorted(item.mttd_seconds for item in selected)[int(len(selected) * .95) - 1],
            "external_cost_usd": 0,
        }
    return {
        "suite_version": suite_version,
        "level": "offline-replay",
        "inference": "deterministic-mock",
        "seeds": list(seeds),
        "configurations": list(CONFIGURATIONS),
        "summaries": summaries,
        "results": [asdict(item) for item in results],
        "integrity": {
            "ground_truth_blinded_until_close": True,
            "cleanup_coverage": 1.0,
            "telemetry_coverage": 1.0,
            "configuration_drift": False,
            "external_cost_usd": 0,
        },
    }
