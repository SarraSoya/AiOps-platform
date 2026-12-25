from __future__ import annotations

import json
import copy
import logging
import os
import random
import re
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

import httpx

from .model_gateway import (
    FreeCapacityUnavailable,
    GatewayResult,
    PolicyViolation,
    ProviderFailure,
    RateLimited,
    ToolCall,
    _tool_calls,
)
from .inference_env import load_inference_env


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Capabilities:
    text: bool = True
    streaming: bool = True
    structured_json: bool = True
    tools: bool = True
    structured_streaming: bool = False
    structured_tools: bool = True
    max_context_tokens: int = 32_000
    external: bool = True

    def supports(self, request: "InferenceRequest") -> bool:
        return (
            (not request.streaming or self.streaming)
            and (request.response_format is None or self.structured_json)
            and (not request.tools or self.tools)
            and not (request.tools and request.response_format and not self.structured_tools)
            and not (
                request.streaming
                and request.response_format is not None
                and not self.structured_streaming
            )
            and request.estimated_input_tokens <= self.max_context_tokens
        )


@dataclass(frozen=True)
class InferenceRequest:
    prompt: str
    messages: list[dict[str, Any]] | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: dict[str, Any] | str | None = None
    response_format: dict[str, Any] | None = None
    max_output_tokens: int = 512
    task_type: str = "general"
    streaming: bool = False
    privacy: str = "external_allowed"

    @property
    def estimated_input_tokens(self) -> int:
        return max(1, len(self.prompt) // 4)


@dataclass
class ProviderState:
    health: str = "unknown"
    circuit_open_until: datetime | None = None
    quota_exhausted_until: datetime | None = None
    remaining_requests: int | None = None
    remaining_tokens: int | None = None
    latency_ewma_ms: float | None = None
    consecutive_failures: int = 0
    last_error_code: str | None = None
    quota_reset_at: datetime | None = None

    def available(self, now: datetime) -> bool:
        return not (
            self.health == "disabled"
            or (self.health == "exhausted" and self.quota_exhausted_until is None)
            or (self.health == "unavailable" and self.circuit_open_until is None)
            or (self.circuit_open_until and self.circuit_open_until > now)
            or (self.quota_exhausted_until and self.quota_exhausted_until > now)
        )


class DurableStateStore:
    """Best-effort PostgreSQL state; routing still works during database outages."""

    def __init__(self) -> None:
        self._memory: dict[str, ProviderState] = {}
        self._lock = threading.Lock()

    def get(self, provider: str) -> ProviderState:
        with self._lock:
            cached = self._memory.get(provider)
        database_url = (
            None
            if os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true"
            else os.getenv("DATABASE_URL")
        )
        if not database_url:
            return cached or ProviderState()
        try:
            import psycopg
            from psycopg.rows import dict_row

            with psycopg.connect(database_url, row_factory=dict_row, connect_timeout=2) as connection:
                row = connection.execute(
                    "SELECT * FROM inference_provider_state WHERE provider=%s", (provider,)
                ).fetchone()
            if row:
                state = ProviderState(
                    health=row["health"],
                    circuit_open_until=row["circuit_open_until"],
                    quota_exhausted_until=row["quota_exhausted_until"],
                    remaining_requests=row["remaining_requests"],
                    remaining_tokens=row["remaining_tokens"],
                    latency_ewma_ms=float(row["latency_ewma_ms"]) if row["latency_ewma_ms"] is not None else None,
                    consecutive_failures=row["consecutive_failures"],
                    last_error_code=row["last_error_code"],
                    quota_reset_at=row["quota_reset_at"],
                )
                with self._lock:
                    self._memory[provider] = state
                return state
        except Exception as error:
            logger.warning("provider state read failed: %s", type(error).__name__)
        return cached or ProviderState()

    def put(self, provider: str, state: ProviderState, metadata: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._memory[provider] = state
        database_url = (
            None
            if os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true"
            else os.getenv("DATABASE_URL")
        )
        if not database_url:
            return
        try:
            import psycopg

            recorded_at = datetime.now(timezone.utc)

            with psycopg.connect(database_url, connect_timeout=2) as connection:
                connection.execute(
                    """
                    INSERT INTO inference_provider_state
                        (provider, health, circuit_open_until, quota_exhausted_until,
                         remaining_requests, remaining_tokens, latency_ewma_ms,
                         consecutive_failures, last_error_code, last_error_at,
                         last_success_at, quota_reset_at, metadata, updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,now())
                    ON CONFLICT (provider) DO UPDATE SET
                        health=EXCLUDED.health,
                        circuit_open_until=EXCLUDED.circuit_open_until,
                        quota_exhausted_until=EXCLUDED.quota_exhausted_until,
                        remaining_requests=EXCLUDED.remaining_requests,
                        remaining_tokens=EXCLUDED.remaining_tokens,
                        latency_ewma_ms=EXCLUDED.latency_ewma_ms,
                        consecutive_failures=EXCLUDED.consecutive_failures,
                        last_error_code=EXCLUDED.last_error_code,
                        last_error_at=COALESCE(EXCLUDED.last_error_at, inference_provider_state.last_error_at),
                        last_success_at=COALESCE(EXCLUDED.last_success_at, inference_provider_state.last_success_at),
                        quota_reset_at=EXCLUDED.quota_reset_at,
                        metadata=EXCLUDED.metadata,
                        updated_at=now()
                    """,
                    (
                        provider,
                        state.health,
                        state.circuit_open_until,
                        state.quota_exhausted_until,
                        state.remaining_requests,
                        state.remaining_tokens,
                        state.latency_ewma_ms,
                        state.consecutive_failures,
                        state.last_error_code,
                        recorded_at if state.last_error_code else None,
                        recorded_at if state.health == "healthy" else None,
                        state.quota_reset_at,
                        json.dumps(metadata or {}),
                    ),
                )
        except Exception as error:
            logger.warning("provider state write failed: %s", type(error).__name__)


class ProviderHTTPError(ProviderFailure):
    def __init__(
        self,
        message: str,
        *,
        code: str,
        retryable: bool,
        quota_exhausted: bool = False,
        retry_after: float | None = None,
        reset_at: datetime | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = code
        self.retryable = retryable
        self.quota_exhausted = quota_exhausted
        self.retry_after = retry_after
        self.reset_at = reset_at


@dataclass
class OpenAICompatibleProvider:
    name: str
    endpoint: str
    models_endpoint: str
    api_key: str | None = field(repr=False)
    model_candidates: tuple[str, ...]
    capabilities: Capabilities
    cost_policy: str
    enabled: bool = True
    extra_headers: dict[str, str] = field(default_factory=dict)
    max_concurrency: int = 2
    model_cache_seconds: int = 900

    def __post_init__(self) -> None:
        self._semaphore = threading.BoundedSemaphore(max(1, self.max_concurrency))
        self._models: tuple[str, ...] = ()
        self._models_at = 0.0

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def available_models(self, timeout: float) -> tuple[str, ...]:
        if self._models and time.monotonic() - self._models_at < self.model_cache_seconds:
            return self._models
        if not self.enabled or (self.capabilities.external and not self.api_key):
            return ()
        try:
            with httpx.Client(timeout=min(timeout, 10)) as client:
                response = client.get(self.models_endpoint, headers=self.headers())
            if response.status_code >= 400:
                return ()
            values = response.json().get("data") or []
            live = {str(item.get("id")) for item in values if item.get("id")}
            selected = tuple(model for model in self.model_candidates if model in live)
            if not selected and self.name == "openrouter" and "openrouter/free" in self.model_candidates:
                # openrouter/free is a router alias and is not guaranteed to appear in /models.
                selected = ("openrouter/free",)
            self._models, self._models_at = selected, time.monotonic()
            return selected
        except (httpx.HTTPError, ValueError):
            return self._models

    def choose_model(self, timeout: float, request: InferenceRequest | None = None) -> str:
        models = self.available_models(timeout)
        if self.name == "groq" and request and request.response_format:
            # Only these live catalog models are documented to support strict schemas.
            models = tuple(m for m in models if m in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"})
        if not models:
            raise FreeCapacityUnavailable(f"{self.name} has no validated compatible model")
        return models[0]

    def payload(self, request: InferenceRequest, model: str, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": request.messages or [{"role": "user", "content": request.prompt}],
            "max_tokens": request.max_output_tokens,
            "stream": stream,
        }
        if self.name == "openrouter":
            payload["usage"] = {"include": True}
            payload["provider"] = {
                "max_price": {"prompt": 0, "completion": 0, "request": 0},
                "require_parameters": True,
            }
        if request.tools:
            payload["tools"] = request.tools
            payload["tool_choice"] = request.tool_choice or "auto"
        if request.response_format:
            payload["response_format"] = copy.deepcopy(request.response_format)
            if self.name == "groq" and (payload["response_format"].get("json_schema") or {}).get("name") == "grounded_answer":
                # Only the RAG contract has a matching local uniqueness check.
                # Preserve arbitrary caller schemas rather than weaken them.
                citation_schema = payload["response_format"]["json_schema"]["schema"]["properties"]["citation_ids"]
                citation_schema.pop("uniqueItems", None)
        return payload

    @staticmethod
    def _header_int(headers: httpx.Headers, *names: str) -> int | None:
        for name in names:
            value = headers.get(name)
            if value is not None:
                try:
                    return max(0, int(float(value)))
                except ValueError:
                    continue
        return None

    def classify(self, response: httpx.Response) -> ProviderHTTPError:
        try:
            error = response.json().get("error") or {}
            detail = str(error.get("message") or response.text[:300])
            reason = str((error.get("metadata") or {}).get("reason") or "")
        except (ValueError, AttributeError):
            detail, reason = response.text[:300], ""
        retry_after = response.headers.get("retry-after")
        try:
            retry_seconds = float(retry_after) if retry_after else None
        except ValueError:
            retry_seconds = None
        daily = any(word in detail.lower() for word in ("daily", "per-day", "per day", "quota exhausted"))
        quota_exhausted = daily or (response.status_code == 402 and reason != "in_flight_budget_exhausted")
        reset_at = datetime.now(timezone.utc) + timedelta(seconds=retry_seconds or (86_400 if quota_exhausted else 0))
        if response.status_code == 429:
            return ProviderHTTPError(
                f"{self.name} rate limit: {detail}", code="rate_limited",
                retryable=not quota_exhausted, quota_exhausted=quota_exhausted,
                retry_after=retry_seconds, reset_at=reset_at if quota_exhausted else None,
            )
        if response.status_code == 402:
            return ProviderHTTPError(
                f"{self.name} quota or payment policy rejected the request",
                code="quota_exhausted", retryable=False, quota_exhausted=True,
                reset_at=reset_at,
            )
        if response.status_code in {408, 500, 502, 503, 504}:
            return ProviderHTTPError(
                f"{self.name} transient failure ({response.status_code})",
                code=f"http_{response.status_code}", retryable=True,
                retry_after=retry_seconds,
            )
        return ProviderHTTPError(
            f"{self.name} rejected the request ({response.status_code}): {detail}",
            code=f"http_{response.status_code}", retryable=False,
        )

    def settled_cost(self, body: dict[str, Any]) -> tuple[Decimal | None, str]:
        if self.cost_policy in {"local", "known_zero"}:
            return Decimal("0"), "known_zero"
        if self.cost_policy == "openrouter_zero":
            cost = (body.get("usage") or {}).get("cost")
            if cost is None or Decimal(str(cost)) != 0:
                raise PolicyViolation("OpenRouter did not prove exact-zero settled cost")
            return Decimal("0"), "known_zero"
        return None, "unknown"

    def generate(self, request: InferenceRequest, timeout: float) -> tuple[dict[str, Any], str, httpx.Headers]:
        model = self.choose_model(timeout, request)
        if not self._semaphore.acquire(timeout=timeout):
            raise ProviderHTTPError("provider concurrency limit reached", code="concurrency", retryable=True)
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(
                    self.endpoint, headers=self.headers(), json=self.payload(request, model, stream=False)
                )
            if response.status_code >= 400:
                raise self.classify(response)
            return response.json(), model, response.headers
        finally:
            self._semaphore.release()

    def stream(
        self,
        request: InferenceRequest,
        timeout: float,
        on_token: Callable[[str], None],
    ) -> tuple[dict[str, Any], str, int | None, httpx.Headers]:
        model = self.choose_model(timeout, request)
        if not self._semaphore.acquire(timeout=timeout):
            raise ProviderHTTPError("provider concurrency limit reached", code="concurrency", retryable=True)
        started = time.monotonic()
        first_token_ms: int | None = None
        final: dict[str, Any] = {}
        emitted = False
        text_parts: list[str] = []
        last_headers = httpx.Headers()
        try:
            with httpx.Client(timeout=timeout) as client:
                with client.stream(
                    "POST", self.endpoint, headers=self.headers(),
                    json=self.payload(request, model, stream=True),
                ) as response:
                    last_headers = response.headers
                    if response.status_code >= 400:
                        response.read()
                        raise self.classify(response)
                    for line in response.iter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        chunk = json.loads(data)
                        if self.name == "groq" and (chunk.get("x_groq") or {}).get("usage"):
                            final["usage"] = chunk["x_groq"]["usage"]
                        if chunk.get("error"):
                            raise ProviderHTTPError(
                                str((chunk.get("error") or {}).get("message", "stream failed")),
                                code="mid_stream", retryable=not emitted,
                            )
                        for key in ("id", "model", "provider", "usage"):
                            if chunk.get(key) is not None:
                                final[key] = chunk[key]
                        choices = chunk.get("choices") or []
                        if choices:
                            choice = choices[0]
                            if choice.get("finish_reason") in {"error", "content_filter", "length"}:
                                raise ProviderHTTPError(
                                    f"stream ended with {choice.get('finish_reason')}",
                                    code="incomplete_stream", retryable=not emitted,
                                )
                            token = str((choice.get("delta") or {}).get("content") or "")
                            if token:
                                if first_token_ms is None:
                                    first_token_ms = int((time.monotonic() - started) * 1000)
                                emitted = True
                                text_parts.append(token)
                                on_token(token)
            final["_text"] = "".join(text_parts)
            return final, model, first_token_ms, last_headers
        except ProviderHTTPError as error:
            if emitted:
                error.retryable = False
                error.response_started = True
            raise
        finally:
            self._semaphore.release()


class ProviderNeutralGateway:
    """Capability-, quota-, health-, privacy-, and cost-aware inference router."""

    def __init__(
        self,
        providers: list[OpenAICompatibleProvider],
        *,
        state_store: DurableStateStore | None = None,
        max_attempts_per_provider: int = 2,
        timeout_seconds: float = 45,
        circuit_failure_threshold: int = 3,
        circuit_cooldown_seconds: int = 60,
    ) -> None:
        self.providers = providers
        self.state_store = state_store or DurableStateStore()
        self.max_attempts_per_provider = min(max(max_attempts_per_provider, 1), 3)
        self.timeout_seconds = min(max(timeout_seconds, 5), 120)
        self.circuit_failure_threshold = max(1, circuit_failure_threshold)
        self.circuit_cooldown_seconds = max(5, circuit_cooldown_seconds)

    @classmethod
    def from_environment(cls) -> "ProviderNeutralGateway":
        load_inference_env()
        budget = Decimal(os.getenv("INFERENCE_EXTERNAL_BUDGET_USD", "0"))
        if budget != 0:
            raise PolicyViolation("external inference budget must remain exactly zero")
        groq_free = os.getenv("GROQ_FREE_TIER_CONFIRMED", "false").lower() == "true"
        groq_candidates = tuple(
            item.strip() for item in os.getenv(
                "GROQ_MODEL_CANDIDATES",
                "openai/gpt-oss-20b,openai/gpt-oss-120b",
            ).split(",") if item.strip()
        )
        providers = [
            OpenAICompatibleProvider(
                name="groq",
                endpoint="https://api.groq.com/openai/v1/chat/completions",
                models_endpoint="https://api.groq.com/openai/v1/models",
                api_key=os.getenv("GROQ_API_KEY"),
                model_candidates=groq_candidates,
                capabilities=Capabilities(structured_streaming=False, structured_tools=False, max_context_tokens=131_072),
                cost_policy="known_zero" if groq_free else "unknown_free_tier",
                enabled=groq_free and os.getenv("GROQ_ENABLED", "true").lower() == "true",
                max_concurrency=int(os.getenv("GROQ_MAX_CONCURRENCY", "2")),
            ),
            OpenAICompatibleProvider(
                name="openrouter",
                endpoint="https://openrouter.ai/api/v1/chat/completions",
                models_endpoint="https://openrouter.ai/api/v1/models",
                api_key=os.getenv("OPENROUTER_API_KEY"),
                model_candidates=("openrouter/free",),
                capabilities=Capabilities(structured_streaming=True, max_context_tokens=32_000),
                cost_policy="openrouter_zero",
                enabled=os.getenv("OPENROUTER_ENABLED", "true").lower() == "true",
                extra_headers={
                    "HTTP-Referer": os.getenv("OPENROUTER_SITE_URL", "https://agentops.local"),
                    "X-OpenRouter-Title": "AgentOps",
                },
                max_concurrency=int(os.getenv("OPENROUTER_MAX_CONCURRENCY", "2")),
            ),
            OpenAICompatibleProvider(
                name="local",
                endpoint=os.getenv("LOCAL_INFERENCE_URL", "http://local-inference:11434/v1/chat/completions"),
                models_endpoint=os.getenv("LOCAL_MODELS_URL", "http://local-inference:11434/v1/models"),
                api_key=os.getenv("LOCAL_INFERENCE_API_KEY"),
                model_candidates=tuple(
                    item.strip() for item in os.getenv("LOCAL_MODEL_CANDIDATES", "").split(",") if item.strip()
                ),
                capabilities=Capabilities(
                    structured_streaming=False,
                    max_context_tokens=int(os.getenv("LOCAL_CONTEXT_TOKENS", "8192")),
                    external=False,
                ),
                cost_policy="local",
                enabled=os.getenv("LOCAL_INFERENCE_ENABLED", "false").lower() == "true",
                max_concurrency=int(os.getenv("LOCAL_MAX_CONCURRENCY", "1")),
            ),
        ]
        if os.getenv("BEDROCK_ENABLED", "false").lower() == "true" and budget <= 0:
            raise PolicyViolation("Bedrock requires an explicitly approved nonzero inference budget")
        return cls(
            providers,
            max_attempts_per_provider=int(os.getenv("INFERENCE_MAX_ATTEMPTS", "2")),
            timeout_seconds=float(os.getenv("INFERENCE_TIMEOUT_SECONDS", "45")),
            circuit_cooldown_seconds=int(os.getenv("INFERENCE_CIRCUIT_COOLDOWN_SECONDS", "60")),
        )

    def _candidates(self, request: InferenceRequest) -> list[OpenAICompatibleProvider]:
        now = datetime.now(timezone.utc)
        candidates: list[tuple[tuple[int, float, int], OpenAICompatibleProvider]] = []
        priority = {"remediation": 0, "investigation": 0, "rag": 1, "general": 2}.get(request.task_type, 2)
        for index, provider in enumerate(self.providers):
            state = self.state_store.get(provider.name)
            if provider.capabilities.external and getattr(provider, "cost_policy", "known_zero") not in {"known_zero", "openrouter_zero"}:
                continue
            if not provider.enabled or not state.available(now) or not provider.capabilities.supports(request):
                continue
            if request.privacy == "local_only" and provider.capabilities.external:
                continue
            latency = state.latency_ewma_ms if state.latency_ewma_ms is not None else 1_000_000.0
            candidates.append(((priority, index, latency), provider))
        return [provider for _, provider in sorted(candidates, key=lambda item: item[0])]

    @staticmethod
    def _validate_request(request: InferenceRequest) -> None:
        if not request.prompt or len(request.prompt) > 128_000:
            raise PolicyViolation("prompt size is outside the bounded gateway contract")
        if request.max_output_tokens < 1 or request.max_output_tokens > 4096:
            raise PolicyViolation("output token budget is outside the bounded gateway contract")
        secret_patterns = (
            r"AKIA[0-9A-Z]{16}",
            r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
            r"(?i)(?:aws_secret_access_key|password|api_key)\s*[=:]\s*[^\s,]{12,}",
        )
        serialized = json.dumps({"prompt": request.prompt, "messages": request.messages, "tools": request.tools})
        if any(re.search(pattern, serialized) for pattern in secret_patterns):
            raise PolicyViolation("prompt appears to contain credentials and cannot be sent to inference")

    def _record_success(self, provider: OpenAICompatibleProvider, latency_ms: int, headers: httpx.Headers) -> None:
        previous = self.state_store.get(provider.name)
        ewma = latency_ms if previous.latency_ewma_ms is None else previous.latency_ewma_ms * 0.8 + latency_ms * 0.2
        remaining_requests = OpenAICompatibleProvider._header_int(
            headers, "x-ratelimit-remaining-requests", "x-ratelimit-remaining"
        )
        remaining_tokens = OpenAICompatibleProvider._header_int(headers, "x-ratelimit-remaining-tokens")
        resets = []
        for remaining, header in ((remaining_requests, "x-ratelimit-reset-requests"), (remaining_tokens, "x-ratelimit-reset-tokens")):
            if remaining != 0:
                continue
            raw = headers.get(header, "")
            parts = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h)", raw)
            seconds = sum(float(value) * {"ms": .001, "s": 1, "m": 60, "h": 3600}[unit] for value, unit in parts)
            resets.append(max(1, seconds or 60))
        reset_at = datetime.now(timezone.utc) + timedelta(seconds=max(resets)) if resets else None
        self.state_store.put(
            provider.name,
            ProviderState(
                health="exhausted" if resets else "healthy",
                quota_exhausted_until=reset_at,
                quota_reset_at=reset_at,
                remaining_requests=remaining_requests,
                remaining_tokens=remaining_tokens,
                latency_ewma_ms=ewma,
            ),
            {"validated_models": list(provider._models)},
        )

    def _record_failure(self, provider: OpenAICompatibleProvider, error: Exception) -> None:
        previous = self.state_store.get(provider.name)
        failures = previous.consecutive_failures + 1
        quota = isinstance(error, ProviderHTTPError) and error.quota_exhausted
        reset_at = error.reset_at if isinstance(error, ProviderHTTPError) else None
        circuit = None
        health = "degraded"
        if quota:
            health = "exhausted"
        elif isinstance(error, ProviderHTTPError) and error.error_code == "rate_limited":
            health = "unavailable"
            circuit = datetime.now(timezone.utc) + timedelta(seconds=max(1, error.retry_after or 60))
        elif failures >= self.circuit_failure_threshold:
            health = "unavailable"
            circuit = datetime.now(timezone.utc) + timedelta(seconds=self.circuit_cooldown_seconds)
        self.state_store.put(
            provider.name,
            ProviderState(
                health=health,
                circuit_open_until=circuit,
                quota_exhausted_until=reset_at if quota else None,
                remaining_requests=0 if quota else previous.remaining_requests,
                remaining_tokens=previous.remaining_tokens,
                latency_ewma_ms=previous.latency_ewma_ms,
                consecutive_failures=failures,
                last_error_code=getattr(error, "error_code", type(error).__name__),
                quota_reset_at=reset_at,
            ),
        )

    @staticmethod
    def _validate_result_body(body: dict[str, Any]) -> tuple[str, tuple[ToolCall, ...], int, int, str]:
        choices = body.get("choices") or []
        if not choices:
            raise ProviderFailure("provider returned no completion")
        choice = choices[0]
        if choice.get("finish_reason") in {"error", "content_filter", "length"}:
            raise ProviderFailure(f"provider ended with {choice.get('finish_reason')}")
        message = choice.get("message") or {}
        text = str(message.get("content") or "")
        tool_calls = _tool_calls(message)
        if not text and not tool_calls:
            raise ProviderFailure("provider returned an empty completion")
        usage = body.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        if prompt_tokens <= 0 or completion_tokens <= 0:
            raise ProviderFailure("provider omitted final token accounting")
        actual_model = str(body.get("model") or "")
        if not actual_model:
            raise ProviderFailure("provider omitted actual model identity")
        return text, tool_calls, prompt_tokens, completion_tokens, actual_model

    def generate(
        self,
        *,
        prompt: str,
        mode: str = "free",
        messages: list[dict[str, Any]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: dict[str, Any] | str | None = None,
        response_format: dict[str, Any] | None = None,
        max_output_tokens: int = 512,
        task_type: str = "general",
        **_: Any,
    ) -> GatewayResult:
        if mode not in {"free", "gateway"}:
            raise PolicyViolation("only zero-budget inference is allowed")
        request = InferenceRequest(
            prompt=prompt, messages=messages, tools=tools, tool_choice=tool_choice,
            response_format=response_format, max_output_tokens=max_output_tokens,
            task_type=task_type,
        )
        self._validate_request(request)
        fallback: list[str] = []
        for provider in self._candidates(request):
            for attempt in range(self.max_attempts_per_provider):
                started = time.monotonic()
                try:
                    body, requested_model, headers = provider.generate(request, self.timeout_seconds)
                    text, tool_calls, prompt_tokens, completion_tokens, actual_model = self._validate_result_body(body)
                    latency_ms = int((time.monotonic() - started) * 1000)
                    cost, cost_status = provider.settled_cost(body)
                    if provider.name == "openrouter" and not actual_model.endswith(":free"):
                        raise PolicyViolation("OpenRouter selected a model without an explicit free variant")
                    self._record_success(provider, latency_ms, headers)
                    actual_provider = str(body.get("provider") or provider.name)
                    return GatewayResult(
                        text=text, request_id=str(uuid.uuid4()), requested_mode="free",
                        requested_model=requested_model, actual_model=actual_model,
                        provider=actual_provider, candidate_pool_hash=None,
                        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                        reported_cost_usd=cost, latency_ms=latency_ms,
                        retry_count=attempt, generation_id=str(body.get("id") or "") or None,
                        tool_calls=tool_calls, cost_status=cost_status,
                        fallback_reason="; ".join(fallback) or None, task_type=task_type,
                    )
                except (ProviderHTTPError, httpx.HTTPError, ValueError, ProviderFailure) as error:
                    self._record_failure(provider, error)
                    retryable = getattr(error, "retryable", isinstance(error, httpx.HTTPError))
                    if not retryable or attempt + 1 >= self.max_attempts_per_provider:
                        fallback.append(f"{provider.name}: {getattr(error, 'error_code', type(error).__name__)}")
                        break
                    delay = min(float(getattr(error, "retry_after", 0) or 0.25 * (2**attempt)), 5.0)
                    time.sleep(delay + random.uniform(0, min(delay * 0.2, 0.25)))
        raise FreeCapacityUnavailable(
            "no compatible inference provider is currently available"
            + (f" ({'; '.join(fallback)})" if fallback else "")
        )

    def stream(
        self,
        *,
        prompt: str,
        on_token: Callable[[str], None],
        mode: str = "free",
        messages: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        max_output_tokens: int = 768,
        task_type: str = "rag",
        **_: Any,
    ) -> GatewayResult:
        if mode not in {"free", "gateway"}:
            raise PolicyViolation("only zero-budget inference is allowed")
        request = InferenceRequest(
            prompt=prompt, messages=messages, response_format=response_format,
            max_output_tokens=max_output_tokens, task_type=task_type, streaming=True,
        )
        self._validate_request(request)
        fallback: list[str] = []
        # Groq schemas are non-streaming. Buffer their complete response and feed
        # the existing RAG parser once; never downgrade its grounding contract.
        routing_request = replace(request, streaming=False) if response_format else request
        for provider in self._candidates(routing_request):
            for attempt in range(self.max_attempts_per_provider):
                started = time.monotonic()
                try:
                    buffered = bool(response_format and not provider.capabilities.structured_streaming)
                    if buffered:
                        body, requested_model, headers = provider.generate(routing_request, self.timeout_seconds)
                        body["_text"] = self._validate_result_body(body)[0]
                        first_token_ms = int((time.monotonic() - started) * 1000)
                    else:
                        body, requested_model, first_token_ms, headers = provider.stream(
                            request, self.timeout_seconds, on_token
                        )
                    text = str(body.pop("_text", ""))
                    usage = body.get("usage") or {}
                    prompt_tokens = int(usage.get("prompt_tokens") or 0)
                    completion_tokens = int(usage.get("completion_tokens") or 0)
                    actual_model = str(body.get("model") or requested_model)
                    if not text or prompt_tokens <= 0 or completion_tokens <= 0:
                        raise ProviderFailure("stream ended without final text or token accounting")
                    latency_ms = int((time.monotonic() - started) * 1000)
                    cost, cost_status = provider.settled_cost(body)
                    if provider.name == "openrouter" and not actual_model.endswith(":free"):
                        raise PolicyViolation("OpenRouter selected a model without an explicit free variant")
                    self._record_success(provider, latency_ms, headers)
                    actual_provider = str(body.get("provider") or provider.name)
                    if buffered:
                        on_token(text)
                    return GatewayResult(
                        text=text, request_id=str(uuid.uuid4()), requested_mode="free",
                        requested_model=requested_model, actual_model=actual_model,
                        provider=actual_provider, candidate_pool_hash=None,
                        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                        reported_cost_usd=cost, latency_ms=latency_ms,
                        retry_count=attempt, generation_id=str(body.get("id") or "") or None,
                        time_to_first_token_ms=first_token_ms, cost_status=cost_status,
                        fallback_reason="; ".join(fallback) or None, task_type=task_type,
                    )
                except (ProviderHTTPError, httpx.HTTPError, ValueError, ProviderFailure) as error:
                    self._record_failure(provider, error)
                    if getattr(error, "response_started", False):
                        raise FreeCapacityUnavailable(
                            "provider failed after streaming began; provisional response was invalidated"
                        ) from error
                    retryable = getattr(error, "retryable", isinstance(error, httpx.HTTPError))
                    if not retryable or attempt + 1 >= self.max_attempts_per_provider:
                        fallback.append(f"{provider.name}: {getattr(error, 'error_code', type(error).__name__)}")
                        break
                    delay = min(float(getattr(error, "retry_after", 0) or 0.25 * (2**attempt)), 5.0)
                    time.sleep(delay + random.uniform(0, min(delay * 0.2, 0.25)))
        raise FreeCapacityUnavailable(
            "no compatible streaming provider is currently available"
            + (f" ({'; '.join(fallback)})" if fallback else "")
        )

    def status(self) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        result = []
        for provider in self.providers:
            state = self.state_store.get(provider.name)
            result.append({
                "provider": provider.name,
                "enabled": provider.enabled,
                "configured": bool(provider.api_key) or not provider.capabilities.external,
                "health": state.health,
                "available": provider.enabled and state.available(now),
                "models": list(provider._models),
                "remaining_requests": state.remaining_requests,
                "remaining_tokens": state.remaining_tokens,
                "quota_reset_at": state.quota_reset_at.isoformat() if state.quota_reset_at else None,
                "latency_ewma_ms": state.latency_ewma_ms,
                "cost_policy": provider.cost_policy,
            })
        bedrock_enabled = os.getenv("BEDROCK_ENABLED", "false").lower() == "true"
        result.append({
            "provider": "bedrock", "enabled": bedrock_enabled,
            "configured": bedrock_enabled, "health": "disabled" if not bedrock_enabled else "unknown",
            "available": False, "models": [], "cost_policy": "paid_disabled_by_default",
        })
        return result
