from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Literal

import httpx


Mode = Literal["mock", "auto_free", "free", "fixed_free"]
ZERO = Decimal("0")
OPENROUTER_FREE_MODEL = "openrouter/free"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"


class GatewayError(RuntimeError):
    code = "GATEWAY_ERROR"


class PolicyViolation(GatewayError):
    code = "INFERENCE_POLICY_VIOLATION"


class FreeCapacityUnavailable(GatewayError):
    code = "FREE_CAPACITY_UNAVAILABLE"


class ProviderFailure(GatewayError):
    code = "PROVIDER_FAILURE"


class RateLimited(FreeCapacityUnavailable):
    code = "RATE_LIMITED"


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
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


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
    reported_cost_usd: Decimal | None
    latency_ms: int
    retry_count: int
    outcome: str = "completed"
    generation_id: str | None = None
    time_to_first_token_ms: int | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    cost_status: str = "known_zero"
    fallback_reason: str | None = None
    task_type: str = "general"


class ZeroCostLedger:
    """Thread-safe ledger that records only exact-zero settled model cost."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: list[tuple[str, Decimal]] = []

    def record(self, request_id: str, cost: Decimal | str | int | float) -> None:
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
    if value is None:
        raise PolicyViolation("provider did not report settled inference cost")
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
        return all(
            _money(pricing.get(field)) == ZERO
            for field in ("prompt", "completion", "request")
        )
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
        raise PolicyViolation(
            "catalog contains no capable, exact zero-priced free variants"
        )
    encoded = json.dumps(accepted, separators=(",", ":")).encode()
    return CatalogSnapshot(
        model_ids=tuple(accepted),
        sha256=hashlib.sha256(encoded).hexdigest(),
        captured_at=time.time() if captured_at is None else captured_at,
    )


Transport = Callable[[dict[str, Any]], dict[str, Any]]
TokenCallback = Callable[[str], None]


def _retry_after_seconds(value: str | None, attempt: int) -> float:
    if value:
        try:
            return min(max(float(value), 0.0), 5.0)
        except ValueError:
            try:
                delay = parsedate_to_datetime(value).timestamp() - time.time()
                return min(max(delay, 0.0), 5.0)
            except (TypeError, ValueError, OverflowError):
                pass
    return min(0.25 * (2**attempt), 1.0)


def _tool_calls(message: dict[str, Any]) -> tuple[ToolCall, ...]:
    parsed: list[ToolCall] = []
    for raw in message.get("tool_calls") or []:
        function = raw.get("function") or {}
        name = function.get("name")
        arguments = function.get("arguments")
        if not isinstance(name, str) or not name:
            raise PolicyViolation("provider returned a tool call without a name")
        try:
            value = json.loads(arguments) if isinstance(arguments, str) else arguments
        except json.JSONDecodeError as error:
            raise PolicyViolation("provider returned invalid tool arguments") from error
        if not isinstance(value, dict):
            raise PolicyViolation("tool arguments must be a JSON object")
        parsed.append(ToolCall(str(raw.get("id", "")), name, value))
    return tuple(parsed)


class ModelGateway:
    def __init__(
        self,
        *,
        ledger: ZeroCostLedger | None = None,
        max_catalog_age_seconds: int = 3600,
        max_attempts: int = 3,
        circuit_cooldown_seconds: int = 60,
        api_key: str | None = None,
        endpoint: str = OPENROUTER_CHAT_URL,
        timeout_seconds: float = 45,
    ) -> None:
        self.ledger = ledger or ZeroCostLedger()
        self.max_catalog_age_seconds = max_catalog_age_seconds
        self.max_attempts = max(1, min(max_attempts, 3))
        self.circuit_cooldown_seconds = circuit_cooldown_seconds
        self.api_key = api_key
        self.endpoint = endpoint
        self.timeout_seconds = min(max(timeout_seconds, 5), 120)
        self._circuit_open_until = 0.0
        self._circuit_lock = threading.Lock()

    @classmethod
    def from_environment(cls) -> "ModelGateway":
        if os.getenv("INFERENCE_EXTERNAL_BUDGET_USD", "0") != "0":
            raise PolicyViolation("runtime external inference budget must be exactly zero")
        return cls(
            api_key=os.getenv("OPENROUTER_API_KEY"),
            max_attempts=int(os.getenv("INFERENCE_MAX_ATTEMPTS", "3")),
            circuit_cooldown_seconds=int(
                os.getenv("INFERENCE_CIRCUIT_COOLDOWN_SECONDS", "60")
            ),
            timeout_seconds=float(os.getenv("INFERENCE_TIMEOUT_SECONDS", "45")),
        )

    def _require_remote_ready(self) -> None:
        if not self.api_key:
            raise FreeCapacityUnavailable("OPENROUTER_API_KEY is not configured")
        with self._circuit_lock:
            if time.monotonic() < self._circuit_open_until:
                raise FreeCapacityUnavailable("free inference circuit breaker is open")

    def _open_circuit(self) -> None:
        with self._circuit_lock:
            self._circuit_open_until = (
                time.monotonic() + self.circuit_cooldown_seconds
            )

    def _route(
        self,
        mode: Mode,
        snapshot: CatalogSnapshot | None,
        fixed_model: str | None,
    ) -> tuple[str, tuple[str, ...], str | None]:
        if mode == "free":
            return OPENROUTER_FREE_MODEL, (OPENROUTER_FREE_MODEL,), None
        if mode == "auto_free":
            if snapshot is None:
                raise PolicyViolation("auto_free requires a validated catalog snapshot")
            snapshot.require_fresh(self.max_catalog_age_seconds)
            return "openrouter/auto", snapshot.model_ids, snapshot.sha256
        if mode == "fixed_free":
            if snapshot is None or fixed_model is None:
                raise PolicyViolation("fixed_free requires a validated snapshot and model")
            snapshot.require_fresh(self.max_catalog_age_seconds)
            if fixed_model not in snapshot.model_ids:
                raise PolicyViolation(
                    "fixed model is not in the exact validated free pool"
                )
            return fixed_model, (fixed_model,), snapshot.sha256
        raise PolicyViolation("unsupported routing mode")

    def _payload(
        self,
        *,
        prompt: str,
        requested_model: str,
        mode: Mode,
        allowed: tuple[str, ...],
        max_output_tokens: int,
        messages: list[dict[str, Any]] | None,
        tools: list[dict[str, Any]] | None,
        tool_choice: dict[str, Any] | str | None,
        response_format: dict[str, Any] | None,
        stream: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": requested_model,
            "messages": messages or [{"role": "user", "content": prompt}],
            "max_tokens": max_output_tokens,
            "stream": stream,
            "usage": {"include": True},
            "provider": {
                "max_price": {"prompt": 0, "completion": 0, "request": 0},
                "require_parameters": True,
            },
        }
        if mode == "auto_free":
            payload["models"] = list(allowed)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"
        if response_format:
            payload["response_format"] = response_format
        return payload

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": os.getenv("OPENROUTER_SITE_URL", "https://agentops.local"),
            "X-OpenRouter-Title": "AgentOps",
        }

    def _validate_response_identity(
        self, mode: Mode, actual_model: str, allowed: tuple[str, ...]
    ) -> None:
        if not actual_model:
            raise PolicyViolation("provider omitted the actual selected model")
        if mode in {"auto_free", "fixed_free"} and actual_model not in allowed:
            raise PolicyViolation(
                "provider returned a model outside the effective free allowlist"
            )
        if mode == "free" and not actual_model.endswith(":free"):
            raise PolicyViolation(
                "openrouter/free selected a model without an explicit free variant"
            )

    def _result(
        self,
        *,
        response: dict[str, Any],
        request_id: str,
        mode: Mode,
        requested_model: str,
        allowed: tuple[str, ...],
        pool_hash: str | None,
        started: float,
        retry_count: int,
        text: str | None = None,
        time_to_first_token_ms: int | None = None,
        tool_calls: tuple[ToolCall, ...] | None = None,
    ) -> GatewayResult:
        actual_model = str(response.get("model", ""))
        self._validate_response_identity(mode, actual_model, allowed)
        usage = response.get("usage")
        if not isinstance(usage, dict):
            raise PolicyViolation("provider omitted final usage metadata")
        provider = str(response.get("provider") or "")
        if not provider:
            raise PolicyViolation("provider omitted the actual provider identity")
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        if prompt_tokens <= 0 or completion_tokens <= 0:
            raise PolicyViolation("provider returned incomplete token usage")
        cost = _money(usage.get("cost"))
        self.ledger.record(request_id, cost)
        if text is None or tool_calls is None:
            choices = response.get("choices") or []
            if not choices:
                raise ProviderFailure("free provider returned no completion")
            choice = choices[0]
            if choice.get("finish_reason") in {"error", "content_filter", "length"}:
                raise ProviderFailure(
                    f"free provider ended with {choice.get('finish_reason')}"
                )
            message = choice.get("message") or {}
            text = str(message.get("content") or "")
            tool_calls = _tool_calls(message)
        if not text and not tool_calls:
            raise ProviderFailure("free provider returned an empty completion")
        return GatewayResult(
            text=text,
            request_id=request_id,
            requested_mode=mode,
            requested_model=requested_model,
            actual_model=actual_model,
            provider=provider,
            candidate_pool_hash=pool_hash,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            reported_cost_usd=cost,
            latency_ms=int((time.monotonic() - started) * 1000),
            retry_count=retry_count,
            generation_id=str(response.get("id") or "") or None,
            time_to_first_token_ms=time_to_first_token_ms,
            tool_calls=tool_calls,
        )

    def _raise_http(self, response: httpx.Response) -> None:
        detail = ""
        try:
            detail = str((response.json().get("error") or {}).get("message", ""))
        except (ValueError, AttributeError):
            detail = response.text[:300]
        if response.status_code == 429:
            error = RateLimited("OpenRouter free inference is rate limited")
            setattr(error, "retry_after", response.headers.get("Retry-After"))
            raise error
        if response.status_code in {408, 500, 502, 503, 504}:
            raise ProviderFailure(
                f"OpenRouter transient provider failure ({response.status_code}): {detail}"
            )
        if response.status_code == 402:
            raise PolicyViolation("OpenRouter requested payment; paid inference is forbidden")
        if response.status_code in {400, 401, 403, 404, 422}:
            raise PolicyViolation(
                f"OpenRouter rejected the governed request ({response.status_code}): {detail}"
            )
        raise ProviderFailure(f"OpenRouter request failed with HTTP {response.status_code}")

    def generate(
        self,
        *,
        prompt: str,
        mode: Mode = "free",
        transport: Transport | None = None,
        snapshot: CatalogSnapshot | None = None,
        fixed_model: str | None = None,
        max_output_tokens: int = 512,
        messages: list[dict[str, Any]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: dict[str, Any] | str | None = None,
        response_format: dict[str, Any] | None = None,
        task_type: str = "general",
    ) -> GatewayResult:
        if not prompt or len(prompt) > 32_000:
            raise PolicyViolation("prompt size is outside the bounded gateway contract")
        if max_output_tokens < 1 or max_output_tokens > 2048:
            raise PolicyViolation(
                "output token limit is outside the bounded gateway contract"
            )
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
                provider="mock",
                candidate_pool_hash=None,
                prompt_tokens=len(prompt.split()),
                completion_tokens=len(text.split()),
                reported_cost_usd=ZERO,
                latency_ms=0,
                retry_count=0,
            )
        requested_model, allowed, pool_hash = self._route(
            mode, snapshot, fixed_model
        )
        if transport is None:
            self._require_remote_ready()
        elif time.monotonic() < self._circuit_open_until:
            raise FreeCapacityUnavailable("free inference circuit breaker is open")
        payload = self._payload(
            prompt=prompt,
            requested_model=requested_model,
            mode=mode,
            allowed=allowed,
            max_output_tokens=max_output_tokens,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            response_format=response_format,
            stream=False,
        )
        started = time.monotonic()
        last_error: Exception | None = None
        for attempt in range(self.max_attempts):
            try:
                if transport is not None:
                    response_body = transport(payload)
                else:
                    with httpx.Client(timeout=self.timeout_seconds) as client:
                        response = client.post(
                            self.endpoint, headers=self._headers(), json=payload
                        )
                    if response.status_code >= 400:
                        self._raise_http(response)
                    response_body = response.json()
                return self._result(
                    response=response_body,
                    request_id=request_id,
                    mode=mode,
                    requested_model=requested_model,
                    allowed=allowed,
                    pool_hash=pool_hash,
                    started=started,
                    retry_count=attempt,
                )
            except PolicyViolation:
                self._open_circuit()
                raise
            except (RateLimited, ProviderFailure, httpx.HTTPError, ValueError, RuntimeError) as error:
                last_error = error
                if attempt + 1 < self.max_attempts:
                    time.sleep(
                        _retry_after_seconds(
                            getattr(error, "retry_after", None), attempt
                        )
                    )
        self._open_circuit()
        if isinstance(last_error, RateLimited):
            raise RateLimited(
                "free inference rate limit persisted after bounded retries"
            ) from last_error
        raise FreeCapacityUnavailable(
            "free inference unavailable after bounded attempts"
        ) from last_error

    def stream(
        self,
        *,
        prompt: str,
        on_token: TokenCallback,
        mode: Mode = "free",
        max_output_tokens: int = 768,
        messages: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        task_type: str = "rag",
    ) -> GatewayResult:
        if mode == "mock":
            raise PolicyViolation("runtime streaming never permits mock inference")
        if not prompt or len(prompt) > 32_000:
            raise PolicyViolation("prompt size is outside the bounded gateway contract")
        if max_output_tokens < 1 or max_output_tokens > 2048:
            raise PolicyViolation("output token limit is outside the bounded gateway contract")
        self._require_remote_ready()
        requested_model, allowed, pool_hash = self._route(mode, None, None)
        payload = self._payload(
            prompt=prompt,
            requested_model=requested_model,
            mode=mode,
            allowed=allowed,
            max_output_tokens=max_output_tokens,
            messages=messages,
            tools=None,
            tool_choice=None,
            response_format=response_format,
            stream=True,
        )
        request_id = str(uuid.uuid4())
        started = time.monotonic()
        last_error: Exception | None = None
        for attempt in range(self.max_attempts):
            emitted = False
            text_parts: list[str] = []
            final_chunk: dict[str, Any] = {}
            first_token_ms: int | None = None
            try:
                with httpx.Client(timeout=self.timeout_seconds) as client:
                    with client.stream(
                        "POST", self.endpoint, headers=self._headers(), json=payload
                    ) as response:
                        if response.status_code >= 400:
                            response.read()
                            self._raise_http(response)
                        for line in response.iter_lines():
                            if not line or line.startswith(":") or not line.startswith("data:"):
                                continue
                            data = line[5:].lstrip()
                            if data == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data)
                            except json.JSONDecodeError as error:
                                raise ProviderFailure("OpenRouter emitted malformed SSE JSON") from error
                            if chunk.get("error"):
                                raise ProviderFailure(
                                    str((chunk.get("error") or {}).get("message", "mid-stream provider failure"))
                                )
                            final_chunk.update(
                                {
                                    key: chunk[key]
                                    for key in ("id", "model", "provider", "usage")
                                    if key in chunk and chunk[key] is not None
                                }
                            )
                            if chunk.get("model"):
                                self._validate_response_identity(
                                    mode, str(chunk["model"]), allowed
                                )
                            choices = chunk.get("choices") or []
                            if choices:
                                choice = choices[0]
                                if choice.get("finish_reason") in {"error", "content_filter", "length"}:
                                    raise ProviderFailure(
                                        f"free provider ended with {choice.get('finish_reason')}"
                                    )
                                token = str((choice.get("delta") or {}).get("content") or "")
                                if token:
                                    if first_token_ms is None:
                                        first_token_ms = int((time.monotonic() - started) * 1000)
                                    emitted = True
                                    text_parts.append(token)
                                    on_token(token)
                return self._result(
                    response=final_chunk,
                    request_id=request_id,
                    mode=mode,
                    requested_model=requested_model,
                    allowed=allowed,
                    pool_hash=pool_hash,
                    started=started,
                    retry_count=attempt,
                    text="".join(text_parts),
                    time_to_first_token_ms=first_token_ms,
                    tool_calls=(),
                )
            except PolicyViolation:
                self._open_circuit()
                raise
            except (RateLimited, ProviderFailure, httpx.HTTPError) as error:
                last_error = error
                if emitted:
                    self._open_circuit()
                    raise FreeCapacityUnavailable(
                        "provider failed after streaming began; response was aborted"
                    ) from error
                if attempt + 1 < self.max_attempts:
                    time.sleep(
                        _retry_after_seconds(
                            getattr(error, "retry_after", None), attempt
                        )
                    )
        self._open_circuit()
        if isinstance(last_error, RateLimited):
            raise RateLimited(
                "free inference rate limit persisted after bounded retries"
            ) from last_error
        raise FreeCapacityUnavailable(
            "free streaming inference unavailable after bounded attempts"
        ) from last_error


_runtime_gateway: Any | None = None
_runtime_gateway_lock = threading.Lock()


def runtime_gateway() -> Any:
    """Return the shared provider-neutral production gateway."""

    global _runtime_gateway
    mode = os.getenv("INFERENCE_MODE", "gateway")
    if mode not in {"free", "gateway"}:
        raise PolicyViolation(
            "runtime INFERENCE_MODE must be 'free' or 'gateway'; mock is test-only and paid routes are forbidden"
        )
    with _runtime_gateway_lock:
        if _runtime_gateway is None:
            from .provider_gateway import ProviderNeutralGateway

            _runtime_gateway = ProviderNeutralGateway.from_environment()
        return _runtime_gateway
