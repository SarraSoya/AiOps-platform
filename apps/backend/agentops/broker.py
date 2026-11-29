from __future__ import annotations

import hashlib
import json
import re
from typing import Any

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

