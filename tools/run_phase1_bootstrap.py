"""Run the versioned Phase 1 bootstrap bundle through SSM."""

from __future__ import annotations

import argparse
import boto3
import time
from pathlib import Path

from aws_env import load_aws_env_file


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--volume-id", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--bundle-sha256", required=True)
    parser.add_argument("--incident-queue-url", required=True)
    parser.add_argument("--persistent-monthly-usd", required=True, type=float)
    parser.add_argument("--bounded-session-usd", required=True, type=float)
    parser.add_argument("--planned-maximum-usd", required=True, type=float)
    parser.add_argument("--env-file", default=".env.aws")
    parser.add_argument("--wait", action="store_true")
    args = parser.parse_args()
    load_aws_env_file(Path(args.env_file))
    key = f"deployment/phase1/{args.bundle_sha256}.zip"
    commands = [
        "set -Eeuo pipefail",
        "mkdir -p /opt/agentops-bootstrap",
        f"aws s3 cp s3://{args.bucket}/{key} /opt/agentops-bootstrap/phase1.zip",
        f"echo '{args.bundle_sha256}  /opt/agentops-bootstrap/phase1.zip' | sha256sum --check",
        "unzip -p /opt/agentops-bootstrap/phase1.zip deploy/aws/bootstrap-phase1.sh > /opt/agentops-bootstrap/bootstrap-phase1.sh",
        "chmod 0700 /opt/agentops-bootstrap/bootstrap-phase1.sh",
        "export "
        f"AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1 S3_BUCKET={args.bucket} "
        f"BUNDLE_KEY={key} BUNDLE_SHA256={args.bundle_sha256} "
        f"DATA_VOLUME_ID={args.volume_id} MAX_RUNTIME_HOURS=8 "
        f"INCIDENT_QUEUE_URL={args.incident_queue_url} "
        f"PERSISTENT_MONTHLY_USD={args.persistent_monthly_usd} "
        f"BOUNDED_SESSION_USD={args.bounded_session_usd} "
        f"PLANNED_MAXIMUM_USD={args.planned_maximum_usd}",
        "exec /opt/agentops-bootstrap/bootstrap-phase1.sh",
    ]
    result = boto3.client("ssm").send_command(
        InstanceIds=[args.instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": commands},
        TimeoutSeconds=3600,
    )
    command_id = result["Command"]["CommandId"]
    print(command_id)
    if not args.wait:
        return 0
    deadline = time.monotonic() + 3900
    client = boto3.client("ssm")
    while time.monotonic() < deadline:
        time.sleep(5)
        try:
            invocation = client.get_command_invocation(
                CommandId=command_id, InstanceId=args.instance_id
            )
        except client.exceptions.InvocationDoesNotExist:
            continue
        if invocation["Status"] not in {"Pending", "InProgress", "Delayed"}:
            print(
                invocation["StandardOutputContent"][-12000:]
                .encode("ascii", "backslashreplace")
                .decode("ascii")
            )
            if invocation["StandardErrorContent"]:
                print(
                    invocation["StandardErrorContent"][-12000:]
                    .encode("ascii", "backslashreplace")
                    .decode("ascii")
                )
            return 0 if invocation["Status"] == "Success" else 1
    print("bootstrap command exceeded its local wait deadline")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
