from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .policy import Action
from .workloads import Workload, workload_registry


class KubernetesPodRecreator:
    """One typed Kubernetes eviction; no arbitrary path, verb, or manifest."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        host = os.getenv("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
        port = os.getenv("KUBERNETES_SERVICE_PORT_HTTPS", "443")
        self.base_url = f"https://{host}:{port}"
        token_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
        ca_path = Path("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt")
        self.transport = transport

        if transport is None:
            if not token_path.is_file() or not ca_path.is_file():
                raise RuntimeError("Kubernetes service-account token and CA are required")
            self.token = token_path.read_text().strip()
            if not self.token:
                raise RuntimeError("Kubernetes service-account token is empty")
            self.verify: bool | str = str(ca_path)
        else:
            # An injected transport is an explicit unit-test boundary; it never
            # opens a network connection or weakens production TLS validation.
            self.token = "mock-transport-token"
            self.verify = True

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self.token}"},
            verify=self.verify,
            transport=self.transport,
            timeout=10,
        )

    @staticmethod
    def _ready(pod: dict[str, Any]) -> bool:
        return any(
            item.get("type") == "Ready" and item.get("status") == "True"
            for item in pod.get("status", {}).get("conditions", [])
        )

    def _validate_action(self, action: Action) -> Workload:
        if action.action_type != "recreate_pod":
            raise PermissionError("executor accepts only pod recreation")
        matches = [
            item for item in workload_registry().remediable()
            if item.namespace == action.namespace and item.name == action.workload
        ]
        if len(matches) != 1:
            raise PermissionError("workload is outside the configured remediation allowlist")
        return matches[0]

    def _inspect(self, client: httpx.Client, action: Action, workload: Workload) -> tuple[dict[str, bool], dict[str, Any] | None]:
        encoded_namespace = quote(action.namespace, safe="")
        namespace = client.get(f"/api/v1/namespaces/{encoded_namespace}")
        namespace.raise_for_status()
        namespace_labels = namespace.json().get("metadata", {}).get("labels", {})

        deployment = client.get(
            f"/apis/apps/v1/namespaces/{encoded_namespace}/deployments/{quote(action.workload, safe='')}"
        )
        deployment.raise_for_status()
        deployment_body = deployment.json()
        deployment_metadata = deployment_body.get("metadata", {})
        deployment_uid = deployment_metadata.get("uid")
        annotations = deployment_metadata.get("annotations", {})

        replicasets = client.get(
            f"/apis/apps/v1/namespaces/{encoded_namespace}/replicasets",
            params={"labelSelector": workload.label_selector},
        )
        replicasets.raise_for_status()
        owned_rs_uids = {
            item.get("metadata", {}).get("uid")
            for item in replicasets.json().get("items", [])
            if any(
                owner.get("kind") == "Deployment" and owner.get("uid") == deployment_uid
                for owner in item.get("metadata", {}).get("ownerReferences", [])
            )
        }

        response = client.get(
            f"/api/v1/namespaces/{encoded_namespace}/pods",
            params={"labelSelector": workload.label_selector},
        )
        response.raise_for_status()
        candidates = []
        for pod in response.json().get("items", []):
            owners = pod.get("metadata", {}).get("ownerReferences", [])
            owned = any(owner.get("kind") == "ReplicaSet" and owner.get("uid") in owned_rs_uids for owner in owners)
            if not self._ready(pod) and owned and not pod.get("metadata", {}).get("deletionTimestamp"):
                candidates.append(pod)
        candidates.sort(key=lambda item: (
            str(item.get("metadata", {}).get("creationTimestamp") or ""),
            str(item.get("metadata", {}).get("name") or ""),
        ))
        requested_uid = action.parameters.get("pod_uid")
        if requested_uid:
            candidates = [item for item in candidates if item.get("metadata", {}).get("uid") == requested_uid]
        candidate = candidates[0] if candidates else None

        pdbs = client.get(f"/apis/policy/v1/namespaces/{encoded_namespace}/poddisruptionbudgets")
        pdbs.raise_for_status()
        matching_pdbs = []
        for pdb in pdbs.json().get("items", []):
            match_labels = pdb.get("spec", {}).get("selector", {}).get("matchLabels", {})
            if match_labels and all(workload.selector.get(key) == value for key, value in match_labels.items()):
                matching_pdbs.append(pdb)
        pdb_satisfied = bool(matching_pdbs) and all(
            int(item.get("status", {}).get("disruptionsAllowed", 0)) > 0 for item in matching_pdbs
        )

        checks = {
            "unhealthy": candidate is not None,
            "stateless": annotations.get("agentops.io/stateless") == "true",
            "pdb_satisfied": pdb_satisfied,
            "namespace_opted_in": namespace_labels.get("agentops.io/remediation") == "enabled",
            "owner_uid_verified": candidate is not None and bool(owned_rs_uids),
        }
        return checks, candidate

    def preflight(self, action: Action) -> dict[str, bool | None]:
        workload = self._validate_action(action)
        with self._client() as client:
            checks, _ = self._inspect(client, action, workload)
        return checks

    def __call__(self, action: Action) -> dict[str, Any]:
        workload = self._validate_action(action)
        with self._client() as client:
            checks, pod = self._inspect(client, action, workload)
            if not all(checks.values()) or pod is None:
                failed = sorted(key for key, value in checks.items() if not value)
                raise PermissionError(f"execution-time safety checks failed: {', '.join(failed)}")
            name = pod["metadata"]["name"]
            uid = pod["metadata"]["uid"]
            evicted = client.post(
                f"/api/v1/namespaces/{quote(action.namespace, safe='')}/pods/{quote(name, safe='')}/eviction",
                json={
                    "kind": "Eviction",
                    "apiVersion": "policy/v1",
                    "metadata": {"name": name, "namespace": action.namespace},
                    "deleteOptions": {"gracePeriodSeconds": 30, "preconditions": {"uid": uid}},
                },
            )
            evicted.raise_for_status()
            return {
                "status": "completed",
                "execution_mode": "kubernetes",
                "executor": "kubernetes-eviction-api",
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
        workload = KubernetesPodRecreator(self.transport)._validate_action(action)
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
                    f"/apis/apps/v1/namespaces/{quote(action.namespace, safe='')}/deployments/{quote(action.workload, safe='')}"
                )
                deployment.raise_for_status()
                body = deployment.json()
                desired = int(body.get("spec", {}).get("replicas", 1))
                available = int(body.get("status", {}).get("availableReplicas", 0))
                observed = int(body.get("status", {}).get("observedGeneration", 0))
                generation = int(body.get("metadata", {}).get("generation", 1))
                pods = client.get(
                    f"/api/v1/namespaces/{quote(action.namespace, safe='')}/pods",
                    params={"labelSelector": workload.label_selector},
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
                    f"/apis/apps/v1/namespaces/{quote(action.namespace, safe='')}/deployments/{quote(action.workload, safe='')}"
                )
                deployment.raise_for_status()
                body = deployment.json()
                desired = int(body.get("spec", {}).get("replicas", 1))
                available = int(body.get("status", {}).get("availableReplicas", 0))
                observed = int(body.get("status", {}).get("observedGeneration", 0))
                generation = int(body.get("metadata", {}).get("generation", 1))
                pods = client.get(
                    f"/api/v1/namespaces/{quote(action.namespace, safe='')}/pods",
                    params={"labelSelector": workload.label_selector},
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
