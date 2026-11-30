from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .config import settings
from .db import (
    create_document,
    get_document_by_idempotency,
    get_incident_by_event_id,
    get_incident,
    approve_action,
    get_document,
    list_documents,
    list_incidents,
    migrate,
    record_model_call,
    record_query,
    retrieve,
)
from .grounding import GroundingError, mock_generate
from .model_gateway import ModelGateway
from .object_store import BrokerObjectStore
from .telemetry import telemetry
from .chaos import ChaosManager, ChaosManifest


app = FastAPI(title="AgentOps RAG API", version="0.1.0")
_memory_fault_buffer: bytearray | None = None


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


class ChaosStartRequest(BaseModel):
    manifest: ChaosManifest
    signature: str = Field(pattern=r"^[0-9a-f]{64}$")
    approval_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ApprovalRequest(BaseModel):
    action_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    approved: bool
    approver_reference: str = Field(min_length=3, max_length=200)
    expires_at: datetime


def serializable(row: dict[str, object]) -> dict[str, object]:
    return {
        key: value.isoformat()
        if hasattr(value, "isoformat")
        else str(value)
        if isinstance(value, uuid.UUID)
        else value
        for key, value in row.items()
    }


@app.on_event("startup")
def startup() -> None:
    migrate()


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
def ready() -> dict[str, str]:
    list_documents()
    return {"status": "ready"}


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


@app.post("/api/v1/incidents/{incident_id}/approvals", status_code=202)
def approve_incident_action(incident_id: str, request: ApprovalRequest) -> dict[str, object]:
    expiry = request.expires_at
    if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="approval expiry must be timezone-aware and in the future")
    try:
        return serializable(
            approve_action(
                incident_id,
                action_hash=request.action_hash,
                approved=request.approved,
                approver_reference=request.approver_reference,
                expires_at=expiry,
            )
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/api/v1/chaos/experiments")
def chaos_experiments() -> list[dict[str, object]]:
    return [serializable(row) for row in ChaosManager().list_public()]


@app.post("/api/v1/chaos/experiments", status_code=202)
def start_chaos(request: ChaosStartRequest) -> dict[str, object]:
    try:
        return serializable(
            ChaosManager().start(request.manifest, request.signature, request.approval_hash)
        )
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except (RuntimeError, ValueError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.post("/api/v1/query")
async def query(request: QueryRequest) -> StreamingResponse:
    async def events():
        global _memory_fault_buffer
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
            if manifest["fault"] in {"model_failure", "error_rate"}:
                selector = int(hashlib.sha256(f"{manifest['seed']}:{request.question}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
                rate = 1.0 if manifest["fault"] == "model_failure" else float(manifest["parameters"].get("rate", 0))
                if selector < rate:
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
                    {"chunk_id": str(item["id"]), "filename": item["filename"]}
                    for item in chunks
                ],
            },
        )
        try:
            with telemetry.observation(
                "rag-grounded-answer",
                "chain",
                input={"retrieved_count": len(chunks), "provider": "mock"},
            ) as observation:
                if active_fault and active_fault["manifest"]["fault"] == "rag_quality":
                    raise GroundingError("bounded RAG quality experiment")
                grounded = mock_generate(request.question, chunks)
                if observation is not None:
                    observation.update(output={"citation_count": len(grounded.citation_ids)})
        except GroundingError as error:
            query_id = record_query(
                question=request.question,
                answer="",
                citations=[],
                outcome="abstained",
            )
            yield sse(
                "error",
                {
                    "code": "INSUFFICIENT_EVIDENCE",
                    "detail": str(error),
                    "query_id": query_id,
                },
            )
            return
        words = grounded.answer.split()
        for index in range(0, len(words), 6):
            yield sse("token", {"text": " ".join(words[index : index + 6]) + " "})
            await asyncio.sleep(0.01)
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
        )
        gateway_result = ModelGateway().generate(
            prompt=f"Grounded query metadata: {request.question}", mode="mock"
        )
        record_model_call(gateway_result, related_id=query_id)
        yield sse("citations", citations)
        yield sse(
            "done",
            {
                "query_id": query_id,
                "outcome": "grounded",
                "provider": gateway_result.provider,
                "model": gateway_result.actual_model,
                "external_cost_usd": 0,
            },
        )

    return StreamingResponse(events(), media_type="text/event-stream")

