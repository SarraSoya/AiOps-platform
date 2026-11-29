from __future__ import annotations

import asyncio
import hashlib
import json
import uuid

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .config import settings
from .db import (
    create_document,
    get_document_by_idempotency,
    get_incident_by_event_id,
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


app = FastAPI(title="AgentOps RAG API", version="0.1.0")


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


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


def sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.post("/api/v1/query")
async def query(request: QueryRequest) -> StreamingResponse:
    async def events():
        chunks = retrieve(request.question)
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
            grounded = mock_generate(request.question, chunks)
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

