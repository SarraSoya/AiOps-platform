"""Account for replicas and node-local collectors in a rendered staging chart."""
import sys
from pathlib import Path

import yaml


def quantity(value, suffixes):
    for suffix, factor in suffixes.items():
        if str(value).endswith(suffix):
            return float(str(value)[:-len(suffix)]) * factor
    return float(value)


resources = []
for obj in yaml.safe_load_all(Path(sys.argv[1]).read_text(encoding="utf-8-sig")):
    if not obj or obj["kind"] not in ("Deployment", "DaemonSet", "StatefulSet"):
        continue
    spec = obj["spec"]
    pod = spec["template"]["spec"]
    if pod.get("initContainers"):
        raise ValueError("Account for init container peaks before accepting this chart")
    for container in pod["containers"]:
        requests = container["resources"]["requests"]
        cpu = quantity(requests["cpu"], {"m": 0.001}) * 1000
        memory = quantity(requests["memory"], {"Mi": 1, "Gi": 1024})
        resources.append((cpu, memory, spec.get("replicas", 1), obj["kind"] == "DaemonSet"))

for nodes in (2, 1):
    totals = [sum(row[i] * (nodes if row[3] else row[2]) for row in resources) for i in (0, 1)]
    print(f"{nodes} nodes: requests {totals[0]}m {totals[1]}Mi excluding kube-system")
    for size, ram in (("medium", 4096), ("large", 8192)):
        # Planning reserve per node for kubelet, eviction, CNI, proxy, DNS and CSI.
        print(size, "remaining mCPU, Mi after reserve", nodes * 1500 - totals[0],
              nodes * (ram - 1536) - totals[1])
