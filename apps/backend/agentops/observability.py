from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable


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

ACTIVE_STATES = {"ALARM", "FIRING", "ACTIVE", "WARNING", "CRITICAL"}
RESOLVED_STATES = {"OK", "RESOLVED", "RECOVERED", "NORMAL", "INACTIVE"}
SEVERITIES = {"critical", "high", "warning", "medium", "low", "info"}


class InvalidSignal(ValueError):
    """The source envelope cannot be safely converted into an incident signal."""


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


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidSignal(f"{field} is required")
    return value.strip()


def _timestamp(value: Any, field: str) -> str:
    text = _required_text(value, field)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise InvalidSignal(f"{field} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None:
        raise InvalidSignal(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _severity(value: Any, *, default: str = "warning") -> str:
    candidate = str(value or default).strip().lower()
    aliases = {"warn": "warning", "error": "high", "fatal": "critical", "severe": "critical"}
    candidate = aliases.get(candidate, candidate)
    return candidate if candidate in SEVERITIES else default


def _state(value: Any) -> str:
    candidate = _required_text(value, "state").upper()
    if candidate not in ACTIVE_STATES | RESOLVED_STATES:
        raise InvalidSignal(f"unsupported signal state: {candidate}")
    return "RESOLVED" if candidate in RESOLVED_STATES else "ACTIVE"


def _dimensions(detail: dict[str, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    candidates: list[Any] = [detail.get("dimensions")]
    configuration = detail.get("configuration")
    if isinstance(configuration, dict):
        for metric in configuration.get("metrics") or []:
            if not isinstance(metric, dict):
                continue
            definition = metric.get("metricStat", {}).get("metric", {})
            candidates.append(definition.get("dimensions"))
    for candidate in candidates:
        if isinstance(candidate, dict):
            found.update({str(key): str(value) for key, value in candidate.items()})
        elif isinstance(candidate, list):
            for item in candidate:
                if isinstance(item, dict) and item.get("name") and item.get("value"):
                    found[str(item["name"])] = str(item["value"])
                elif isinstance(item, dict) and item.get("Name") and item.get("Value"):
                    found[str(item["Name"])] = str(item["Value"])
    return found


def _component(values: Iterable[Any], signal_name: str) -> str:
    for value in values:
        if isinstance(value, str) and value.strip() and value.strip().lower() != "unknown":
            return value.strip()[:80]
    lowered = signal_name.lower()
    for component, _ in METRIC_CONTRACT.values():
        if component in lowered:
            return component
    raise InvalidSignal("component cannot be derived from the source envelope")


def _normalized(
    *, event: dict[str, Any], source: str, signal_name: str, component: str,
    severity: str, state: str, observed_at: str, cluster: str = "unknown",
    namespace: str = "unknown", resource_uid: str = "unknown", event_id: str | None = None,
) -> dict[str, Any]:
    identity = {
        "source": source,
        "cluster": cluster or "unknown",
        "namespace": namespace or "unknown",
        "resource_uid": resource_uid or component,
        "signal": signal_name,
    }
    fingerprint = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "event_id": event_id or deterministic_event_id(event),
        "fingerprint": fingerprint,
        "source": source,
        "signal_name": signal_name,
        "alarm_name": signal_name,
        "component": component,
        "severity": severity,
        "state": state,
        "observed_at": observed_at,
        "resource_identity": identity,
        "payload": event,
    }


def _cloudwatch(event: dict[str, Any]) -> dict[str, Any]:
    detail = event.get("detail")
    if not isinstance(detail, dict):
        raise InvalidSignal("CloudWatch event detail is required")
    signal_name = _required_text(detail.get("alarmName") or detail.get("alarm_name"), "detail.alarmName")
    state = detail.get("state")
    state_value = state.get("value") if isinstance(state, dict) else state
    dimensions = _dimensions(detail)
    component = _component(
        (detail.get("component"), dimensions.get("Component"), dimensions.get("Service"), dimensions.get("Workload"), dimensions.get("app")),
        signal_name,
    )
    observed_at = _timestamp((state.get("timestamp") if isinstance(state, dict) else None) or event.get("time"), "time")
    return _normalized(
        event=event, source="cloudwatch", signal_name=signal_name, component=component,
        severity=_severity(detail.get("severity") or dimensions.get("Severity")),
        state=_state(state_value), observed_at=observed_at,
        cluster=dimensions.get("ClusterName", "unknown"),
        namespace=dimensions.get("Namespace", "unknown"),
        resource_uid=dimensions.get("ResourceUID") or dimensions.get("PodName") or component,
    )


def _alertmanager(event: dict[str, Any], alert: dict[str, Any], index: int) -> dict[str, Any]:
    labels = alert.get("labels")
    if not isinstance(labels, dict):
        raise InvalidSignal("Alertmanager alert labels are required")
    signal_name = _required_text(labels.get("alertname"), "labels.alertname")
    component = _component((labels.get("component"), labels.get("service"), labels.get("app"), labels.get("deployment"), labels.get("job")), signal_name)
    raw_state = alert.get("status") or event.get("status")
    resolved = str(raw_state).lower() == "resolved"
    timestamp_value = alert.get("endsAt") if resolved else alert.get("startsAt")
    alert_fingerprint = str(alert.get("fingerprint") or "")
    event_id = deterministic_event_id(event)
    if alert_fingerprint:
        event_id = f"{event_id}:{alert_fingerprint}:{str(raw_state).lower()}"
    elif len(event.get("alerts") or []) > 1:
        event_id = f"{event_id}:{index}"
    return _normalized(
        event=event, source="alertmanager", signal_name=signal_name, component=component,
        severity=_severity(labels.get("severity")), state=_state("RESOLVED" if resolved else "FIRING"),
        observed_at=_timestamp(timestamp_value, "startsAt/endsAt"),
        cluster=str(labels.get("cluster") or "unknown"), namespace=str(labels.get("namespace") or "unknown"),
        resource_uid=str(labels.get("pod") or labels.get("deployment") or component), event_id=event_id,
    )


def _kubernetes(event: dict[str, Any]) -> dict[str, Any]:
    metadata = event.get("metadata") or {}
    regarding = event.get("regarding") or event.get("involvedObject") or {}
    if not isinstance(metadata, dict) or not isinstance(regarding, dict):
        raise InvalidSignal("Kubernetes event metadata and regarding object are required")
    reason = _required_text(event.get("reason"), "reason")
    labels = metadata.get("labels") if isinstance(metadata.get("labels"), dict) else {}
    resource_name = _required_text(regarding.get("name"), "regarding.name")
    component = _component((labels.get("app.kubernetes.io/name"), labels.get("app"), regarding.get("name")), reason)
    observed_at = event.get("eventTime") or event.get("lastTimestamp") or metadata.get("creationTimestamp")
    event_type = str(event.get("type") or "Warning")
    return _normalized(
        event=event, source="kubernetes", signal_name=reason, component=component,
        severity=_severity("warning" if event_type.lower() == "warning" else "info"), state=_state("ACTIVE"),
        observed_at=_timestamp(observed_at, "eventTime"), cluster=str(labels.get("cluster") or "unknown"),
        namespace=str(regarding.get("namespace") or metadata.get("namespace") or "unknown"),
        resource_uid=str(regarding.get("uid") or resource_name), event_id=str(metadata.get("uid") or deterministic_event_id(event)),
    )


def normalize_signal_events(event: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(event, dict):
        raise InvalidSignal("signal envelope must be an object")
    if isinstance(event.get("alerts"), list):
        alerts = event["alerts"]
        if not alerts:
            raise InvalidSignal("Alertmanager envelope contains no alerts")
        normalized = [_alertmanager(event, alert, index) for index, alert in enumerate(alerts) if isinstance(alert, dict)]
        if len(normalized) != len(alerts):
            raise InvalidSignal("every Alertmanager alert must be an object")
        return normalized
    if event.get("kind") == "Event" and str(event.get("apiVersion", "")).startswith(("v1", "events.k8s.io/")):
        return [_kubernetes(event)]
    source = str(event.get("source") or "")
    detail_type = str(event.get("detail-type") or "")
    if source == "aws.cloudwatch" or detail_type == "CloudWatch Alarm State Change" or isinstance(event.get("detail"), dict):
        return [_cloudwatch(event)]
    raise InvalidSignal("unsupported signal source")


def normalize_alarm_event(event: dict[str, Any]) -> dict[str, Any]:
    normalized = normalize_signal_events(event)
    if len(normalized) != 1:
        raise InvalidSignal("envelope contains multiple signals; use normalize_signal_events")
    return normalized[0]
