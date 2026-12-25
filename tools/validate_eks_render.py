"""Validate primary manifests before sending them to a private Kubernetes API."""
import sys
from pathlib import Path
import yaml

objects = [x for x in yaml.safe_load_all(Path(sys.argv[1]).read_text(encoding="utf-8-sig")) if x]
keys = [(x["kind"], x["metadata"].get("namespace"), x["metadata"]["name"]) for x in objects]
assert len(keys) == len(set(keys)), "duplicate objects"
assert not any(x["kind"] == "Secret" for x in objects), "secrets must be injected separately"
deployments = {x["metadata"]["name"]: x for x in objects if x["kind"] == "Deployment"}
for name in ("prometheus", "alertmanager", "grafana", "loki", "tempo"):
    pod = deployments[name]["spec"]["template"]["spec"]
    volume = next(v for v in pod["volumes"] if v["name"] == "data")
    assert "persistentVolumeClaim" in volume and "emptyDir" not in volume
    assert ("PersistentVolumeClaim", "observability", name + "-data") in keys
for name in ("rag-api", "agentops-api", "rag-web", "s3-broker", "ingestion-worker", "incident-intake", "agentops-orchestrator", "otel-gateway"):
    obj = deployments[name]
    assert obj["spec"]["replicas"] >= 2
    pod = obj["spec"]["template"]["spec"]
    assert len(pod["topologySpreadConstraints"]) == 2
    assert ("PodDisruptionBudget", obj["metadata"]["namespace"], name) in keys
    assert not pod.get("hostNetwork")
    for c in pod["containers"]:
        assert c["resources"]["requests"] and c["resources"]["limits"]
assert deployments["s3-broker"]["spec"]["template"]["spec"]["serviceAccountName"] == "agentops-broker"
print(f"Validated {len(objects)} primary resources; persistent telemetry and replicated application services present.")
