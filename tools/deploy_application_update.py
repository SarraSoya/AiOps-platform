"""Deploy one reviewed AgentOps bundle to the existing managed k3s node."""

from __future__ import annotations

import argparse
import base64
import time
from pathlib import Path

import boto3

from aws_env import load_aws_env_file


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--bundle-sha256", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--incident-queue-url", required=True)
    parser.add_argument("--persistent-monthly-usd", required=True, type=float)
    parser.add_argument("--bounded-session-usd", required=True, type=float)
    parser.add_argument("--planned-maximum-usd", required=True, type=float)
    parser.add_argument("--env-file", default=".env.aws")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    if len(args.bundle_sha256) != 64:
        raise SystemExit("bundle SHA-256 must contain 64 characters")
    load_aws_env_file(Path(args.env_file))
    release = f"/opt/agentops/releases/{args.bundle_sha256}"
    bundle_key = f"deployment/phase1/{args.bundle_sha256}.zip"
    script = f"""#!/usr/bin/env bash
set -Eeuo pipefail
BUNDLE_SHA='{args.bundle_sha256}'
BUCKET='{args.bucket}'
BUNDLE_KEY='{bundle_key}'
RELEASE_DIR='{release}'
mkdir -p "$RELEASE_DIR"
aws s3 cp "s3://$BUCKET/$BUNDLE_KEY" /opt/agentops/command-center.zip
echo "$BUNDLE_SHA  /opt/agentops/command-center.zip" | sha256sum --check
unzip -o /opt/agentops/command-center.zip -d "$RELEASE_DIR" >/dev/null
cd "$RELEASE_DIR"
test -n "$(k3s kubectl -n target-app get secret openrouter-inference -o jsonpath='{{.data.OPENROUTER_API_KEY}}')" || {{ echo 'OPENROUTER_API_KEY is missing from target-app/openrouter-inference' >&2; exit 1; }}
IMAGE_TAG="cmd-${{BUNDLE_SHA:0:12}}"
BACKEND_IMAGE="agentops-backend:$IMAGE_TAG"
WEB_IMAGE="agentops-web:$IMAGE_TAG"
DOCKER_BUILDKIT=0 docker build --no-cache --file apps/backend/Dockerfile --tag "$BACKEND_IMAGE" .
DOCKER_BUILDKIT=0 docker build --no-cache --tag "$WEB_IMAGE" apps/web
docker save "$BACKEND_IMAGE" "$WEB_IMAGE" | k3s ctr images import -
sed -e "s|__AWS_REGION__|us-east-1|g" \\
  -e "s|__S3_BUCKET__|$BUCKET|g" \\
  -e "s|__INCIDENT_QUEUE_URL__|{args.incident_queue_url}|g" \\
  -e "s|__PERSISTENT_MONTHLY_USD__|{args.persistent_monthly_usd}|g" \\
  -e "s|__BOUNDED_SESSION_USD__|{args.bounded_session_usd}|g" \\
  -e "s|__PLANNED_MAXIMUM_USD__|{args.planned_maximum_usd}|g" \\
  -e "s|__BACKEND_IMAGE__|$BACKEND_IMAGE|g" \\
  -e "s|__WEB_IMAGE__|$WEB_IMAGE|g" \\
  deploy/kubernetes/phase1.yaml > /opt/agentops/command-center.yaml
k3s kubectl apply -f /opt/agentops/command-center.yaml
for deployment in postgres s3-broker rag-api rag-web ingestion-worker incident-intake agentops-orchestrator chaos-controller; do
  k3s kubectl -n target-app rollout status "deployment/$deployment" --timeout=300s
done
k3s kubectl -n target-app delete job automated-integration live-agent-inference --ignore-not-found
sed -e "s|__BACKEND_IMAGE__|$BACKEND_IMAGE|g" \
  deploy/kubernetes/inference-verification.yaml > /opt/agentops/inference-verification.yaml
k3s kubectl apply -f /opt/agentops/inference-verification.yaml
k3s kubectl -n target-app wait --for=condition=complete job/automated-integration --timeout=300s
k3s kubectl -n target-app logs job/automated-integration
k3s kubectl -n target-app wait --for=condition=complete job/live-agent-inference --timeout=300s
k3s kubectl -n target-app logs job/live-agent-inference
k3s kubectl -n target-app get deployments,pods -o wide
"""
    encoded = base64.b64encode(script.encode()).decode()
    command = f"echo {encoded} | base64 -d | bash"
    ssm = boto3.client("ssm")
    response = ssm.send_command(
        InstanceIds=[args.instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": [command]},
        TimeoutSeconds=args.timeout,
    )
    command_id = response["Command"]["CommandId"]
    print(f"SSM command: {command_id}")
    deadline = time.monotonic() + args.timeout + 60
    while time.monotonic() < deadline:
        time.sleep(3)
        try:
            result = ssm.get_command_invocation(
                CommandId=command_id, InstanceId=args.instance_id
            )
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if result["Status"] in {"Pending", "InProgress", "Delayed"}:
            continue
        print(
            result["StandardOutputContent"]
            .encode("ascii", "backslashreplace")
            .decode("ascii")
        )
        if result["StandardErrorContent"]:
            print(
                result["StandardErrorContent"]
                .encode("ascii", "backslashreplace")
                .decode("ascii")
            )
        return 0 if result["Status"] == "Success" else 1
    print(f"SSM command {command_id} did not finish before the deadline")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
