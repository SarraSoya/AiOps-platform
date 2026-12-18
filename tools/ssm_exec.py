"""Run an explicit shell diagnostic on one project EC2 instance through SSM."""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import boto3

from aws_env import load_aws_env_file


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--env-file", default=".env.aws")
    parser.add_argument("--timeout", type=int, default=120)
    command_group = parser.add_mutually_exclusive_group(required=True)
    command_group.add_argument("--command", action="append")
    command_group.add_argument("--command-file", type=Path)
    args = parser.parse_args()
    load_aws_env_file(Path(args.env_file))
    client = boto3.client("ssm")
    commands = args.command
    if args.command_file is not None:
        commands = [args.command_file.read_text(encoding="utf-8")]
    response = client.send_command(
        InstanceIds=[args.instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": commands},
        TimeoutSeconds=args.timeout,
    )
    command_id = response["Command"]["CommandId"]
    print(f"SSM command: {command_id}", flush=True)
    deadline = time.monotonic() + args.timeout + 30
    while time.monotonic() < deadline:
        time.sleep(2)
        try:
            result = client.get_command_invocation(
                CommandId=command_id, InstanceId=args.instance_id
            )
        except client.exceptions.InvocationDoesNotExist:
            continue
        if result["Status"] not in {"Pending", "InProgress", "Delayed"}:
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
    print(f"SSM command {command_id} did not finish before the local deadline")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
