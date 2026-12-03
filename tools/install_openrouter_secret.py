"""Install an OpenRouter key into the existing k3s cluster without logging it."""

from __future__ import annotations

import argparse
import base64
import getpass
import os
import time
from pathlib import Path

import boto3
import httpx

from aws_env import load_aws_env_file


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--env-file", default=".env.aws")
    parser.add_argument("--key-file", default=".env.openrouter")
    parser.add_argument(
        "--parameter-name", default="/agentops/openrouter/api-key"
    )
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument(
        "--provision-runtime-key",
        action="store_true",
        help="Exchange a management key for a zero-spend runtime key.",
    )
    args = parser.parse_args()
    load_aws_env_file(Path(args.env_file))
    key_path = Path(args.key_file)
    api_key = os.getenv("OPENROUTER_API_KEY", "")
    if not api_key and key_path.is_file():
        lines = [
            line.strip()
            for line in key_path.read_text(encoding="utf-8-sig").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if len(lines) != 1 or not lines[0].startswith("OPENROUTER_API_KEY="):
            raise SystemExit(
                f"{key_path} must contain exactly OPENROUTER_API_KEY=<value>"
            )
        api_key = lines[0].split("=", 1)[1].strip().strip("'\"")
    if not api_key:
        api_key = getpass.getpass("OpenRouter API key (input hidden): ")
    if (
        api_key.startswith("REPLACE_WITH_")
        or not api_key.startswith("sk-or-")
        or len(api_key) < 20
        or any(character.isspace() for character in api_key)
    ):
        raise SystemExit("OpenRouter API key is missing or malformed")

    if args.provision_runtime_key:
        with httpx.Client(base_url="https://openrouter.ai/api/v1", timeout=30) as client:
            response = client.get(
                "/key", headers={"Authorization": f"Bearer {api_key}"}
            )
            response.raise_for_status()
            if response.json().get("data", {}).get("is_management_key"):
                response = client.post(
                    "/keys",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "name": "AgentOps free-only runtime",
                        "limit": 0,
                        "include_byok_in_limit": True,
                    },
                )
                if response.status_code == 403:
                    raise SystemExit(
                        "OpenRouter management key is read-only or cannot create runtime keys; "
                        "supply a runtime API key or a read/write management key"
                    )
                response.raise_for_status()
                runtime_key = response.json().get("key", "")
                if not runtime_key.startswith("sk-or-"):
                    raise SystemExit("OpenRouter did not return a runtime API key")
                api_key = runtime_key

    ssm = boto3.client("ssm")
    ssm.put_parameter(
        Name=args.parameter_name,
        Description="AgentOps zero-cost OpenRouter runtime key",
        Value=api_key,
        Type="SecureString",
        Overwrite=True,
        Tier="Standard",
    )
    del api_key

    parameter = args.parameter_name.replace("'", "'\"'\"'")
    script = f"""#!/usr/bin/env bash
set -Eeuo pipefail
key="$(aws ssm get-parameter --name '{parameter}' --with-decryption --query Parameter.Value --output text)"
test -n "$key"
k3s kubectl create namespace target-app --dry-run=client -o yaml | k3s kubectl apply -f - >/dev/null
if k3s kubectl -n target-app get secret openrouter-inference >/dev/null 2>&1; then
  patch="$(KEY="$key" python3 -c 'import json,os; print(json.dumps({{"stringData":{{"OPENROUTER_API_KEY":os.environ["KEY"]}}}}))')"
  k3s kubectl -n target-app patch secret openrouter-inference --type merge -p "$patch" >/dev/null
else
  k3s kubectl -n target-app create secret generic openrouter-inference --from-literal="OPENROUTER_API_KEY=$key" >/dev/null
fi
unset key patch
test -n "$(k3s kubectl -n target-app get secret openrouter-inference -o jsonpath='{{.data.OPENROUTER_API_KEY}}')"
echo 'OpenRouter Kubernetes Secret key installed'
"""
    encoded = base64.b64encode(script.encode()).decode()
    response = ssm.send_command(
        InstanceIds=[args.instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": [f"echo {encoded} | base64 -d | bash"]},
        TimeoutSeconds=args.timeout,
    )
    command_id = response["Command"]["CommandId"]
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
        if result["Status"] == "Success":
            print("OpenRouter API key is present in target-app/openrouter-inference")
            return 0
        print("Secret installation failed; inspect SSM command", command_id)
        return 1
    print("Secret installation timed out; inspect SSM command", command_id)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
