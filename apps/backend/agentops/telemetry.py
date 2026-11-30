from __future__ import annotations

import json
import os
from contextlib import contextmanager
from typing import Any, Iterator, Literal


ObservationType = Literal[
    "span", "agent", "generation", "retriever", "tool", "chain", "evaluator", "guardrail"
]
SENSITIVE_KEYS = ("secret", "token", "password", "authorization", "credential", "api_key")


def sanitize(value: Any, max_bytes: int = 8192) -> Any:
    def clean(item: Any, key: str = "") -> Any:
        if any(marker in key.lower() for marker in SENSITIVE_KEYS):
            return "[REDACTED]"
        if isinstance(item, dict):
            return {str(k): clean(v, str(k)) for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [clean(part) for part in item[:50]]
        if isinstance(item, str):
            return item[:2048]
        if item is None or isinstance(item, (bool, int, float)):
            return item
        return str(item)[:2048]

    cleaned = clean(value)
    encoded = json.dumps(cleaned, default=str).encode()
    if len(encoded) <= max_bytes:
        return cleaned
    return {"truncated": True, "sha256": __import__("hashlib").sha256(encoded).hexdigest()}


class Telemetry:
    def __init__(self) -> None:
        enabled = os.getenv("LANGFUSE_ENABLED", "false").lower() == "true"
        automated = os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true"
        self.enabled = enabled and not automated
        self.client: Any | None = None
        if self.enabled:
            public = os.getenv("LANGFUSE_PUBLIC_KEY")
            secret = os.getenv("LANGFUSE_SECRET_KEY")
            if not public or not secret:
                self.enabled = False
                return
            try:
                from langfuse import Langfuse

                self.client = Langfuse(
                    public_key=public,
                    secret_key=secret,
                    base_url=os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com"),
                    tracing_enabled=True,
                    flush_at=25,
                    flush_interval=5,
                    sample_rate=float(os.getenv("LANGFUSE_SAMPLE_RATE", "1")),
                )
            except Exception:
                self.enabled = False
                self.client = None

    @contextmanager
    def observation(
        self,
        name: str,
        as_type: ObservationType,
        *,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any | None]:
        if not self.enabled or self.client is None:
            yield None
            return
        try:
            with self.client.start_as_current_observation(
                name=name,
                as_type=as_type,
                input=sanitize(input),
                metadata=sanitize(metadata or {}),
            ) as observation:
                yield observation
        except Exception:
            # Observation is deliberately never a workflow dependency.
            yield None

    def event(self, name: str, *, input: Any = None, metadata: dict[str, Any] | None = None) -> None:
        if not self.enabled or self.client is None:
            return
        try:
            self.client.create_event(
                name=name,
                input=sanitize(input),
                metadata=sanitize(metadata or {}),
            )
        except Exception:
            return


telemetry = Telemetry()
