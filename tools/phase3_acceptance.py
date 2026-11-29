"""Validate the deployed SQS-to-PostgreSQL incident path within two minutes."""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
import uuid

import boto3


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("base_url")
    parser.add_argument("queue_url")
    args = parser.parse_args()
    event_id = f"phase3-{uuid.uuid4()}"
    event = {
        "id": event_id,
        "source": "aws.cloudwatch",
        "detail-type": "CloudWatch Alarm State Change",
        "time": "2026-11-29T19:00:00+00:00",
        "detail": {
            "alarmName": "agentops-phase3-acceptance",
            "component": "rag-api",
            "state": {"value": "ALARM"},
        },
    }
    sqs = boto3.client("sqs")
    started = time.monotonic()
    for _ in range(2):
        sqs.send_message(QueueUrl=args.queue_url, MessageBody=json.dumps(event))
    url = f"{args.base_url.rstrip('/')}/api/v1/incidents/by-event/{event_id}"
    deadline = started + 120
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=10) as response:
                incident = json.loads(response.read())
            if incident["state"] == "DETECTED":
                elapsed = time.monotonic() - started
                assert incident["occurrence_count"] == 1
                print(json.dumps({
                    "status": "passed",
                    "event_id": event_id,
                    "incident_id": incident["id"],
                    "delivery_seconds": round(elapsed, 3),
                    "duplicate_idempotent": True,
                }, indent=2))
                return 0
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
        time.sleep(2)
    raise AssertionError("incident was not durable within the two-minute gate")


if __name__ == "__main__":
    raise SystemExit(main())
