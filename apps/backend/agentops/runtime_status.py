from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote

import httpx

from .config import settings
from .db import connect
from .kube_executor import KubernetesPodRecreator
from .model_gateway import runtime_gateway


def _ready(pod: dict[str, Any]) -> bool:
    return any(
        item.get("type") == "Ready" and item.get("status") == "True"
        for item in pod.get("status", {}).get("conditions", [])
    )


def kubernetes_status() -> dict[str, Any]:
    client_config = KubernetesPodRecreator()
    headers = {"Authorization": f"Bearer {client_config.token}"}
    try:
        with httpx.Client(
            base_url=client_config.base_url,
            headers=headers,
            verify=client_config.verify,
            timeout=5,
        ) as client:
            pods_response = client.get("/api/v1/namespaces/target-app/pods")
            pods_response.raise_for_status()
            deployments_response = client.get("/apis/apps/v1/namespaces/target-app/deployments")
            deployments_response.raise_for_status()
            pods = []
            for pod in pods_response.json().get("items", []):
                phase = pod.get("status", {}).get("phase", "Unknown")
                if phase in {"Succeeded", "Failed"}:
                    continue
                statuses = pod.get("status", {}).get("containerStatuses", [])
                pods.append({
                    "name": pod.get("metadata", {}).get("name"),
                    "component": pod.get("metadata", {}).get("labels", {}).get("app", "unknown"),
                    "phase": phase,
                    "ready": _ready(pod),
                    "restarts": sum(int(item.get("restartCount", 0)) for item in statuses),
                    "created_at": pod.get("metadata", {}).get("creationTimestamp"),
                })
            deployments = []
            for deployment in deployments_response.json().get("items", []):
                spec = deployment.get("spec", {})
                status = deployment.get("status", {})
                deployments.append({
                    "name": deployment.get("metadata", {}).get("name"),
                    "desired": int(spec.get("replicas", 0)),
                    "ready": int(status.get("readyReplicas", 0)),
                    "available": int(status.get("availableReplicas", 0)),
                    "updated": int(status.get("updatedReplicas", 0)),
                })
            metrics: list[dict[str, Any]] = []
            metrics_available = False
            metrics_response = client.get("/apis/metrics.k8s.io/v1beta1/namespaces/target-app/pods")
            if metrics_response.status_code == 200:
                metrics_available = True
                metrics = [
                    {
                        "name": item.get("metadata", {}).get("name"),
                        "containers": item.get("containers", []),
                        "timestamp": item.get("timestamp"),
                    }
                    for item in metrics_response.json().get("items", [])
                ]
        ready_count = sum(item["ready"] for item in pods)
        return {
            "available": True,
            "summary": {"pods": len(pods), "ready": ready_count, "unavailable": len(pods) - ready_count},
            "pods": pods,
            "deployments": deployments,
            "resource_metrics_available": metrics_available,
            "resource_metrics": metrics,
        }
    except Exception as error:
        return {
            "available": False,
            "detail": f"Kubernetes telemetry unavailable ({type(error).__name__})",
            "summary": {"pods": 0, "ready": 0, "unavailable": 0},
            "pods": [],
            "deployments": [],
            "resource_metrics_available": False,
            "resource_metrics": [],
        }


def postgres_status() -> dict[str, Any]:
    try:
        with connect() as connection:
            value = connection.execute(
                "SELECT current_database() AS database, pg_database_size(current_database()) AS size_bytes, "
                "(SELECT max(version) FROM schema_migrations) AS schema_version"
            ).fetchone()
        return {"status": "available", **dict(value or {})}
    except Exception as error:
        return {"status": "unavailable", "detail": type(error).__name__}


def inference_status() -> dict[str, Any]:
    try:
        with connect() as connection:
            value = connection.execute(
                "SELECT count(*) AS recorded_calls, "
                "CASE WHEN count(*) FILTER (WHERE cost_status='unknown') > 0 THEN NULL "
                "ELSE COALESCE(sum(reported_cost_usd), 0) END AS external_cost_usd, "
                "count(*) FILTER (WHERE cost_status='unknown') AS unknown_cost_calls, "
                "max(created_at) AS last_call_at FROM model_calls"
            ).fetchone()
        return {"available": True, **dict(value or {})}
    except Exception as error:
        return {"available": False, "detail": type(error).__name__}


def broker_json(path: str, *, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        response = httpx.request(
            method,
            f"{settings.object_broker_url}{path}",
            json=payload,
            timeout=8,
        )
        response.raise_for_status()
        return response.json()
    except Exception as error:
        return {"available": False, "detail": f"managed telemetry unavailable ({type(error).__name__})"}


def infrastructure_status() -> dict[str, Any]:
    managed = broker_json("/infrastructure/status")
    projected = (
        settings.persistent_monthly_usd,
        settings.bounded_session_usd,
        settings.planned_maximum_usd,
    )
    cost_projection = (
        {
            "available": True,
            "persistent_monthly_usd": projected[0],
            "bounded_session_usd": projected[1],
            "planned_maximum_usd": projected[2],
            "estimate_kind": "terraform-output",
        }
        if all(value is not None for value in projected)
        else {
            "available": False,
            "detail": "Terraform cost outputs were not supplied to this deployment.",
        }
    )
    return {
        "profile": "aws-single-node-k3s",
        "environment": "learner-lab",
        "region": settings.aws_region,
        "external_inference_budget_usd": float(os.getenv("INFERENCE_EXTERNAL_BUDGET_USD", "0")),
        "cost_projection": cost_projection,
        "inference": {
            **inference_status(),
            "providers": runtime_gateway().status(),
        },
        "postgres": postgres_status(),
        "kubernetes": kubernetes_status(),
        "managed_aws": managed,
        "limitations": [
            "Single-node learner-lab profile; not highly available.",
            "Kubernetes resource usage requires metrics-server and is shown as unavailable when absent.",
            "Langfuse export is disabled unless free-tier credentials are configured.",
            "Chaos Mesh infrastructure experiments are not exposed because the extension is not installed.",
        ],
    }
