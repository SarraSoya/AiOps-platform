from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any


DNS_LABEL = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
IDENTIFIER = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$")


class WorkloadConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class Dependency:
    name: str
    kind: str
    target: str
    health_path: str | None = None


@dataclass(frozen=True)
class Workload:
    service_id: str
    namespace: str
    kind: str
    name: str
    selector: dict[str, str]
    monitoring_enabled: bool
    remediation_enabled: bool
    trace_service: str
    sli_queries: dict[str, str]
    dependencies: tuple[Dependency, ...]
    runbooks: tuple[str, ...]

    @property
    def label_selector(self) -> str:
        return ",".join(f"{key}={value}" for key, value in sorted(self.selector.items()))


@dataclass(frozen=True)
class WorkloadRegistry:
    environment: str
    cluster: str
    control_plane_namespace: str
    workloads: tuple[Workload, ...]

    def service(self, service_id: str) -> Workload:
        matches = [item for item in self.workloads if item.service_id == service_id]
        if len(matches) != 1:
            raise KeyError(f"service is not onboarded: {service_id}")
        return matches[0]

    def monitored(self) -> tuple[Workload, ...]:
        return tuple(item for item in self.workloads if item.monitoring_enabled)

    def remediable(self) -> tuple[Workload, ...]:
        return tuple(item for item in self.workloads if item.remediation_enabled)


def _text(value: Any, field: str, *, dns: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkloadConfigurationError(f"{field} is required")
    text = value.strip()
    pattern = DNS_LABEL if dns else IDENTIFIER
    if not pattern.fullmatch(text):
        raise WorkloadConfigurationError(f"{field} has an invalid value")
    return text


def _parse_workload(raw: Any, index: int) -> Workload:
    if not isinstance(raw, dict):
        raise WorkloadConfigurationError(f"workloads[{index}] must be an object")
    allowed = {
        "service_id", "namespace", "kind", "name", "selector", "monitoring_enabled",
        "remediation_enabled", "trace_service", "sli_queries", "dependencies", "runbooks",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise WorkloadConfigurationError(f"workloads[{index}] has unknown fields: {sorted(unknown)}")
    service_id = _text(raw.get("service_id"), f"workloads[{index}].service_id")
    namespace = _text(raw.get("namespace"), f"workloads[{index}].namespace", dns=True)
    name = _text(raw.get("name"), f"workloads[{index}].name", dns=True)
    kind = str(raw.get("kind") or "Deployment")
    if kind not in {"Deployment", "StatefulSet", "DaemonSet"}:
        raise WorkloadConfigurationError(f"workloads[{index}].kind is unsupported")
    selector = raw.get("selector")
    if not isinstance(selector, dict) or not selector or len(selector) > 8:
        raise WorkloadConfigurationError(f"workloads[{index}].selector must be a non-empty object")
    parsed_selector: dict[str, str] = {}
    for key, value in selector.items():
        if not isinstance(key, str) or not isinstance(value, str) or not key.strip() or not value.strip():
            raise WorkloadConfigurationError(f"workloads[{index}].selector entries must be strings")
        parsed_selector[key[:120]] = value[:120]
    monitoring = raw.get("monitoring_enabled")
    remediation = raw.get("remediation_enabled")
    if not isinstance(monitoring, bool) or not isinstance(remediation, bool):
        raise WorkloadConfigurationError(f"workloads[{index}] opt-in flags must be booleans")
    if remediation and not monitoring:
        raise WorkloadConfigurationError("remediation cannot be enabled when monitoring is disabled")
    if remediation and kind != "Deployment":
        raise WorkloadConfigurationError(
            "remediation is currently supported only for Deployment workloads"
        )
    queries = raw.get("sli_queries") or {}
    if not isinstance(queries, dict) or len(queries) > 12:
        raise WorkloadConfigurationError(f"workloads[{index}].sli_queries must be an object")
    parsed_queries: dict[str, str] = {}
    for key, query in queries.items():
        query_name = _text(key, f"workloads[{index}].sli_queries key")
        if not isinstance(query, str) or not query.strip() or len(query) > 1000:
            raise WorkloadConfigurationError(f"workloads[{index}].sli_queries.{query_name} is invalid")
        parsed_queries[query_name] = query.strip()
    dependencies: list[Dependency] = []
    for dep_index, dep in enumerate(raw.get("dependencies") or []):
        if not isinstance(dep, dict) or set(dep) - {"name", "kind", "target", "health_path"}:
            raise WorkloadConfigurationError(f"workloads[{index}].dependencies[{dep_index}] is invalid")
        dep_kind = str(dep.get("kind") or "")
        if dep_kind not in {"kubernetes_service", "http", "postgresql", "model_provider"}:
            raise WorkloadConfigurationError(f"unsupported dependency kind: {dep_kind}")
        health_path = dep.get("health_path")
        if health_path is not None and (not isinstance(health_path, str) or not health_path.startswith("/")):
            raise WorkloadConfigurationError("dependency health_path must be an absolute path")
        dependencies.append(Dependency(
            name=_text(dep.get("name"), "dependency.name"), kind=dep_kind,
            target=str(dep.get("target") or "")[:300], health_path=health_path,
        ))
    runbooks = raw.get("runbooks") or []
    if not isinstance(runbooks, list) or any(not isinstance(item, str) for item in runbooks):
        raise WorkloadConfigurationError(f"workloads[{index}].runbooks must be a string array")
    return Workload(
        service_id=service_id, namespace=namespace, kind=kind, name=name,
        selector=parsed_selector, monitoring_enabled=monitoring,
        remediation_enabled=remediation,
        trace_service=str(raw.get("trace_service") or service_id)[:120],
        sli_queries=parsed_queries, dependencies=tuple(dependencies),
        runbooks=tuple(str(item) for item in runbooks[:10]),
    )


def load_workload_registry(path: str | Path) -> WorkloadRegistry:
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise WorkloadConfigurationError(f"cannot load workload registry {source}: {error}") from error
    if not isinstance(raw, dict):
        raise WorkloadConfigurationError("workload registry must be an object")
    allowed = {"version", "environment", "cluster", "control_plane_namespace", "workloads"}
    unknown = set(raw) - allowed
    if unknown:
        raise WorkloadConfigurationError(f"workload registry has unknown fields: {sorted(unknown)}")
    workloads_raw = raw.get("workloads")
    if not isinstance(workloads_raw, list) or not workloads_raw:
        raise WorkloadConfigurationError("workload registry requires at least one workload")
    workloads = tuple(_parse_workload(item, index) for index, item in enumerate(workloads_raw))
    identifiers = [item.service_id for item in workloads]
    targets = [(item.namespace, item.kind, item.name) for item in workloads]
    if len(set(identifiers)) != len(identifiers) or len(set(targets)) != len(targets):
        raise WorkloadConfigurationError("workload service IDs and targets must be unique")
    return WorkloadRegistry(
        environment=_text(raw.get("environment"), "environment"),
        cluster=_text(raw.get("cluster"), "cluster"),
        control_plane_namespace=_text(raw.get("control_plane_namespace"), "control_plane_namespace", dns=True),
        workloads=workloads,
    )


def _default_path() -> Path:
    configured = os.getenv("AGENTOPS_WORKLOAD_CONFIG")
    if configured:
        return Path(configured)
    container = Path("/app/config/workloads.json")
    if container.is_file():
        return container
    return Path(__file__).resolve().parents[3] / "config" / "workloads.example.json"


@lru_cache(maxsize=1)
def workload_registry() -> WorkloadRegistry:
    return load_workload_registry(_default_path())


def reload_workload_registry() -> WorkloadRegistry:
    workload_registry.cache_clear()
    return workload_registry()
