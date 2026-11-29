from __future__ import annotations

import hashlib

import httpx

from .config import settings


class BrokerObjectStore:
    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = (base_url or settings.object_broker_url).rstrip("/")

    def put(self, key: str, content: bytes) -> dict[str, object]:
        checksum = hashlib.sha256(content).hexdigest()
        response = httpx.put(
            f"{self.base_url}/objects/{key}",
            content=content,
            headers={"x-agentops-sha256": checksum},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()

    def get(self, key: str, version_id: str) -> bytes:
        response = httpx.get(
            f"{self.base_url}/objects/{key}",
            params={"version_id": version_id},
            timeout=30,
        )
        response.raise_for_status()
        return response.content

