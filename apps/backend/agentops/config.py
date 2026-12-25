from __future__ import annotations

import os
import socket
import uuid
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass
from dataclasses import field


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
    worker_id: str = field(default_factory=lambda: os.getenv(
        "WORKER_ID", f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    ))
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
    trusted_gateway_token: str = os.getenv("TRUSTED_GATEWAY_TOKEN", "")
    max_reasoning_rounds: int = int(os.getenv("MAX_REASONING_ROUNDS", "4"))
    max_investigation_tool_calls: int = int(os.getenv("MAX_INVESTIGATION_TOOL_CALLS", "8"))
    max_investigation_llm_calls: int = int(os.getenv("MAX_INVESTIGATION_LLM_CALLS", "5"))
    max_investigation_seconds: int = int(os.getenv("MAX_INVESTIGATION_SECONDS", "180"))


settings = Settings()


def validate_runtime_settings(value: Settings = settings) -> None:
    errors: list[str] = []
    if not 15 <= value.lease_seconds <= 3600:
        errors.append("LEASE_SECONDS must be between 15 and 3600")
    if not 1 <= value.max_attempts <= 20:
        errors.append("MAX_INGESTION_ATTEMPTS must be between 1 and 20")
    if not 1024 <= value.upload_limit_bytes <= 100 * 1024 * 1024:
        errors.append("UPLOAD_LIMIT_BYTES must be between 1 KiB and 100 MiB")
    if value.embedding_dimensions != 384:
        errors.append("EMBEDDING_DIMENSIONS must match the configured 384-dimensional model")
    if not 1 <= value.max_reasoning_rounds <= 12:
        errors.append("MAX_REASONING_ROUNDS must be between 1 and 12")
    if not 1 <= value.max_investigation_tool_calls <= 24:
        errors.append("MAX_INVESTIGATION_TOOL_CALLS must be between 1 and 24")
    if not 1 <= value.max_investigation_llm_calls <= 12:
        errors.append("MAX_INVESTIGATION_LLM_CALLS must be between 1 and 12")
    if not 10 <= value.max_investigation_seconds <= 900:
        errors.append("MAX_INVESTIGATION_SECONDS must be between 10 and 900")
    try:
        if Decimal(os.getenv("INFERENCE_EXTERNAL_BUDGET_USD", "0")) != 0:
            errors.append("INFERENCE_EXTERNAL_BUDGET_USD must remain zero")
    except InvalidOperation:
        errors.append("INFERENCE_EXTERNAL_BUDGET_USD must be numeric")
    for name in ("PROMETHEUS_URL", "TEMPO_URL", "OTEL_EXPORTER_OTLP_ENDPOINT"):
        endpoint = os.getenv(name, "").strip()
        if endpoint and not endpoint.startswith(("http://", "https://")):
            errors.append(f"{name} must use http:// or https://")
    alert_token = os.getenv("ALERTMANAGER_WEBHOOK_TOKEN", "")
    if alert_token and len(alert_token) < 32:
        errors.append("ALERTMANAGER_WEBHOOK_TOKEN must contain at least 32 characters")
    try:
        from .workloads import workload_registry

        workload_registry()
    except Exception as error:
        errors.append(f"workload registry is invalid: {error}")
    if errors:
        raise RuntimeError("invalid AgentOps runtime configuration: " + "; ".join(errors))

