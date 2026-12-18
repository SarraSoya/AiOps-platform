"""Read-only provider, queue, alarm, and Bedrock capability probe.

Credentials are loaded from ignored env files and are never written to output.
No inference request is made, so this probe cannot incur model-token charges.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import boto3
import httpx
from botocore.exceptions import BotoCoreError, ClientError

from aws_env import load_aws_env_file


def capture(call: Callable[[], Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "value": call()}
    except (BotoCoreError, ClientError, httpx.HTTPError, ValueError) as error:
        code = type(error).__name__
        message = str(error)
        if isinstance(error, ClientError):
            code = error.response.get("Error", {}).get("Code", code)
            message = error.response.get("Error", {}).get("Message", message)
        return {"ok": False, "code": code, "message": message[:500]}


def load_simple_env(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def openrouter_probe() -> dict[str, Any]:
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        return {"configured": False}
    headers = {"Authorization": f"Bearer {key}"}
    with httpx.Client(timeout=15) as client:
        models = client.get("https://openrouter.ai/api/v1/models", headers=headers)
        models.raise_for_status()
        key_state = client.get("https://openrouter.ai/api/v1/key", headers=headers)
        key_state.raise_for_status()
    capable = []
    for model in models.json().get("data", []):
        pricing = model.get("pricing") or {}
        parameters = set(model.get("supported_parameters") or [])
        if (
            str(model.get("id", "")).endswith(":free")
            and "tools" in parameters
            and all(str(pricing.get(name, "unknown")) in {"0", "0.0"} for name in ("prompt", "completion", "request"))
        ):
            capable.append({
                "id": model["id"],
                "context_length": model.get("context_length"),
                "supported_parameters": sorted(parameters),
            })
    data = key_state.json().get("data") or {}
    return {
        "configured": True,
        "key_valid": True,
        "capable_exact_zero_models": capable,
        "quota": {
            "limit": data.get("limit"),
            "limit_remaining": data.get("limit_remaining"),
            "usage": data.get("usage"),
            "usage_daily": data.get("usage_daily"),
            "is_free_tier": data.get("is_free_tier"),
        },
    }


def groq_probe() -> dict[str, Any]:
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return {"configured": False, "reason": "GROQ_API_KEY is not present"}
    with httpx.Client(timeout=15) as client:
        response = client.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {key}"},
        )
        response.raise_for_status()
    model_ids = sorted(str(item["id"]) for item in response.json().get("data", []) if item.get("id"))
    preferred = [
        model for model in (
            "openai/gpt-oss-20b",
            "openai/gpt-oss-120b",
            "llama-3.1-8b-instant",
            "llama-3.3-70b-versatile",
        ) if model in model_ids
    ]
    return {"configured": True, "key_valid": True, "available_models": model_ids, "preferred_available": preferred}


def bedrock_probe() -> dict[str, Any]:
    bedrock = boto3.client("bedrock", region_name="us-east-1")
    models = bedrock.list_foundation_models(byOutputModality="TEXT").get("modelSummaries", [])
    selected = [
        {
            "model_id": item.get("modelId"),
            "name": item.get("modelName"),
            "provider": item.get("providerName"),
            "input_modalities": item.get("inputModalities"),
            "output_modalities": item.get("outputModalities"),
            "response_streaming": item.get("responseStreamingSupported"),
            "inference_types": item.get("inferenceTypesSupported"),
        }
        for item in models
        if any(name in str(item.get("modelId", "")) for name in ("nova-micro", "nova-lite", "nova-2-lite"))
    ]
    return {"region": "us-east-1", "models": selected, "note": "Catalog visibility does not authorize paid invocation."}


def aws_runtime_probe(queue_urls: list[str]) -> dict[str, Any]:
    sqs = boto3.client("sqs")
    cloudwatch = boto3.client("cloudwatch")
    queues = {}
    for url in queue_urls:
        name = url.rsplit("/", 1)[-1]
        queues[name] = capture(lambda selected=url: sqs.get_queue_attributes(
            QueueUrl=selected,
            AttributeNames=[
                "ApproximateNumberOfMessages",
                "ApproximateNumberOfMessagesNotVisible",
                "ApproximateNumberOfMessagesDelayed",
            ],
        ).get("Attributes", {}))
    alarms = capture(lambda: [
        {
            "name": item["AlarmName"],
            "state": item["StateValue"],
            "reason": item.get("StateReason", "")[:300],
            "updated_at": item["StateUpdatedTimestamp"].isoformat(),
        }
        for item in cloudwatch.describe_alarms(AlarmNamePrefix="agentops-").get("MetricAlarms", [])
    ])
    return {"queues": queues, "alarms": alarms}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--aws-env", default=".env.aws")
    parser.add_argument("--openrouter-env", default=".env.openrouter")
    parser.add_argument("--groq-env", default=".env.groq")
    parser.add_argument("--output", default="artifacts/inference-provider-probe.json")
    parser.add_argument("--queue-url", action="append", default=[])
    args = parser.parse_args()
    load_aws_env_file(Path(args.aws_env))
    load_simple_env(Path(args.openrouter_env))
    load_simple_env(Path(args.groq_env))
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "read-only-no-inference",
        "groq": capture(groq_probe),
        "openrouter": capture(openrouter_probe),
        "bedrock": capture(bedrock_probe),
        "aws_runtime": aws_runtime_probe(args.queue_url),
        "local": {"configured": False, "reason": "No local inference endpoint was enabled during the probe."},
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"Read-only provider probe written to {output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
