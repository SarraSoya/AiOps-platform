"""Exercise the deployed AWS Phase 1 slice through its public HTTP contract."""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
import uuid


DOCUMENT = b"""AgentOps recovery objectives are two minutes for stateless pod recovery,
five minutes for ingestion worker recovery, and thirty minutes for restoring a
self-hosted PostgreSQL server. Accepted ingestion jobs have zero intended RPO.
Every grounded answer must cite only chunks supplied by hybrid retrieval.
"""


def request(url: str, *, method: str = "GET", data: bytes | None = None, headers=None):
    value = urllib.request.Request(url, method=method, data=data, headers=headers or {})
    with urllib.request.urlopen(value, timeout=30) as response:
        return response.status, response.read(), dict(response.headers)


def multipart() -> tuple[bytes, str]:
    boundary = "agentops-" + uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"recovery.txt\"\r\n"
        "Content-Type: text/plain\r\n\r\n"
    ).encode() + DOCUMENT + f"\r\n--{boundary}--\r\n".encode()
    return body, boundary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("base_url")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    status, body, _ = request(f"{base}/health/ready")
    assert status == 200 and json.loads(body)["status"] == "ready"
    payload, boundary = multipart()
    key = "phase1-acceptance-fixed-key"
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", "Idempotency-Key": key}
    status, body, _ = request(f"{base}/api/v1/documents", method="POST", data=payload, headers=headers)
    assert status == 202
    first = json.loads(body)
    duplicate_payload, duplicate_boundary = multipart()
    duplicate_headers = {"Content-Type": f"multipart/form-data; boundary={duplicate_boundary}", "Idempotency-Key": key}
    status, body, _ = request(f"{base}/api/v1/documents", method="POST", data=duplicate_payload, headers=duplicate_headers)
    duplicate = json.loads(body)
    assert status == 202 and duplicate["id"] == first["id"] and duplicate["created"] is False
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        _, body, _ = request(f"{base}/api/v1/documents/{first['id']}")
        document = json.loads(body)
        if document["status"] == "ready": break
        if document["status"] == "failed": raise AssertionError("deployed ingestion failed")
        time.sleep(2)
    else: raise AssertionError("deployed ingestion did not finish within 120 seconds")
    query = json.dumps({"question": "What are the AgentOps recovery objectives?"}).encode()
    status, body, response_headers = request(f"{base}/api/v1/query", method="POST", data=query, headers={"Content-Type": "application/json"})
    text = body.decode()
    assert status == 200 and "text/event-stream" in response_headers.get("Content-Type", "")
    # Answer deltas remain provisional until the complete structured response,
    # citations, and zero-cost metadata have all passed validation.
    assert "event: provisional" in text and "event: citations" in text and "recovery.txt" in text
    blocks = [block.splitlines() for block in text.strip().split("\n\n")]
    done = next(
        json.loads(next(line[6:] for line in block if line.startswith("data: ")))
        for block in blocks
        if "event: done" in block
    )
    assert done["outcome"] == "grounded"
    assert done["inference_mode"] == "free"
    assert done["provider"] != "mock" and done["model"].endswith(":free")
    assert done["external_cost_usd"] == 0
    assert done["prompt_tokens"] > 0 and done["completion_tokens"] > 0
    assert done["time_to_first_token_ms"] is not None
    print(json.dumps({"status":"passed","document_id":first["id"],"idempotency_reused":True,"ingestion_status":document["status"],"streamed_provider_tokens":True,"generation_provider":done["provider"],"actual_model":done["model"],"prompt_tokens":done["prompt_tokens"],"completion_tokens":done["completion_tokens"],"latency_ms":done["latency_ms"],"external_cost_usd":done["external_cost_usd"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
