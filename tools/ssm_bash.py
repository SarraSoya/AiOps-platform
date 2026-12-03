"""Run an explicit base64-encoded Bash script on one managed EC2 node."""

from __future__ import annotations

import argparse
import base64
import time
from pathlib import Path

import boto3

from aws_env import load_aws_env_file


def printable(value: str) -> str:
    return value.encode("ascii", "backslashreplace").decode("ascii")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--script-b64", required=True)
    parser.add_argument("--env-file", default=".env.aws")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    base64.b64decode(args.script_b64, validate=True)
    load_aws_env_file(Path(args.env_file))
    command = f"echo {args.script_b64} | base64 -d | bash"
    ssm = boto3.client("ssm")
    response = ssm.send_command(
        InstanceIds=[args.instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": [command]},
        TimeoutSeconds=args.timeout,
    )
    command_id = response["Command"]["CommandId"]
    print(f"SSM command: {command_id}")
    deadline = time.monotonic() + args.timeout + 30
    while time.monotonic() < deadline:
        time.sleep(2)
        try:
            result = ssm.get_command_invocation(
                CommandId=command_id, InstanceId=args.instance_id
            )
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if result["Status"] in {"Pending", "InProgress", "Delayed"}:
            continue
        print(printable(result["StandardOutputContent"]))
        if result["StandardErrorContent"]:
            print(printable(result["StandardErrorContent"]))
        return 0 if result["Status"] == "Success" else 1
    print("SSM command did not finish before the deadline")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
