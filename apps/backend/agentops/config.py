from __future__ import annotations

import os
from dataclasses import dataclass


def optional_float(name: str) -> float | None:
    value = os.getenv(name)
    if value is None or not value.strip():
        return None
    try:
        return float(value)
    except ValueError:
        return None


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv(
        "DATABASE_URL", "postgresql://agentops:agentops@postgres:5432/agentops"
    )
    object_broker_url: str = os.getenv(
        "OBJECT_BROKER_URL", "http://s3-broker:8081"
    ).rstrip("/")
    s3_bucket: str = os.getenv("S3_BUCKET", "")
    aws_region: str = os.getenv("AWS_REGION", "us-east-1")
    worker_id: str = os.getenv("WORKER_ID", "worker-1")
    lease_seconds: int = int(os.getenv("LEASE_SECONDS", "60"))
    max_attempts: int = int(os.getenv("MAX_INGESTION_ATTEMPTS", "3"))
    upload_limit_bytes: int = int(os.getenv("UPLOAD_LIMIT_BYTES", str(25 * 1024 * 1024)))
    embedding_model: str = os.getenv(
        "EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    )
    embedding_dimensions: int = int(os.getenv("EMBEDDING_DIMENSIONS", "384"))
    incident_queue_url: str = os.getenv("INCIDENT_QUEUE_URL", "")
    persistent_monthly_usd: float | None = optional_float("PERSISTENT_MONTHLY_USD")
    bounded_session_usd: float | None = optional_float("BOUNDED_SESSION_USD")
    planned_maximum_usd: float | None = optional_float("PLANNED_MAXIMUM_USD")
    cloudwatch_namespace: str = "AgentOps/Application"


settings = Settings()

