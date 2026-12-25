from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .config import settings, validate_runtime_settings
from .db import (
    create_document,
    get_document_by_idempotency,
    get_incident_by_event_id,
    get_incident,
    approve_action,
    get_document,
    benchmark_dashboard,
    command_center_overview,
    incident_observatory,
    list_documents,
    list_incidents,
    list_verified_memory,
    migrate,
    record_api_request,
    record_model_call,
    record_query,
    request_metrics,
    retrieve,
)
from .grounding import (
    GroundingError,
    StructuredAnswerDelta,
    grounded_prompt,
    grounded_response_format,
    parse_structured_grounded_answer,
)
from .model_gateway import GatewayError, runtime_gateway
from .object_store import BrokerObjectStore
from .telemetry import sanitize, telemetry
from .chaos import (
    ChaosManager,
    ChaosManifest,
    prepare_scenario,
    scenario_catalog,
    sign_manifest,
)
from .runtime_status import broker_json, infrastructure_status, kubernetes_status
from .incidents import intake_events, intake_fault_observation
from .instrumentation import (
    configure_opentelemetry,
    configure_structured_logging,
    install_http_metrics,
    observe_model_failure,
    observe_model_result,
    prometheus_response,
    STREAM_REQUESTS,
)


app = FastAPI(title="AgentOps RAG API", version="0.1.0")
configure_structured_logging()
install_http_metrics(app, service=os.getenv("OTEL_SERVICE_NAME", "rag-api"))
otel_enabled = configure_opentelemetry(app)
_memory_fault_buffer: bytearray | None = None


@app.middleware("http")
async def enforce_api_role(request: Request, call_next):
    """Keep the monitored RAG API surface separate from the AIOps control API."""

    role = os.getenv("AGENTOPS_API_ROLE", "combined").strip().lower()
    path = request.url.path
    workload_path = path == "/api/v1/query" or path.startswith("/api/v1/documents")
    if path.startswith("/api/v1/"):
        if role == "control" and workload_path:
            return JSONResponse({"detail": "route is disabled on the control plane"}, status_code=404)
        if role == "workload" and not workload_path:
            return JSONResponse({"detail": "route is disabled on the monitored workload"}, status_code=404)
    return await call_next(request)


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


class ChaosStartRequest(BaseModel):
    manifest: ChaosManifest
    signature: str = Field(pattern=r"^[0-9a-f]{64}$")
    approval_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ApprovalRequest(BaseModel):
    action_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    approved: bool
    expires_at: datetime


class ChaosPrepareRequest(BaseModel):
    scenario_id: str = Field(min_length=3, max_length=80)
    duration_seconds: int = Field(default=60, ge=10, le=300)
    parameters: dict[str, int | float | str | bool] = Field(default_factory=dict)


def authenticated_principal(
    required_role: str,
    *,
    user: str | None,
    roles: str | None,
    gateway_token: str | None,
) -> str:
    """Accept identity only from a gateway holding the server-side shared secret."""
    configured = settings.trusted_gateway_token
    if len(configured) < 32:
        raise HTTPException(status_code=503, detail="authenticated operator gateway is not configured")
    if not gateway_token or not __import__("hmac").compare_digest(gateway_token, configured):
        raise HTTPException(status_code=401, detail="trusted gateway authentication required")
    principal = (user or "").strip()
    granted = {item.strip() for item in (roles or "").split(",") if item.strip()}
    if not principal:
        raise HTTPException(status_code=401, detail="authenticated principal is missing")
    if required_role not in granted:
        raise HTTPException(status_code=403, detail=f"{required_role} role required")
    return principal[:200]


def serializable(row: dict[str, object]) -> dict[str, object]:
    return jsonable_encoder(row)


@app.middleware("http")
async def request_telemetry(request, call_next):
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        # Never record request bodies, query strings, headers, or identifiers.
        route = request.scope.get("route")
        route_path = getattr(route, "path", request.url.path)
        if route_path not in {"/health/live", "/health/ready"}:
            try:
                await asyncio.to_thread(
                    record_api_request,
                    request.method,
                    route_path,
                    status_code,
                    (time.perf_counter() - started) * 1000,
                )
            except Exception:
                pass


@app.on_event("startup")
def startup() -> None:
    if os.getenv("AGENTOPS_API_ROLE", "combined").strip().lower() not in {"combined", "control", "workload"}:
        raise RuntimeError("AGENTOPS_API_ROLE must be combined, control, or workload")
    validate_runtime_settings()
    migrate()


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
def ready() -> dict[str, str]:
    # Application readiness depends on its authoritative store, not on an
    # optional external inference provider.
    list_documents()
    return {"status": "ready"}


@app.get("/health/inference")
def inference_health() -> dict[str, object]:
    return {"status": "independent", "providers": runtime_gateway().status()}


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics() -> Response:
    return prometheus_response()


@app.post("/api/v1/signals/alertmanager", status_code=202)
def alertmanager_signal(
    payload: dict[str, Any],
    authorization: str | None = Header(default=None),
) -> dict[str, object]:
    expected = os.getenv("ALERTMANAGER_WEBHOOK_TOKEN", "")
    if len(expected) < 32:
        raise HTTPException(status_code=503, detail="Alertmanager webhook authentication is not configured")
    supplied = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not __import__("hmac").compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="invalid Alertmanager webhook authentication")
    accepted = intake_events(payload)
    return {
        "accepted": len(accepted),
        "incidents": [incident_id for incident_id, _ in accepted if incident_id],
    }


@app.post("/api/v1/documents", status_code=202)
async def upload_document(
    file: UploadFile = File(...),
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
) -> dict[str, object]:
    content = await file.read(settings.upload_limit_bytes + 1)
    if len(content) > settings.upload_limit_bytes:
        raise HTTPException(status_code=413, detail="file exceeds 25 MiB limit")
    if not content:
        raise HTTPException(status_code=400, detail="empty documents are not accepted")
    filename = (file.filename or "document.txt")[:255]
    document_id = uuid.uuid5(uuid.NAMESPACE_URL, f"agentops/document/{idempotency_key}")
    object_key = f"documents/{document_id}/source"
    try:
        existing = get_document_by_idempotency(idempotency_key)
        if existing:
            if existing["sha256"] != hashlib.sha256(content).hexdigest():
                raise ValueError("idempotency key was already used for different content")
            return {**serializable(existing), "created": False}
        stored = BrokerObjectStore().put(object_key, content)
        row, created = create_document(
            idempotency_key=idempotency_key,
            filename=filename,
            content=content,
            object_key=object_key,
            object_version_id=str(stored["version_id"]),
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        **serializable(row),
        "created": created,
        "sha256": hashlib.sha256(content).hexdigest(),
    }


@app.get("/api/v1/documents")
def documents() -> list[dict[str, object]]:
    return [serializable(row) for row in list_documents()]


@app.get("/api/v1/documents/{document_id}")
def document(document_id: str) -> dict[str, object]:
    row = get_document(document_id)
    if not row:
        raise HTTPException(status_code=404, detail="document not found")
    return serializable(row)


@app.get("/api/v1/incidents")
def incidents() -> list[dict[str, object]]:
    return [serializable(row) for row in list_incidents()]


@app.get("/api/v1/incidents/by-event/{event_id}")
def incident_by_event(event_id: str) -> dict[str, object]:
    row = get_incident_by_event_id(event_id)
    if not row:
        raise HTTPException(status_code=404, detail="incident event not found")
    return serializable(row)


@app.get("/api/v1/incidents/{incident_id}")
def incident_detail(incident_id: str) -> dict[str, object]:
    row = get_incident(incident_id)
    if not row:
        raise HTTPException(status_code=404, detail="incident not found")
    return serializable(row)


@app.get("/api/v1/incidents/{incident_id}/observatory")
def incident_observatory_detail(incident_id: str) -> dict[str, object]:
    row = incident_observatory(incident_id)
    if not row:
        raise HTTPException(status_code=404, detail="incident not found")
    return serializable(sanitize(row))


@app.post("/api/v1/incidents/{incident_id}/approvals", status_code=202)
def approve_incident_action(
    incident_id: str,
    request: ApprovalRequest,
    x_authenticated_user: str | None = Header(default=None),
    x_authenticated_roles: str | None = Header(default=None),
    x_agentops_gateway_token: str | None = Header(default=None),
) -> dict[str, object]:
    approver = authenticated_principal(
        "approver", user=x_authenticated_user, roles=x_authenticated_roles,
        gateway_token=x_agentops_gateway_token,
    )
    expiry = request.expires_at
    if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="approval expiry must be timezone-aware and in the future")
    if (expiry - datetime.now(timezone.utc)).total_seconds() > 600:
        raise HTTPException(status_code=400, detail="approval expiry cannot exceed ten minutes")
    try:
        return serializable(
            approve_action(
                incident_id,
                action_hash=request.action_hash,
                approved=request.approved,
                approver_reference=approver,
                expires_at=expiry,
            )
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/api/v1/chaos/experiments")
def chaos_experiments() -> list[dict[str, object]]:
    return [serializable(row) for row in ChaosManager().list_public()]


@app.get("/api/v1/chaos/scenarios")
def chaos_scenarios() -> list[dict[str, object]]:
    return scenario_catalog()


@app.post("/api/v1/chaos/prepare")
def prepare_chaos(
    request: ChaosPrepareRequest,
    x_authenticated_user: str | None = Header(default=None),
    x_authenticated_roles: str | None = Header(default=None),
    x_agentops_gateway_token: str | None = Header(default=None),
) -> dict[str, object]:
    authenticated_principal(
        "operator", user=x_authenticated_user, roles=x_authenticated_roles,
        gateway_token=x_agentops_gateway_token,
    )
    try:
        manifest = prepare_scenario(
            request.scenario_id, request.duration_seconds, request.parameters
        )
        manager = ChaosManager()
        signature = sign_manifest(manifest, manager.signing_key)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "manifest": manifest.model_dump(),
        "manifest_hash": manifest.manifest_hash,
        "signature": signature,
        "approval_hash": manifest.manifest_hash,
        "risk": "R2",
        "requires_confirmation": True,
        "expires_after_seconds": manifest.duration_seconds,
    }


@app.get("/api/v1/chaos/experiments/{experiment_id}")
def chaos_experiment_detail(experiment_id: str) -> dict[str, object]:
    row = ChaosManager().detail(experiment_id)
    if row is None:
        raise HTTPException(status_code=404, detail="experiment not found")
    return serializable(row)


@app.delete("/api/v1/chaos/experiments/{experiment_id}")
def cancel_chaos(
    experiment_id: str,
    x_authenticated_user: str | None = Header(default=None),
    x_authenticated_roles: str | None = Header(default=None),
    x_agentops_gateway_token: str | None = Header(default=None),
) -> dict[str, object]:
    authenticated_principal(
        "operator", user=x_authenticated_user, roles=x_authenticated_roles,
        gateway_token=x_agentops_gateway_token,
    )
    try:
        return serializable(ChaosManager().cancel(experiment_id))
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.post("/api/v1/chaos/experiments", status_code=202)
def start_chaos(
    request: ChaosStartRequest,
    x_authenticated_user: str | None = Header(default=None),
    x_authenticated_roles: str | None = Header(default=None),
    x_agentops_gateway_token: str | None = Header(default=None),
) -> dict[str, object]:
    authenticated_principal(
        "operator", user=x_authenticated_user, roles=x_authenticated_roles,
        gateway_token=x_agentops_gateway_token,
    )
    try:
        return serializable(
            ChaosManager().start(request.manifest, request.signature, request.approval_hash)
        )
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except (RuntimeError, ValueError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/api/v1/dashboard/overview")
def dashboard_overview() -> dict[str, object]:
    return serializable({
        **command_center_overview(),
        "kubernetes": kubernetes_status(),
        "inference_mode": os.getenv("INFERENCE_MODE", "gateway"),
        "inference_providers": runtime_gateway().status(),
        "external_inference_budget_usd": float(os.getenv("INFERENCE_EXTERNAL_BUDGET_USD", "0")),
    })


@app.get("/api/v1/monitoring")
def monitoring(minutes: int = 60) -> dict[str, object]:
    bounded = min(max(minutes, 5), 1440)
    cloudwatch = broker_json(
        "/metrics/query",
        method="POST",
        payload={
            "names": [
                "ApiRequestErrorRate", "ApiLatencyMs", "IngestionOldestJobAgeSeconds",
                "IngestionFailureRate", "ModelRequestErrorRate",
            ],
            "minutes": bounded,
            "period_seconds": 60 if bounded <= 180 else 300,
        },
    )
    return serializable({
        "source": "recorded-postgresql-and-cloudwatch",
        "requests": request_metrics(bounded),
        "cloudwatch": cloudwatch,
        "kubernetes": kubernetes_status(),
    })


@app.get("/api/v1/memory")
def verified_memory() -> list[dict[str, object]]:
    return [serializable(row) for row in list_verified_memory()]


@app.get("/api/v1/benchmarks")
def benchmarks() -> dict[str, object]:
    recorded = benchmark_dashboard()
    candidates = [
        Path("/app/config/benchmark-scenarios.json"),
        Path(__file__).resolve().parents[3] / "config" / "benchmark-scenarios.json",
    ]
    suite: dict[str, Any] = {}
    for path in candidates:
        if path.is_file():
            suite = json.loads(path.read_text(encoding="utf-8"))
            break
    return serializable({
        **recorded,
        "suite": suite,
        "evaluation_modes": {
            "recorded_runs": "Persisted benchmark results from PostgreSQL.",
            "suite": "Frozen deterministic replay configuration; not a live or real-LLM result.",
        },
    })


@app.get("/api/v1/infrastructure")
def infrastructure() -> dict[str, object]:
    return serializable(infrastructure_status())


@app.get("/api/v1/workflow/definition")
def workflow_definition() -> dict[str, object]:
    return {
        "name": "controlled-multi-agent-v1",
        "nodes": [
            {"id": "triage", "actor": "deterministic-orchestrator"},
            {"id": "investigation_agent", "actor": "investigation-agent"},
            {"id": "remediation_agent", "actor": "remediation-agent"},
            {"id": "authorization", "actor": "policy-engine"},
            {"id": "approval", "actor": "human-operator"},
            {"id": "execution", "actor": "bounded-executor"},
            {"id": "verification", "actor": "verification-worker"},
        ],
        "edges": [
            ["triage", "investigation_agent"],
            ["investigation_agent", "remediation_agent"],
            ["remediation_agent", "authorization"],
            ["authorization", "approval"],
            ["authorization", "execution"],
            ["approval", "execution"],
            ["execution", "verification"],
        ],
        "limits": {"reasoning_rounds": 3, "tool_calls": 8, "llm_calls": 2},
        "observability": {
            "langfuse": telemetry.enabled,
            "opentelemetry": otel_enabled,
            "prometheus": True,
            "source": "recorded workflow events and actual runtime instrumentation",
        },
    }


def sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.post("/api/v1/query")
async def query(request: QueryRequest) -> StreamingResponse:
    async def events():
        global _memory_fault_buffer
        query_started = time.perf_counter()
        active_fault = ChaosManager().active("rag-api")
        if active_fault and active_fault["manifest"]["fault"] == "memory_pressure":
            size = min(int(active_fault["manifest"]["parameters"].get("megabytes", 1)), 64)
            if _memory_fault_buffer is None or len(_memory_fault_buffer) != size * 1024 * 1024:
                _memory_fault_buffer = bytearray(size * 1024 * 1024)
        else:
            _memory_fault_buffer = None
        if active_fault:
            manifest = active_fault["manifest"]
            if manifest["fault"] == "latency":
                await asyncio.sleep(min(int(manifest["parameters"].get("milliseconds", 0)), 5000) / 1000)
                await asyncio.to_thread(
                    intake_fault_observation,
                    str(active_fault["id"]), manifest,
                    observation="bounded query latency observed",
                )
            if manifest["fault"] in {"model_failure", "error_rate"}:
                selector = int(hashlib.sha256(f"{manifest['seed']}:{request.question}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
                rate = 1.0 if manifest["fault"] == "model_failure" else float(manifest["parameters"].get("rate", 0))
                if selector < rate:
                    await asyncio.to_thread(
                        intake_fault_observation,
                        str(active_fault["id"]), manifest,
                        observation=f"bounded {manifest['fault'].replace('_', ' ')} observed",
                    )
                    await asyncio.to_thread(
                        broker_json, "/metrics", method="POST",
                        payload={"name": "ApiRequestErrorRate", "value": 100},
                    )
                    yield sse("error", {"code": "INJECTED_FAILURE", "detail": "bounded experiment fault"})
                    return
        with telemetry.observation(
            "rag-hybrid-retrieval",
            "retriever",
            input={"question_sha256": hashlib.sha256(request.question.encode()).hexdigest()},
        ) as observation:
            chunks = retrieve(request.question)
            if observation is not None:
                observation.update(
                    output={"count": len(chunks), "chunk_ids": [str(item["id"]) for item in chunks]}
                )
        yield sse(
            "retrieval",
            {
                "count": len(chunks),
                "sources": [
                    {
                        "chunk_id": str(item["id"]),
                        "filename": item["filename"],
                        "position": item["position"],
                        "score": float(item["score"]),
                        "excerpt": item["content"][:280],
                    }
                    for item in chunks
                ],
            },
        )
        gateway_result = None
        try:
            with telemetry.observation(
                "rag-grounded-answer",
                "chain",
                input={"retrieved_count": len(chunks), "routing": "provider-neutral"},
            ) as observation:
                if active_fault and active_fault["manifest"]["fault"] == "rag_quality":
                    await asyncio.to_thread(
                        intake_fault_observation,
                        str(active_fault["id"]), active_fault["manifest"],
                        observation="grounding quality guard abstention observed",
                    )
                    raise GroundingError("bounded RAG quality experiment")
                prompt = grounded_prompt(request.question, chunks)
                structured_stream = StructuredAnswerDelta()
                token_queue: asyncio.Queue[str] = asyncio.Queue()
                loop = asyncio.get_running_loop()

                def on_token(token: str) -> None:
                    answer_delta = structured_stream.feed(token)
                    if answer_delta:
                        loop.call_soon_threadsafe(token_queue.put_nowait, answer_delta)

                inference = asyncio.create_task(
                    asyncio.to_thread(
                        runtime_gateway().stream,
                        prompt=prompt,
                        on_token=on_token,
                        mode="free",
                        response_format=grounded_response_format(chunks),
                    )
                )
                while not inference.done() or not token_queue.empty():
                    try:
                        token = await asyncio.wait_for(token_queue.get(), timeout=0.1)
                    except TimeoutError:
                        continue
                    # The browser must treat streamed text as provisional until
                    # structured parsing, citation validation, and cost policy pass.
                    yield sse("provisional", {"text": token, "validated": False})
                gateway_result = await inference
                observe_model_result(gateway_result, "rag")
                grounded = parse_structured_grounded_answer(gateway_result.text, chunks)
                if observation is not None:
                    observation.update(
                        output={"citation_count": len(grounded.citation_ids)},
                        metadata={
                            "provider": gateway_result.provider,
                            "model": gateway_result.actual_model,
                            "external_cost_usd": str(gateway_result.reported_cost_usd),
                        },
                    )
                STREAM_REQUESTS.labels("rag-api", "grounded_query", "success").inc()
        except (GroundingError, GatewayError) as error:
            STREAM_REQUESTS.labels("rag-api", "grounded_query", "error").inc()
            if gateway_result is None and isinstance(error, GatewayError):
                observe_model_failure()
            query_id = record_query(
                question=request.question,
                answer="",
                citations=[],
                outcome="abstained",
                generation_provider=gateway_result.provider if gateway_result else "unavailable",
                external_cost_usd=gateway_result.reported_cost_usd if gateway_result else None,
            )
            if gateway_result is not None:
                record_model_call(gateway_result, related_id=query_id)
            yield sse(
                "error",
                {
                    "code": getattr(error, "code", "INSUFFICIENT_EVIDENCE"),
                    "detail": str(error),
                    "query_id": query_id,
                    "invalidate_provisional": True,
                },
            )
            return
        citations = [
            {
                "chunk_id": str(item["id"]),
                "document_id": str(item["document_id"]),
                "filename": item["filename"],
                "position": item["position"],
            }
            for item in chunks
            if str(item["id"]) in grounded.citation_ids
        ]
        query_id = record_query(
            question=request.question,
            answer=grounded.answer,
            citations=list(grounded.citation_ids),
            outcome="grounded",
            generation_provider=gateway_result.provider,
            external_cost_usd=gateway_result.reported_cost_usd,
        )
        record_model_call(gateway_result, related_id=query_id)
        latency_ms = round((time.perf_counter() - query_started) * 1000, 2)
        await asyncio.gather(
            asyncio.to_thread(
                broker_json, "/metrics", method="POST",
                payload={"name": "ApiLatencyMs", "value": latency_ms},
            ),
            asyncio.to_thread(
                broker_json, "/metrics", method="POST",
                payload={"name": "ApiRequestErrorRate", "value": 0},
            ),
        )
        yield sse("citations", citations)
        yield sse(
            "done",
            {
                "query_id": query_id,
                "outcome": "grounded",
                "provider": gateway_result.provider,
                "model": gateway_result.actual_model,
                "external_cost_usd": float(gateway_result.reported_cost_usd) if gateway_result.reported_cost_usd is not None else None,
                "inference_mode": gateway_result.requested_mode,
                "prompt_tokens": gateway_result.prompt_tokens,
                "completion_tokens": gateway_result.completion_tokens,
                "latency_ms": gateway_result.latency_ms,
                "request_latency_ms": latency_ms,
                "time_to_first_token_ms": gateway_result.time_to_first_token_ms,
                "retry_count": gateway_result.retry_count,
                "fallback_reason": getattr(gateway_result, "fallback_reason", None),
            },
        )

    return StreamingResponse(events(), media_type="text/event-stream")

