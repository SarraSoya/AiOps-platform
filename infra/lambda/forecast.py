from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone

import boto3


cloudwatch = boto3.client("cloudwatch")
sqs = boto3.client("sqs")
QUEUE_URL = os.environ["INCIDENT_QUEUE_URL"]
NAMESPACE = "AgentOps/Application"
DIMENSIONS = [
    {"Name": "Environment", "Value": "learner-lab"},
    {"Name": "System", "Value": "agentops"},
]


def handler(event, _context):
    """Bounded five-minute detector; it never changes infrastructure."""
    now = datetime.now(timezone.utc)
    mode = str((event or {}).get("mode", "forecast"))
    if mode == "cost-check":
        return {"status": "recorded", "mode": mode, "at": now.isoformat()}
    response = cloudwatch.get_metric_data(
        MetricDataQueries=[
            {
                "Id": "queueage",
                "MetricStat": {
                    "Metric": {
                        "Namespace": NAMESPACE,
                        "MetricName": "IngestionOldestJobAgeSeconds",
                        "Dimensions": DIMENSIONS + [{"Name": "Component", "Value": "ingestion-worker"}],
                    },
                    "Period": 60,
                    "Stat": "Maximum",
                },
                "ReturnData": True,
            }
        ],
        StartTime=now.timestamp() - 900,
        EndTime=now.timestamp(),
        ScanBy="TimestampDescending",
        MaxDatapoints=15,
    )
    values = (response.get("MetricDataResults") or [{}])[0].get("Values", [])
    if len(values) >= 3 and all(float(value) > 300 for value in values[:3]):
        seed = f"forecast:ingestion-worker:{now.strftime('%Y-%m-%dT%H:%M')}"
        envelope = {
            "id": hashlib.sha256(seed.encode()).hexdigest(),
            "source": "agentops.forecast",
            "time": now.isoformat(),
            "detail": {
                "alarmName": "forecast-ingestion-backlog",
                "component": "ingestion-worker",
                "state": {"value": "ALARM"},
            },
        }
        sqs.send_message(QueueUrl=QUEUE_URL, MessageBody=json.dumps(envelope))
        return {"status": "incident-sent", "samples": len(values)}
    return {"status": "clean-or-insufficient", "samples": len(values)}
