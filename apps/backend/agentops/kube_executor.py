from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .policy import Action


class KubernetesPodRecreator:
    """One typed Kubernetes mutation; no arbitrary path, verb, or manifest."""

    ALLOWED_WORKLOADS = {"rag-api", "rag-web", "ingestion-worker"}

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        host = os.getenv("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
        port = os.getenv("KUBERNETES_SERVICE_PORT_HTTPS", "443")
        self.base_url = f"https://{host}:{port}"
        token_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
        self.token = token_path.read_text().strip() if token_path.exists() else "test-token"
        ca_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")
        self.verify: bool | str = str(ca_path) if ca_path.exists() else False
        self.transport = transport

    def __call__(self, action: Action) -> dict[str, Any]:
        if action.action_type != "recreate_pod" or action.namespace != "target-app":
            raise PermissionError("executor accepts only target-app pod recreation")
        if action.workload not in self.ALLOWED_WORKLOADS:
            raise PermissionError("workload is outside the executor allowlist")
        headers = {"Authorization": f"Bearer {self.token}"}
        with httpx.Client(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify,
            transport=self.transport,
            timeout=10,
        ) as client:
            response = client.get(
                "/api/v1/namespaces/target-app/pods",
                params={"labelSelector": f"app={action.workload}"},
            )
            response.raise_for_status()
            candidates = []
            for pod in response.json().get("items", []):
                conditions = pod.get("status", {}).get("conditions", [])
                ready = any(item.get("type") == "Ready" and item.get("status") == "True" for item in conditions)
                owners = pod.get("metadata", {}).get("ownerReferences", [])
                if not ready and any(owner.get("kind") == "ReplicaSet" for owner in owners) and not pod.get("metadata", {}).get("deletionTimestamp"):
                    candidates.append(pod)
            if len(candidates) != 1:
                raise RuntimeError("executor requires exactly one unhealthy controller-owned pod")
            pod = candidates[0]
            name = pod["metadata"]["name"]
            uid = pod["metadata"]["uid"]
            deleted = client.request(
                "DELETE",
                f"/api/v1/namespaces/target-app/pods/{quote(name, safe='')}",
                json={"kind": "DeleteOptions", "apiVersion": "v1", "gracePeriodSeconds": 0, "preconditions": {"uid": uid}},
            )
            deleted.raise_for_status()
            return {
                "status": "completed",
                "execution_mode": "kubernetes",
                "executor": "kubernetes-api",
                "pod": name,
                "uid": uid,
                "action_hash": action.action_hash,
            }


class KubernetesHealthVerifier:
    """Require three consecutive healthy windows after an R1 action."""

    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        *,
        interval_seconds: int | None = None,
        recovery_grace_seconds: int | None = None,
    ) -> None:
        executor = KubernetesPodRecreator(transport)
        self.base_url = executor.base_url
        self.token = executor.token
        self.verify = executor.verify
        self.transport = transport
        self.interval_seconds = (
            int(os.getenv("VERIFICATION_WINDOW_SECONDS", "60"))
            if interval_seconds is None else interval_seconds
        )
        self.recovery_grace_seconds = (
            int(os.getenv("VERIFICATION_RECOVERY_GRACE_SECONDS", "90"))
            if recovery_grace_seconds is None else recovery_grace_seconds
        )

    def __call__(self, action: Action) -> dict[str, Any]:
        if action.workload not in KubernetesPodRecreator.ALLOWED_WORKLOADS:
            raise PermissionError("verification target is outside the allowlist")
        healthy_windows = 0
        observations: list[dict[str, Any]] = []
        headers = {"Authorization": f"Bearer {self.token}"}
        with httpx.Client(
            base_url=self.base_url,
            headers=headers,
            verify=self.verify,
            transport=self.transport,
            timeout=10,
        ) as client:
            recovery_deadline = time.monotonic() + self.recovery_grace_seconds
            while True:
                deployment = client.get(
                    f"/apis/apps/v1/namespaces/target-app/deployments/{quote(action.workload, safe='')}"
                )
                deployment.raise_for_status()
                body = deployment.json()
                desired = int(body.get("spec", {}).get("replicas", 1))
                available = int(body.get("status", {}).get("availableReplicas", 0))
                observed = int(body.get("status", {}).get("observedGeneration", 0))
                generation = int(body.get("metadata", {}).get("generation", 1))
                pods = client.get(
                    "/api/v1/namespaces/target-app/pods",
                    params={"labelSelector": f"app={action.workload}"},
                )
                pods.raise_for_status()
                items = pods.json().get("items", [])
                pods_ready = len(items) >= desired and all(
                    any(
                        condition.get("type") == "Ready" and condition.get("status") == "True"
                        for condition in item.get("status", {}).get("conditions", [])
                    )
                    and not item.get("metadata", {}).get("deletionTimestamp")
                    for item in items
                )
                observation = {
                    "desired_replicas": desired,
                    "available_replicas": available,
                    "observed_generation": observed,
                    "deployment_generation": generation,
                    "ready_pods": sum(
                        1 for item in items
                        if any(
                            condition.get("type") == "Ready" and condition.get("status") == "True"
                            for condition in item.get("status", {}).get("conditions", [])
                        ) and not item.get("metadata", {}).get("deletionTimestamp")
                    ),
                    "sampled_at": datetime.now(timezone.utc).isoformat(),
                }
                observations.append(observation)
                if available < desired or observed < generation or not pods_ready:
                    if time.monotonic() >= recovery_deadline:
                        return {
                            "healthy_windows": 0,
                            "resolved": False,
                            "verification_mode": "kubernetes",
                            "target": f"{action.namespace}/{action.workload}",
                            "observations": observations[-10:],
                        }
                    time.sleep(min(5, max(self.recovery_grace_seconds, 0)))
                    continue
                healthy_windows += 1
                break
            for _ in range(2):
                if self.interval_seconds:
                    time.sleep(self.interval_seconds)
                deployment = client.get(
                    f"/apis/apps/v1/namespaces/target-app/deployments/{quote(action.workload, safe='')}"
                )
                deployment.raise_for_status()
                body = deployment.json()
                desired = int(body.get("spec", {}).get("replicas", 1))
                available = int(body.get("status", {}).get("availableReplicas", 0))
                observed = int(body.get("status", {}).get("observedGeneration", 0))
                generation = int(body.get("metadata", {}).get("generation", 1))
                pods = client.get(
                    "/api/v1/namespaces/target-app/pods",
                    params={"labelSelector": f"app={action.workload}"},
                )
                pods.raise_for_status()
                items = pods.json().get("items", [])
                pods_ready = len(items) >= desired and all(
                    any(
                        condition.get("type") == "Ready" and condition.get("status") == "True"
                        for condition in item.get("status", {}).get("conditions", [])
                    )
                    and not item.get("metadata", {}).get("deletionTimestamp")
                    for item in items
                )
                observations.append({
                    "desired_replicas": desired,
                    "available_replicas": available,
                    "observed_generation": observed,
                    "deployment_generation": generation,
                    "ready_pods": sum(
                        1 for item in items
                        if any(
                            condition.get("type") == "Ready" and condition.get("status") == "True"
                            for condition in item.get("status", {}).get("conditions", [])
                        ) and not item.get("metadata", {}).get("deletionTimestamp")
                    ),
                    "sampled_at": datetime.now(timezone.utc).isoformat(),
                })
                if available < desired or observed < generation or not pods_ready:
                    break
                healthy_windows += 1
        return {
            "healthy_windows": healthy_windows,
            "resolved": healthy_windows == 3,
            "verification_mode": "kubernetes",
            "target": f"{action.namespace}/{action.workload}",
            "observations": observations[-10:],
        }
