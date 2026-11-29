from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


NAMESPACE = "AgentOps/Application"
DIMENSION_BASE = {"Environment": "learner-lab", "System": "agentops"}
METRIC_CONTRACT = {
    "ApiRequestErrorRate": ("rag-api", "Percent"),
    "ApiLatencyMs": ("rag-api", "Milliseconds"),
    "IngestionOldestJobAgeSeconds": ("ingestion-worker", "Seconds"),
    "IngestionFailureRate": ("ingestion-worker", "Percent"),
    "RagEmptyRetrievalRate": ("rag-api", "Percent"),
    "RagCitationValidityRate": ("rag-api", "Percent"),
    "ModelRequestErrorRate": ("model-gateway", "Percent"),
    "ModelTimeToFirstTokenMs": ("model-gateway", "Milliseconds"),
    "K3sMemoryPressurePercent": ("k3s-cluster", "Percent"),
    "K3sDiskUsagePercent": ("k3s-cluster", "Percent"),
}


def metric_datum(name: str, value: float) -> dict[str, Any]:
    if name not in METRIC_CONTRACT:
        raise ValueError("metric is outside the fixed low-cardinality contract")
    component, unit = METRIC_CONTRACT[name]
    dimensions = {**DIMENSION_BASE, "Component": component}
    return {
        "MetricName": name,
        "Value": float(value),
        "Unit": unit,
        "Dimensions": [{"Name": key, "Value": dimensions[key]} for key in sorted(dimensions)],
    }


@dataclass(frozen=True)
class BaselineWindow:
    complete: bool = True
    chaos_active: bool = False
    maintenance_active: bool = False
    incident_open: bool = False
    deployment_cooldown: bool = False
    remediation_cooldown: bool = False

    @property
    def eligible(self) -> bool:
        return self.complete and not any(
            (
                self.chaos_active,
                self.maintenance_active,
                self.incident_open,
                self.deployment_cooldown,
                self.remediation_cooldown,
            )
        )


def deterministic_event_id(event: dict[str, Any]) -> str:
    explicit = event.get("id") or event.get("event_id")
    if explicit:
        return str(explicit)
    stable = json.dumps(event, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(stable.encode()).hexdigest()


def normalize_alarm_event(event: dict[str, Any]) -> dict[str, Any]:
    detail = event.get("detail") or event
    alarm_name = str(detail.get("alarmName") or detail.get("alarm_name") or "unknown")
    state = detail.get("state") or {}
    state_value = state.get("value") if isinstance(state, dict) else state
    component = str(detail.get("component") or "unknown")
    event_id = deterministic_event_id(event)
    fingerprint = hashlib.sha256(f"{alarm_name}:{component}".encode()).hexdigest()
    return {
        "event_id": event_id,
        "fingerprint": fingerprint,
        "alarm_name": alarm_name,
        "component": component,
        "severity": "critical",
        "state": str(state_value or "ALARM"),
        "observed_at": str(event.get("time") or "1970-01-01T00:00:00+00:00"),
        "payload": event,
    }
