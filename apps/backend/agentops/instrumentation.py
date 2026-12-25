from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

from fastapi import FastAPI, Request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest, start_http_server
from starlette.responses import Response


HTTP_REQUESTS = Counter(
    "agentops_http_requests_total",
    "Completed HTTP requests.",
    ("service", "method", "route", "status_class"),
)
HTTP_DURATION = Histogram(
    "agentops_http_request_duration_seconds",
    "HTTP request duration.",
    ("service", "method", "route"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
STREAM_REQUESTS = Counter(
    "agentops_stream_requests_total",
    "Completed streaming operations by application-level outcome.",
    ("service", "operation", "outcome"),
)
MODEL_REQUESTS = Counter(
    "agentops_model_requests_total",
    "Model requests by provider and observed outcome.",
    ("provider", "outcome"),
)
MODEL_DURATION = Histogram(
    "agentops_model_request_duration_seconds",
    "Model request duration.",
    ("provider", "task_type"),
    buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 45, 90, 120),
)
INGESTION_JOBS = Counter(
    "agentops_ingestion_jobs_total",
    "Ingestion jobs by actual terminal or retry outcome.",
    ("outcome",),
)
INGESTION_BACKLOG = Gauge(
    "agentops_ingestion_backlog_jobs",
    "Number of ingestion jobs eligible or waiting for processing.",
    ("service",),
)
INGESTION_OLDEST_AGE = Gauge(
    "agentops_ingestion_oldest_job_age_seconds",
    "Age of the oldest nonterminal ingestion job, or zero when none exist.",
    ("service",),
)
INVESTIGATION_TOOLS = Counter(
    "agentops_investigation_tool_calls_total",
    "Read-only investigation tool calls by observed outcome.",
    ("tool", "outcome"),
)
INVESTIGATION_TOOL_DURATION = Histogram(
    "agentops_investigation_tool_duration_seconds",
    "Read-only investigation tool duration.",
    ("tool",),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20),
)
INVESTIGATION_DURATION = Histogram(
    "agentops_investigation_duration_seconds",
    "End-to-end diagnosis duration.",
    ("outcome",),
    buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 45, 90, 180),
)
INCIDENT_DELIVERY_LAG = Histogram(
    "agentops_incident_delivery_lag_seconds",
    "Time between the source observation and accepted intake.",
    ("source",),
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 900),
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        trace_id = None
        span_id = None
        try:
            from opentelemetry import trace

            context = trace.get_current_span().get_span_context()
            if context.is_valid:
                trace_id = format(context.trace_id, "032x")
                span_id = format(context.span_id, "016x")
        except Exception:
            pass
        payload: dict[str, Any] = {
            "timestamp": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": trace_id,
            "span_id": span_id,
        }
        for key in ("incident_id", "service_id", "tool_name", "outcome", "event_id"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = str(value)[:200]
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)[:8192]
        return json.dumps(payload, separators=(",", ":"), default=str)


def configure_structured_logging() -> None:
    if os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true":
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())


def configure_opentelemetry(app: FastAPI) -> bool:
    if os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true":
        return False
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
        provider = _install_tracer_provider(
            trace,
            OTLPSpanExporter,
            os.getenv("OTEL_SERVICE_NAME", "agentops-api"),
            endpoint,
        )
        FastAPIInstrumentor.instrument_app(app, excluded_urls="/metrics,/health/live")
        HTTPXClientInstrumentor().instrument()
        PsycopgInstrumentor().instrument()
        return True
    except Exception:
        logging.getLogger(__name__).exception("OpenTelemetry initialization failed")
        return False


def _install_tracer_provider(trace: Any, exporter_type: Any, service: str, endpoint: str) -> Any:
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({
        "service.name": service,
        "service.namespace": "agentops",
        "deployment.environment.name": os.getenv("AGENTOPS_ENVIRONMENT", "development"),
    }))
    provider.add_span_processor(BatchSpanProcessor(exporter_type(
        endpoint=endpoint,
        insecure=os.getenv("OTEL_EXPORTER_OTLP_INSECURE", "false").lower() == "true",
    )))
    trace.set_tracer_provider(provider)
    return provider


def configure_worker_opentelemetry(default_service: str) -> bool:
    """Configure traces and client/database spans for a non-ASGI process."""

    if os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true":
        return False
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor

        _install_tracer_provider(
            trace,
            OTLPSpanExporter,
            os.getenv("OTEL_SERVICE_NAME", default_service),
            endpoint,
        )
        HTTPXClientInstrumentor().instrument()
        PsycopgInstrumentor().instrument()
        return True
    except Exception:
        logging.getLogger(__name__).exception("worker OpenTelemetry initialization failed")
        return False


def install_http_metrics(app: FastAPI, service: str = "rag-api") -> None:
    @app.middleware("http")
    async def observe_http(request: Request, call_next):
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            template = getattr(route, "path", None) or "unmatched"
            if template != "/metrics":
                HTTP_REQUESTS.labels(service, request.method, template, f"{status // 100}xx").inc()
                HTTP_DURATION.labels(service, request.method, template).observe(time.perf_counter() - started)


def prometheus_response() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def start_metrics_server(default_port: int = 9090) -> None:
    port = int(os.getenv("METRICS_PORT", str(default_port)))
    start_http_server(port, addr="0.0.0.0")


def observe_model_result(result: Any, task_type: str) -> None:
    MODEL_REQUESTS.labels(str(result.provider), str(result.outcome)).inc()
    MODEL_DURATION.labels(str(result.provider), task_type).observe(max(0, result.latency_ms) / 1000)


def observe_model_failure(provider: str = "unavailable") -> None:
    MODEL_REQUESTS.labels(provider, "failed").inc()
