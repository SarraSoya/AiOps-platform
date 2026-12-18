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
    parser.add_argument(
        "--no-cache-build",
        action="store_true",
        help="Disable Docker's content-addressed layer cache for a clean rebuild.",
    )
    args = parser.parse_args()
    if len(args.bundle_sha256) != 64:
        raise SystemExit("bundle SHA-256 must contain 64 characters")
    load_aws_env_file(Path(args.env_file))
    release = f"/opt/agentops/releases/{args.bundle_sha256}"
    bundle_key = f"deployment/phase1/{args.bundle_sha256}.zip"
    cache_flag = "--no-cache " if args.no_cache_build else ""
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
find "$RELEASE_DIR" -type f -exec touch {{}} +
cd "$RELEASE_DIR"
test -n "$(k3s kubectl -n target-app get secret openrouter-inference -o jsonpath='{{.data.OPENROUTER_API_KEY}}')" || {{ echo 'OPENROUTER_API_KEY is missing from target-app/openrouter-inference' >&2; exit 1; }}
IMAGE_TAG="cmd-${{BUNDLE_SHA:0:12}}"
BACKEND_IMAGE="agentops-backend:$IMAGE_TAG"
WEB_IMAGE="agentops-web:$IMAGE_TAG"
docker build --quiet {cache_flag}--file apps/backend/Dockerfile --tag "$BACKEND_IMAGE" .
docker build --quiet {cache_flag}--tag "$WEB_IMAGE" apps/web

# Run database integration tests against an isolated, disposable PostgreSQL
# instance. The deployment database is deliberately never supplied to tests.
TEST_SUFFIX="${{BUNDLE_SHA:0:12}}"
TEST_NETWORK="agentops-test-$TEST_SUFFIX"
TEST_DB="agentops-test-db-$TEST_SUFFIX"
TEST_PASSWORD="$(openssl rand -hex 24)"
cleanup_test_database() {{
  docker rm -f "$TEST_DB" >/dev/null 2>&1 || true
  docker network rm "$TEST_NETWORK" >/dev/null 2>&1 || true
}}
trap cleanup_test_database EXIT
cleanup_test_database
docker network create "$TEST_NETWORK" >/dev/null
docker run -d --rm \
  --name "$TEST_DB" \
  --network "$TEST_NETWORK" \
  --memory=1g \
  -e POSTGRES_DB=agentops_test \
  -e POSTGRES_USER=agentops_test \
  -e POSTGRES_PASSWORD="$TEST_PASSWORD" \
  pgvector/pgvector:pg16 >/dev/null
for attempt in $(seq 1 60); do
  if docker exec "$TEST_DB" pg_isready -U agentops_test -d agentops_test >/dev/null 2>&1; then
    break
  fi
  if [ "$attempt" -eq 60 ]; then
    echo 'isolated PostgreSQL did not become ready' >&2
    exit 1
  fi
  sleep 1
done
docker run --rm \
  --network "$TEST_NETWORK" \
  --memory=3g \
  --cpus=2 \
  -e AGENTOPS_AUTOMATED_TEST=true \
  -e INFERENCE_MODE=mock \
  -e EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 \
  -e "DATABASE_URL=postgresql://agentops_test:$TEST_PASSWORD@$TEST_DB:5432/agentops_test" \
  "$BACKEND_IMAGE" \
  python -m unittest discover -s tests -p 'test_*.py' -v
cleanup_test_database
trap - EXIT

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
# Remove legacy verification jobs. They used the production database and the
# live inference job created acceptance incidents, so neither is a valid
# post-reset deployment check.
k3s kubectl -n target-app delete job \
  automated-integration live-agent-inference command-center-integration phase1-integration \
  --ignore-not-found
k3s kubectl -n target-app get --raw /api/v1/namespaces/target-app/services/http:rag-api:8080/proxy/health/ready
echo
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
