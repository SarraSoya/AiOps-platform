from __future__ import annotations

import hashlib
import re

import boto3
from fastapi import FastAPI, Header, HTTPException, Request, Response

from .config import settings


app = FastAPI(title="AgentOps bounded S3 broker", docs_url=None, redoc_url=None)
s3 = boto3.client("s3", region_name=settings.aws_region)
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

