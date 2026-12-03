from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import boto3
from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .config import settings


app = FastAPI(title="AgentOps bounded S3 broker", docs_url=None, redoc_url=None)
s3 = boto3.client("s3", region_name=settings.aws_region)
sqs = boto3.client("sqs", region_name=settings.aws_region)
cloudwatch = boto3.client("cloudwatch", region_name=settings.aws_region)
ALLOWED_KEY = re.compile(r"^documents/[0-9a-f-]{36}/source$")


def validate_key(key: str) -> None:
    if not ALLOWED_KEY.fullmatch(key):
        raise HTTPException(status_code=403, detail="object key is outside the broker allowlist")
    if not settings.s3_bucket:
        raise HTTPException(status_code=503, detail="S3 bucket is not configured")


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.put("/objects/{key:path}")
async def put_object(
    key: str, request: Request, x_agentops_sha256: str = Header(default="")
) -> dict[str, object]:
    validate_key(key)
    body = await request.body()
    if len(body) > settings.upload_limit_bytes:
        raise HTTPException(status_code=413, detail="object exceeds upload limit")
    actual = hashlib.sha256(body).hexdigest()
    if actual != x_agentops_sha256:
        raise HTTPException(status_code=400, detail="checksum mismatch")
    result = s3.put_object(
        Bucket=settings.s3_bucket,
        Key=key,
        Body=body,
        ServerSideEncryption="AES256",
        Metadata={"sha256": actual},
    )
    return {"key": key, "version_id": result.get("VersionId"), "sha256": actual}


@app.get("/objects/{key:path}")
def get_object(key: str, version_id: str) -> Response:
    validate_key(key)
    result = s3.get_object(Bucket=settings.s3_bucket, Key=key, VersionId=version_id)
    body = result["Body"].read(settings.upload_limit_bytes + 1)
    if len(body) > settings.upload_limit_bytes:
        raise HTTPException(status_code=413, detail="stored object exceeds upload limit")
    return Response(content=body, media_type="application/octet-stream")


class AckRequest(BaseModel):
    receipt_handle: str = Field(min_length=1, max_length=4096)


class MetricRequest(BaseModel):
    name: str
    value: float


class MetricQuery(BaseModel):
    names: list[str] = Field(min_length=1, max_length=10)
    minutes: int = Field(default=60, ge=5, le=1440)
    period_seconds: Literal[60, 300] = 60


@app.post("/incident-queue/receive")
def receive_incident() -> dict[str, Any]:
    if not settings.incident_queue_url:
        raise HTTPException(status_code=503, detail="incident queue is not configured")
    result = sqs.receive_message(
        QueueUrl=settings.incident_queue_url,
        MaxNumberOfMessages=1,
        WaitTimeSeconds=20,
        VisibilityTimeout=60,
    )
    messages = result.get("Messages", [])
    if not messages:
        return {}
    message = messages[0]
    try:
        event = json.loads(message["Body"])
    except json.JSONDecodeError as error:
        raise HTTPException(status_code=422, detail="invalid incident envelope") from error
    return {"event": event, "receipt_handle": message["ReceiptHandle"]}


@app.post("/incident-queue/ack")
def acknowledge_incident(request: AckRequest) -> dict[str, bool]:
    if not settings.incident_queue_url:
        raise HTTPException(status_code=503, detail="incident queue is not configured")
    sqs.delete_message(
        QueueUrl=settings.incident_queue_url,
        ReceiptHandle=request.receipt_handle,
    )
    return {"acknowledged": True}


@app.post("/metrics")
def publish_metric(request: MetricRequest) -> dict[str, bool]:
    from .observability import metric_datum

    datum = metric_datum(request.name, request.value)
    cloudwatch.put_metric_data(
        Namespace=settings.cloudwatch_namespace,
        MetricData=[datum],
    )
    return {"published": True}


@app.post("/metrics/query")
def query_metrics(request: MetricQuery) -> dict[str, Any]:
    """Read only the fixed AgentOps metric contract; dynamic dimensions are forbidden."""
    from .observability import DIMENSION_BASE, METRIC_CONTRACT

    unknown = sorted(set(request.names) - set(METRIC_CONTRACT))
    if unknown:
        raise HTTPException(status_code=403, detail=f"metrics outside fixed contract: {unknown}")
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=request.minutes)
    queries = []
    for index, name in enumerate(request.names):
        component, _ = METRIC_CONTRACT[name]
        queries.append({
            "Id": f"m{index}",
            "Label": name,
            "MetricStat": {
                "Metric": {
                    "Namespace": settings.cloudwatch_namespace,
                    "MetricName": name,
                    "Dimensions": [
                        {"Name": key, "Value": value}
                        for key, value in sorted({**DIMENSION_BASE, "Component": component}.items())
                    ],
                },
                "Period": request.period_seconds,
                "Stat": "Average",
            },
            "ReturnData": True,
        })
    response = cloudwatch.get_metric_data(
        MetricDataQueries=queries,
        StartTime=start,
        EndTime=end,
        ScanBy="TimestampAscending",
    )
    return {
        "source": "cloudwatch",
        "range_minutes": request.minutes,
        "series": [
            {
                "name": item.get("Label"),
                "status": item.get("StatusCode"),
                "points": [
                    {"timestamp": timestamp.isoformat(), "value": value}
                    for timestamp, value in zip(item.get("Timestamps", []), item.get("Values", []))
                ],
            }
            for item in response.get("MetricDataResults", [])
        ],
    }


@app.get("/infrastructure/status")
def infrastructure_status() -> dict[str, Any]:
    """Return a sanitized inventory of the already provisioned managed services."""
    checks: dict[str, Any] = {}
    try:
        s3.head_bucket(Bucket=settings.s3_bucket)
        checks["s3"] = {"status": "available", "bucket_configured": True}
    except Exception as error:  # AWS service errors are data, not API failures.
        checks["s3"] = {"status": "unavailable", "detail": type(error).__name__}
    try:
        attrs = sqs.get_queue_attributes(
            QueueUrl=settings.incident_queue_url,
            AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
        )["Attributes"]
        checks["sqs"] = {
            "status": "available",
            "visible_messages": int(attrs.get("ApproximateNumberOfMessages", 0)),
            "in_flight_messages": int(attrs.get("ApproximateNumberOfMessagesNotVisible", 0)),
        }
    except Exception as error:
        checks["sqs"] = {"status": "unavailable", "detail": type(error).__name__}
    try:
        alarms = cloudwatch.describe_alarms(AlarmNamePrefix="agentops-", MaxRecords=20)
        checks["cloudwatch"] = {
            "status": "available",
            "alarms": [
                {"name": item["AlarmName"], "state": item["StateValue"]}
                for item in alarms.get("MetricAlarms", [])
            ],
        }
    except Exception as error:
        checks["cloudwatch"] = {"status": "unavailable", "detail": type(error).__name__}
    try:
        function = boto3.client("lambda", region_name=settings.aws_region).get_function_configuration(
            FunctionName="agentops-forecast"
        )
        checks["lambda"] = {
            "status": "available",
            "runtime": function.get("Runtime"),
            "state": function.get("State", "Active"),
        }
    except Exception as error:
        checks["lambda"] = {"status": "unavailable", "detail": type(error).__name__}
    return {"region": settings.aws_region, "services": checks}

