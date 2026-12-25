from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import quote

import httpx

from .db import connect
from .instrumentation import INVESTIGATION_TOOL_DURATION, INVESTIGATION_TOOLS
from .telemetry import sanitize, telemetry
from .workloads import Dependency, Workload, WorkloadRegistry, workload_registry


LOGGER = logging.getLogger(__name__)
POD_NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")


class ToolError(RuntimeError):
    pass


class EvidenceWriter(Protocol):
    def write(self, incident_id: str, tool_name: str, arguments: dict[str, Any], observation: dict[str, Any]) -> str: ...


class PostgresEvidenceWriter:
    def write(self, incident_id: str, tool_name: str, arguments: dict[str, Any], observation: dict[str, Any]) -> str:
        encoded = json.dumps(observation, sort_keys=True, default=str)
        arguments_hash = hashlib.sha256(
            json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str).encode()
        ).hexdigest()
        with connect() as connection:
            row = connection.execute(
                """
                INSERT INTO incident_evidence
                    (incident_id, source, template_version, payload, result_hash,
                     redacted, truncated)
                VALUES (%s, %s, 'investigation-tool-v1', %s::jsonb,
                        encode(digest(convert_to(%s, 'UTF8'), 'sha256'), 'hex'), true, %s)
                RETURNING id
                """,
                (
                    incident_id, f"tool:{tool_name}", encoded, encoded,
                    bool(observation.get("truncated")),
                ),
            ).fetchone()
            assert row is not None
            connection.execute(
                """
                INSERT INTO investigation_tool_invocations
                    (incident_id, tool_name, arguments_hash, status, evidence_id,
                     latency_ms, error, completed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, now())
                """,
                (
                    incident_id, tool_name, arguments_hash,
                    "completed" if observation.get("available") else "unavailable",
                    row["id"], observation.get("latency_ms"), observation.get("error"),
                ),
            )
        return str(row["id"])


class MemoryEvidenceWriter:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def write(self, incident_id: str, tool_name: str, arguments: dict[str, Any], observation: dict[str, Any]) -> str:
        evidence_id = f"tool-{len(self.items) + 1}"
        self.items.append({"id": evidence_id, "incident_id": incident_id, "tool": tool_name, "arguments": arguments, **observation})
        return evidence_id


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class KubernetesReader:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        host = os.getenv("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
        port = os.getenv("KUBERNETES_SERVICE_PORT_HTTPS", "443")
        self.base_url = f"https://{host}:{port}"
        self.transport = transport
        token_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
        ca_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")
        if transport is None:
            if not token_path.is_file() or not ca_path.is_file():
                raise ToolError("Kubernetes read credentials are unavailable")
            self.token = token_path.read_text().strip()
            self.verify: bool | str = str(ca_path)
        else:
            self.token = "mock-transport-token"
            self.verify = True

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self.token}"},
            verify=self.verify,
            transport=self.transport,
            timeout=httpx.Timeout(8, connect=3),
        )

    @staticmethod
    def workload_path(workload: Workload) -> str:
        plural = {"Deployment": "deployments", "StatefulSet": "statefulsets", "DaemonSet": "daemonsets"}[workload.kind]
        return f"/apis/apps/v1/namespaces/{quote(workload.namespace, safe='')}/{plural}/{quote(workload.name, safe='')}"


class InvestigationToolRegistry:
    """Incident-scoped, read-only tool registry with immutable evidence output."""

    def __init__(
        self,
        *,
        incident_id: str,
        service_id: str,
        registry: WorkloadRegistry | None = None,
        evidence_writer: EvidenceWriter | None = None,
        kubernetes_transport: httpx.BaseTransport | None = None,
        prometheus_transport: httpx.BaseTransport | None = None,
        tempo_transport: httpx.BaseTransport | None = None,
        memory_retriever: Callable[[str, str, str, int], list[dict[str, Any]]] | None = None,
    ) -> None:
        self.incident_id = incident_id
        self.registry = registry or workload_registry()
        self.workload = self.registry.service(service_id)
        if not self.workload.monitoring_enabled:
            raise PermissionError("workload has not opted in to monitoring")
        self.evidence_writer = evidence_writer or PostgresEvidenceWriter()
        self.kubernetes_transport = kubernetes_transport
        self.prometheus_transport = prometheus_transport
        self.tempo_transport = tempo_transport
        self.memory_retriever = memory_retriever
        self._definitions = {item.name: item for item in self._build_definitions()}

    def _object_schema(self, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
        return {
            "type": "object", "additionalProperties": False,
            "properties": properties, "required": required or [],
        }

    def _build_definitions(self) -> tuple[ToolDefinition, ...]:
        sli_names = sorted(self.workload.sli_queries)
        dependencies = sorted(item.name for item in self.workload.dependencies)
        return (
            ToolDefinition("discover_resources", "Discover the onboarded workload and its selected pods.", self._object_schema({}), self._discover_resources),
            ToolDefinition("get_kubernetes_status", "Read workload rollout state, pod conditions, container restarts, and images.", self._object_schema({}), self._kubernetes_status),
            ToolDefinition("get_kubernetes_events", "Read recent Kubernetes events for the onboarded workload namespace.", self._object_schema({"limit": {"type": "integer", "minimum": 1, "maximum": 100}}), self._kubernetes_events),
            ToolDefinition("get_pod_logs", "Read bounded recent logs for a pod selected by the onboarded workload.", self._object_schema({"pod": {"type": "string", "minLength": 1, "maxLength": 253}, "container": {"type": "string", "maxLength": 100}, "tail_lines": {"type": "integer", "minimum": 1, "maximum": 500}}, ["pod"]), self._pod_logs),
            ToolDefinition("query_service_sli", "Run one registry-defined Prometheus SLI query; arbitrary PromQL is forbidden.", self._object_schema({"sli": {"type": "string", "enum": sli_names}, "lookback_minutes": {"type": "integer", "minimum": 1, "maximum": 120}}, ["sli"]), self._prometheus_query),
            ToolDefinition("search_traces", "Search Tempo for recent traces scoped to the configured service name.", self._object_schema({"lookback_minutes": {"type": "integer", "minimum": 1, "maximum": 120}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}), self._trace_search),
            ToolDefinition("get_deployment_history", "Read rollout revision, images, ReplicaSets, generations, and change-cause annotations.", self._object_schema({}), self._deployment_history),
            ToolDefinition("check_dependency_health", "Check one configured dependency without accepting arbitrary destinations.", self._object_schema({"dependency": {"type": "string", "enum": dependencies}}, ["dependency"]), self._dependency_health),
            ToolDefinition("lookup_runbook", "Retrieve bounded relevant excerpts from configured runbooks.", self._object_schema({"query": {"type": "string", "minLength": 2, "maxLength": 200}}, ["query"]), self._runbook_lookup),
            ToolDefinition("retrieve_verified_memory", "Retrieve verified prior incident memory scoped to this service.", self._object_schema({"query": {"type": "string", "minLength": 2, "maxLength": 500}}, ["query"]), self._verified_memory),
        )

    def schemas(self) -> list[dict[str, Any]]:
        return [definition.schema() for definition in self._definitions.values()]

    def names(self) -> tuple[str, ...]:
        return tuple(self._definitions)

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        definition = self._definitions.get(name)
        if definition is None:
            raise PermissionError(f"investigation tool is not allowed: {name}")
        if not isinstance(arguments, dict):
            raise ToolError("tool arguments must be an object")
        allowed = set(definition.parameters.get("properties", {}))
        required = set(definition.parameters.get("required", []))
        if set(arguments) - allowed or not required.issubset(arguments):
            raise ToolError("tool arguments do not match the bounded schema")
        started = time.perf_counter()
        outcome = "completed"
        with telemetry.observation(
            f"investigation-tool:{name}", "tool", input=arguments,
            metadata={"incident_id": self.incident_id, "service_id": self.workload.service_id, "tool_name": name},
        ) as observation:
            try:
                data = definition.handler(arguments)
                available = bool(data.pop("available", True))
                error = data.pop("error", None)
                outcome = "completed" if available else "unavailable"
            except Exception as exc:
                available = False
                error = str(exc)[:1000]
                data = {}
                outcome = "failed"
            latency_ms = max(0, round((time.perf_counter() - started) * 1000))
            raw = {
                "tool": name,
                "source": data.pop("source", name),
                "service_id": self.workload.service_id,
                "namespace": self.workload.namespace,
                "collected_at": datetime.now(timezone.utc).isoformat(),
                "available": available,
                "error": error,
                "latency_ms": latency_ms,
                "data": data,
            }
            bounded = sanitize(raw, max_bytes=int(os.getenv("INVESTIGATION_EVIDENCE_MAX_BYTES", "32768")))
            if not isinstance(bounded, dict):
                bounded = {"truncated": True, "available": False, "error": "evidence could not be represented"}
            evidence_id = self.evidence_writer.write(self.incident_id, name, arguments, bounded)
            result = {"evidence_id": evidence_id, **bounded}
            if observation is not None:
                observation.update(output={"evidence_id": evidence_id, "available": available, "latency_ms": latency_ms, "error": error})
        INVESTIGATION_TOOLS.labels(name, outcome).inc()
        INVESTIGATION_TOOL_DURATION.labels(name).observe(latency_ms / 1000)
        LOGGER.info("investigation tool completed", extra={
            "incident_id": self.incident_id, "service_id": self.workload.service_id,
            "tool_name": name, "outcome": outcome,
        })
        return result

    def _kube(self) -> KubernetesReader:
        return KubernetesReader(self.kubernetes_transport)

    def _discover_resources(self, _: dict[str, Any]) -> dict[str, Any]:
        reader = self._kube()
        with reader.client() as client:
            workload = client.get(reader.workload_path(self.workload))
            pods = client.get(
                f"/api/v1/namespaces/{quote(self.workload.namespace, safe='')}/pods",
                params={"labelSelector": self.workload.label_selector},
            )
            workload.raise_for_status()
            pods.raise_for_status()
        body = workload.json()
        return {
            "source": "kubernetes-api",
            "workload": {
                "apiVersion": body.get("apiVersion"), "kind": body.get("kind"),
                "name": body.get("metadata", {}).get("name"), "uid": body.get("metadata", {}).get("uid"),
                "generation": body.get("metadata", {}).get("generation"),
            },
            "pods": [
                {"name": item.get("metadata", {}).get("name"), "uid": item.get("metadata", {}).get("uid"), "node": item.get("spec", {}).get("nodeName")}
                for item in pods.json().get("items", [])[:50]
            ],
        }

    def _kubernetes_status(self, _: dict[str, Any]) -> dict[str, Any]:
        reader = self._kube()
        with reader.client() as client:
            workload_response = client.get(reader.workload_path(self.workload))
            pods_response = client.get(
                f"/api/v1/namespaces/{quote(self.workload.namespace, safe='')}/pods",
                params={"labelSelector": self.workload.label_selector},
            )
            workload_response.raise_for_status()
            pods_response.raise_for_status()
        workload = workload_response.json()
        status = workload.get("status", {})
        return {
            "source": "kubernetes-api",
            "workload_status": {
                key: status.get(key) for key in (
                    "observedGeneration", "replicas", "readyReplicas", "availableReplicas",
                    "updatedReplicas", "unavailableReplicas", "currentNumberScheduled",
                    "numberReady", "numberUnavailable",
                ) if key in status
            },
            "conditions": status.get("conditions", [])[-20:],
            "pods": [self._pod_summary(item) for item in pods_response.json().get("items", [])[:50]],
        }

    @staticmethod
    def _pod_summary(item: dict[str, Any]) -> dict[str, Any]:
        statuses = item.get("status", {}).get("containerStatuses", [])
        return {
            "name": item.get("metadata", {}).get("name"),
            "uid": item.get("metadata", {}).get("uid"),
            "phase": item.get("status", {}).get("phase"),
            "conditions": item.get("status", {}).get("conditions", [])[-10:],
            "containers": [{
                "name": status.get("name"), "ready": status.get("ready"),
                "restartCount": status.get("restartCount"), "state": status.get("state"),
                "lastState": status.get("lastState"), "image": status.get("image"),
            } for status in statuses],
        }

    def _kubernetes_events(self, arguments: dict[str, Any]) -> dict[str, Any]:
        limit = min(max(int(arguments.get("limit", 50)), 1), 100)
        reader = self._kube()
        with reader.client() as client:
            response = client.get(
                f"/api/v1/namespaces/{quote(self.workload.namespace, safe='')}/events",
                params={"limit": limit},
            )
            response.raise_for_status()
        selected = []
        for item in response.json().get("items", []):
            involved = item.get("involvedObject", {})
            if involved.get("name") == self.workload.name or self.workload.name in str(involved.get("name", "")):
                selected.append({
                    "type": item.get("type"), "reason": item.get("reason"), "message": item.get("message"),
                    "count": item.get("count"), "firstTimestamp": item.get("firstTimestamp"),
                    "lastTimestamp": item.get("lastTimestamp"), "involvedObject": involved,
                })
        return {"source": "kubernetes-events", "events": selected[-limit:]}

    def _selected_pods(self, client: httpx.Client) -> set[str]:
        response = client.get(
            f"/api/v1/namespaces/{quote(self.workload.namespace, safe='')}/pods",
            params={"labelSelector": self.workload.label_selector},
        )
        response.raise_for_status()
        return {str(item.get("metadata", {}).get("name")) for item in response.json().get("items", [])}

    def _pod_logs(self, arguments: dict[str, Any]) -> dict[str, Any]:
        pod = str(arguments.get("pod") or "")
        if not POD_NAME.fullmatch(pod):
            raise ToolError("pod name is invalid")
        tail_lines = min(max(int(arguments.get("tail_lines", 200)), 1), 500)
        reader = self._kube()
        with reader.client() as client:
            if pod not in self._selected_pods(client):
                raise PermissionError("pod is not selected by the onboarded workload")
            params: dict[str, Any] = {"tailLines": tail_lines, "timestamps": "true", "sinceSeconds": 3600}
            if arguments.get("container"):
                params["container"] = str(arguments["container"])
            response = client.get(
                f"/api/v1/namespaces/{quote(self.workload.namespace, safe='')}/pods/{quote(pod, safe='')}/log",
                params=params,
            )
            response.raise_for_status()
        return {"source": "kubernetes-pod-log", "pod": pod, "lines": response.text.splitlines()[-tail_lines:]}

    def _prometheus_query(self, arguments: dict[str, Any]) -> dict[str, Any]:
        sli = str(arguments.get("sli") or "")
        query = self.workload.sli_queries.get(sli)
        if query is None:
            raise PermissionError("SLI query is not registered for this workload")
        base_url = os.getenv("PROMETHEUS_URL", "").rstrip("/")
        if not base_url and self.prometheus_transport is None:
            return {"available": False, "error": "Prometheus is not configured", "source": "prometheus"}
        minutes = min(max(int(arguments.get("lookback_minutes", 30)), 1), 120)
        end = datetime.now(timezone.utc)
        start = end - timedelta(minutes=minutes)
        with httpx.Client(base_url=base_url or "http://prometheus.test", transport=self.prometheus_transport, timeout=httpx.Timeout(8, connect=3)) as client:
            response = client.get("/api/v1/query_range", params={
                "query": query, "start": start.timestamp(), "end": end.timestamp(),
                "step": max(15, minutes * 2),
            })
            response.raise_for_status()
        body = response.json()
        if body.get("status") != "success":
            raise ToolError("Prometheus query did not succeed")
        return {
            "source": "prometheus", "query_name": sli, "query_template_sha256": hashlib.sha256(query.encode()).hexdigest(),
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "result_type": body.get("data", {}).get("resultType"), "series": body.get("data", {}).get("result", [])[:50],
        }

    def _trace_search(self, arguments: dict[str, Any]) -> dict[str, Any]:
        base_url = os.getenv("TEMPO_URL", "").rstrip("/")
        if not base_url and self.tempo_transport is None:
            return {"available": False, "error": "Tempo is not configured", "source": "tempo"}
        minutes = min(max(int(arguments.get("lookback_minutes", 30)), 1), 120)
        limit = min(max(int(arguments.get("limit", 10)), 1), 20)
        end = datetime.now(timezone.utc)
        start = end - timedelta(minutes=minutes)
        query = f'{{ resource.service.name = "{self.workload.trace_service}" }}'
        with httpx.Client(base_url=base_url or "http://tempo.test", transport=self.tempo_transport, timeout=httpx.Timeout(8, connect=3)) as client:
            response = client.get("/api/search", params={
                "q": query, "start": int(start.timestamp()), "end": int(end.timestamp()), "limit": limit,
            })
            response.raise_for_status()
        body = response.json()
        return {"source": "tempo", "service_name": self.workload.trace_service, "traces": (body.get("traces") or [])[:limit]}

    def _deployment_history(self, _: dict[str, Any]) -> dict[str, Any]:
        reader = self._kube()
        history_resource = "replicasets" if self.workload.kind == "Deployment" else "controllerrevisions"
        with reader.client() as client:
            workload_response = client.get(reader.workload_path(self.workload))
            history_response = client.get(
                f"/apis/apps/v1/namespaces/{quote(self.workload.namespace, safe='')}/{history_resource}",
                params={"labelSelector": self.workload.label_selector},
            )
            workload_response.raise_for_status()
            history_response.raise_for_status()
        workload = workload_response.json()
        metadata = workload.get("metadata", {})
        return {
            "source": "kubernetes-api",
            "workload": {
                "uid": metadata.get("uid"), "generation": metadata.get("generation"),
                "resourceVersion": metadata.get("resourceVersion"),
                "annotations": {key: value for key, value in metadata.get("annotations", {}).items() if key in {
                    "deployment.kubernetes.io/revision", "kubernetes.io/change-cause", "agentops.io/config-version",
                }},
                "images": [container.get("image") for container in workload.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])],
            },
            "controller_history": [
                {
                    "name": item.get("metadata", {}).get("name"),
                    "uid": item.get("metadata", {}).get("uid"),
                    "created_at": item.get("metadata", {}).get("creationTimestamp"),
                    "revision": (
                        item.get("metadata", {}).get("annotations", {}).get("deployment.kubernetes.io/revision")
                        or item.get("revision")
                    ),
                    "replicas": item.get("status", {}).get("replicas"),
                    "ready_replicas": item.get("status", {}).get("readyReplicas"),
                    "images": [container.get("image") for container in item.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])],
                }
                for item in history_response.json().get("items", [])[:20]
            ],
        }

    def _dependency(self, name: str) -> Dependency:
        matches = [item for item in self.workload.dependencies if item.name == name]
        if len(matches) != 1:
            raise PermissionError("dependency is not registered for this workload")
        return matches[0]

    def _dependency_health(self, arguments: dict[str, Any]) -> dict[str, Any]:
        dependency = self._dependency(str(arguments.get("dependency") or ""))
        if dependency.kind == "http":
            target = dependency.target.rstrip("/") + (dependency.health_path or "/")
            started = time.perf_counter()
            try:
                response = httpx.get(target, timeout=httpx.Timeout(5, connect=2), follow_redirects=False)
                return {
                    "source": "dependency-http", "dependency": dependency.name,
                    "status_code": response.status_code, "latency_ms": round((time.perf_counter() - started) * 1000),
                    "healthy": 200 <= response.status_code < 400,
                }
            except httpx.HTTPError as error:
                return {"source": "dependency-http", "dependency": dependency.name, "healthy": False, "error": str(error)}
        if dependency.kind == "model_provider":
            from .model_gateway import runtime_gateway

            return {"source": "provider-gateway", "dependency": dependency.name, "providers": runtime_gateway().status()}
        if dependency.kind == "postgresql":
            started = time.perf_counter()
            try:
                with connect() as connection:
                    connection.execute("SELECT 1")
                return {"source": "postgresql", "dependency": dependency.name, "healthy": True, "latency_ms": round((time.perf_counter() - started) * 1000)}
            except Exception as error:
                return {"source": "postgresql", "dependency": dependency.name, "healthy": False, "error": str(error)}
        # A Kubernetes service dependency is checked through EndpointSlices, not by opening arbitrary sockets.
        service_name, namespace, *_ = dependency.target.split(".")
        reader = self._kube()
        with reader.client() as client:
            response = client.get(
                f"/apis/discovery.k8s.io/v1/namespaces/{quote(namespace, safe='')}/endpointslices",
                params={"labelSelector": f"kubernetes.io/service-name={service_name}"},
            )
            response.raise_for_status()
        endpoints = [endpoint for item in response.json().get("items", []) for endpoint in item.get("endpoints", [])]
        ready = sum(1 for endpoint in endpoints if endpoint.get("conditions", {}).get("ready") is True)
        return {"source": "kubernetes-endpoints", "dependency": dependency.name, "ready_endpoints": ready, "total_endpoints": len(endpoints), "healthy": ready > 0}

    def _runbook_lookup(self, arguments: dict[str, Any]) -> dict[str, Any]:
        query = str(arguments.get("query") or "").lower()
        tokens = {item for item in re.findall(r"[a-z0-9_-]+", query) if len(item) > 2}
        root = Path(__file__).resolve().parents[3]
        matches: list[dict[str, Any]] = []
        unavailable: list[str] = []
        for configured in self.workload.runbooks:
            candidate = (root / configured).resolve()
            if root not in candidate.parents or not candidate.is_file():
                unavailable.append(configured)
                continue
            lines = candidate.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                score = sum(token in line.lower() for token in tokens)
                if score:
                    start = max(0, index - 2)
                    end = min(len(lines), index + 4)
                    matches.append({"runbook": configured, "line": index + 1, "score": score, "excerpt": "\n".join(lines[start:end])[:2000]})
        matches.sort(key=lambda item: (-item["score"], item["runbook"], item["line"]))
        return {"source": "versioned-runbook", "matches": matches[:8], "unavailable": unavailable}

    def _verified_memory(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if self.memory_retriever is None:
            return {"available": False, "error": "verified memory repository is not configured", "source": "verified-memory"}
        query = str(arguments.get("query") or "")
        rows = self.memory_retriever(self.incident_id, self.workload.service_id, query, 3)
        return {"source": "verified-memory", "memories": rows}
