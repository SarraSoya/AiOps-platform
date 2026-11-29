from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Literal


Mode = Literal["mock", "auto_free", "free", "fixed_free"]
ZERO = Decimal("0")


class GatewayError(RuntimeError):
    code = "GATEWAY_ERROR"


class PolicyViolation(GatewayError):
    code = "INFERENCE_POLICY_VIOLATION"


class FreeCapacityUnavailable(GatewayError):
    code = "FREE_CAPACITY_UNAVAILABLE"


@dataclass(frozen=True)
class CatalogSnapshot:
    model_ids: tuple[str, ...]
    sha256: str
    captured_at: float

    def require_fresh(self, max_age_seconds: int, now: float | None = None) -> None:
        age = (time.time() if now is None else now) - self.captured_at
        if age < 0 or age > max_age_seconds:
            raise PolicyViolation("OpenRouter catalog snapshot is stale")


@dataclass(frozen=True)
class GatewayResult:
    text: str
    request_id: str
    requested_mode: Mode
    requested_model: str
    actual_model: str
    provider: str
    candidate_pool_hash: str | None
    prompt_tokens: int
    completion_tokens: int
    reported_cost_usd: Decimal
    latency_ms: int
    retry_count: int
    outcome: str = "completed"


class ZeroCostLedger:
    """Thread-safe ledger that can reserve and record only exact zero cost."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: list[tuple[str, Decimal]] = []

    def record(self, request_id: str, cost: Decimal | str | int) -> None:
        parsed = _money(cost)
        if parsed != ZERO:
            raise PolicyViolation("external inference cost must equal zero")
        with self._lock:
            self._entries.append((request_id, parsed))

    @property
    def total(self) -> Decimal:
        with self._lock:
            return sum((entry[1] for entry in self._entries), ZERO)


def _money(value: Any) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise PolicyViolation("model price is unknown") from error
    if not result.is_finite() or result < ZERO:
        raise PolicyViolation("model price is invalid")
    return result


def _zero_priced(model: dict[str, Any]) -> bool:
    pricing = model.get("pricing")
    if not isinstance(pricing, dict):
        return False
    try:
        return all(_money(pricing.get(field)) == ZERO for field in ("prompt", "completion", "request"))
    except PolicyViolation:
        return False


def validate_catalog(
    models: list[dict[str, Any]],
    *,
    captured_at: float | None = None,
    required_parameter: str = "tools",
) -> CatalogSnapshot:
    accepted: list[str] = []
    for model in models:
        model_id = model.get("id")
        parameters = model.get("supported_parameters", [])
        if (
            isinstance(model_id, str)
            and model_id.endswith(":free")
            and required_parameter in parameters
            and _zero_priced(model)
        ):
            accepted.append(model_id)
    accepted = sorted(set(accepted))
    if not accepted:
        raise PolicyViolation("catalog contains no capable, exact zero-priced free variants")
    encoded = json.dumps(accepted, separators=(",", ":")).encode()
    return CatalogSnapshot(
        model_ids=tuple(accepted),
        sha256=hashlib.sha256(encoded).hexdigest(),
        captured_at=time.time() if captured_at is None else captured_at,
    )


Transport = Callable[[dict[str, Any]], dict[str, Any]]


class ModelGateway:
    def __init__(
        self,
        *,
        ledger: ZeroCostLedger | None = None,
        max_catalog_age_seconds: int = 3600,
        max_attempts: int = 2,
        circuit_cooldown_seconds: int = 60,
    ) -> None:
        self.ledger = ledger or ZeroCostLedger()
        self.max_catalog_age_seconds = max_catalog_age_seconds
        self.max_attempts = max(1, min(max_attempts, 3))
        self.circuit_cooldown_seconds = circuit_cooldown_seconds
        self._circuit_open_until = 0.0

    def generate(
        self,
        *,
        prompt: str,
        mode: Mode = "mock",
        transport: Transport | None = None,
        snapshot: CatalogSnapshot | None = None,
        fixed_model: str | None = None,
        max_output_tokens: int = 512,
    ) -> GatewayResult:
        if not prompt or len(prompt) > 32_000:
            raise PolicyViolation("prompt size is outside the bounded gateway contract")
        if max_output_tokens < 1 or max_output_tokens > 2048:
            raise PolicyViolation("output token limit is outside the bounded gateway contract")
        request_id = str(uuid.uuid4())
        if mode == "mock":
            text = "Mock hypothesis: inspect the supplied evidence and escalate when unsupported."
            self.ledger.record(request_id, ZERO)
            return GatewayResult(
                text=text,
                request_id=request_id,
                requested_mode=mode,
                requested_model="agentops/mock-v1",
                actual_model="agentops/mock-v1",
                provider="local",
                candidate_pool_hash=None,
                prompt_tokens=len(prompt.split()),
                completion_tokens=len(text.split()),
                reported_cost_usd=ZERO,
                latency_ms=0,
                retry_count=0,
            )
        if transport is None:
            raise FreeCapacityUnavailable("remote inference transport is not configured")
        if time.monotonic() < self._circuit_open_until:
            raise FreeCapacityUnavailable("free inference circuit breaker is open")

        allowed: tuple[str, ...]
        pool_hash: str | None = None
        if mode == "auto_free":
            if snapshot is None:
                raise PolicyViolation("auto_free requires a validated catalog snapshot")
            snapshot.require_fresh(self.max_catalog_age_seconds)
            allowed = snapshot.model_ids
            pool_hash = snapshot.sha256
            requested_model = "openrouter/auto"
        elif mode == "free":
            requested_model = "openrouter/free"
            allowed = (requested_model,)
        elif mode == "fixed_free":
            if snapshot is None or fixed_model is None:
                raise PolicyViolation("fixed_free requires a validated snapshot and model")
            snapshot.require_fresh(self.max_catalog_age_seconds)
            if fixed_model not in snapshot.model_ids:
                raise PolicyViolation("fixed model is not in the exact validated free pool")
            requested_model = fixed_model
            allowed = (fixed_model,)
            pool_hash = snapshot.sha256
        else:
            raise PolicyViolation("unsupported routing mode")

        payload = {
            "model": requested_model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_output_tokens,
            "provider": {"max_price": {"prompt": 0, "completion": 0, "request": 0}},
        }
        if mode == "auto_free":
            payload["models"] = list(allowed)

        started = time.monotonic()
        last_error: Exception | None = None
        for attempt in range(self.max_attempts):
            try:
                response = transport(payload)
                actual_model = str(response.get("model", ""))
                if mode in {"auto_free", "fixed_free"} and actual_model not in allowed:
                    raise PolicyViolation("provider returned a model outside the effective allowlist")
                if mode == "free" and not actual_model:
                    raise PolicyViolation("provider omitted the actual selected model")
                usage = response.get("usage") or {}
                cost = _money(usage.get("cost"))
                self.ledger.record(request_id, cost)
                choices = response.get("choices") or []
                if not choices:
                    raise FreeCapacityUnavailable("free provider returned no completion")
                text = str((choices[0].get("message") or {}).get("content", ""))
                if not text:
                    raise FreeCapacityUnavailable("free provider returned an empty completion")
                return GatewayResult(
                    text=text,
                    request_id=request_id,
                    requested_mode=mode,
                    requested_model=requested_model,
                    actual_model=actual_model,
                    provider=str(response.get("provider", "openrouter")),
                    candidate_pool_hash=pool_hash,
                    prompt_tokens=int(usage.get("prompt_tokens", 0)),
                    completion_tokens=int(usage.get("completion_tokens", 0)),
                    reported_cost_usd=cost,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    retry_count=attempt,
                )
            except PolicyViolation:
                self._circuit_open_until = time.monotonic() + self.circuit_cooldown_seconds
                raise
            except Exception as error:  # transport failures and free-capacity responses
                last_error = error
        self._circuit_open_until = time.monotonic() + self.circuit_cooldown_seconds
        raise FreeCapacityUnavailable("free inference unavailable after bounded attempts") from last_error
