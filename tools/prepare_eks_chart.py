"""Assemble the primary chart without copying state, secrets or binaries."""
from pathlib import Path
import shutil
import yaml

ROOT = Path(__file__).resolve().parents[1]
target = ROOT / "deploy/helm/agentops/manifests"
target.mkdir(parents=True, exist_ok=True)
for source in [*(ROOT / "deploy/observability").glob("*.yaml"), *(ROOT / "deploy/kubernetes").glob("gate2-*.yaml")]:
    shutil.copyfile(source, target / source.name)

extra = []
for obj in yaml.safe_load_all((ROOT / "deploy/kubernetes/phase1.yaml").read_text()):
    if not obj or obj.get("metadata", {}).get("name") not in {"rag-web", "s3-broker"}:
        continue
    if obj["kind"] not in {"Deployment", "Service"}:
        continue
    if obj["kind"] == "Deployment":
        pod = obj["spec"]["template"]["spec"]
        pod.pop("hostNetwork", None)
        pod.pop("dnsPolicy", None)
        for container in pod["containers"]:
            container["imagePullPolicy"] = "IfNotPresent"
        if obj["metadata"]["name"] == "s3-broker":
            pod["serviceAccountName"] = "agentops-broker"
            pod["automountServiceAccountToken"] = True
            pod["containers"][0]["envFrom"] = [{"configMapRef": {"name": "broker-runtime"}}]
        else:
            pod["containers"][0]["volumeMounts"] = [{"name": "nginx", "mountPath": "/etc/nginx/conf.d/default.conf", "subPath": "default.conf"}]
            pod["volumes"] = [{"name": "nginx", "configMap": {"name": "primary-web-routing"}}]
    extra.append(obj)
(target / "gate2-components.yaml").write_text(yaml.safe_dump_all(extra, sort_keys=False), encoding="utf-8")
print("Primary EKS chart assembled from explicit YAML sources.")
