from __future__ import annotations

import math
import time
import unittest
import uuid
import os
import tempfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from agentops.db import chunk_text
from agentops.embeddings import DIMENSIONS, embed
from agentops.grounding import (
    GroundedAnswer,
    GroundingError,
    StructuredAnswerDelta,
    parse_grounded_answer,
    parse_structured_grounded_answer,
    validate_grounded_answer,
)
from agentops.model_gateway import (
    FreeCapacityUnavailable,
    GatewayResult,
    ModelGateway,
    PolicyViolation,
    ToolCall,
    ZeroCostLedger,
    validate_catalog,
)
from agentops.provider_gateway import (
    Capabilities,
    DurableStateStore,
    ProviderHTTPError,
    ProviderNeutralGateway,
)
from agentops.observability import (
    InvalidSignal,
    METRIC_CONTRACT,
    BaselineWindow,
    metric_datum,
    normalize_alarm_event,
    normalize_signal_events,
)
from agentops.policy import Action, PolicyContext, Risk, approval_is_valid, authorize, classify
from agentops.telemetry import Telemetry, sanitize
from agentops.workflow import build_workflow
from agentops.workflow_repository import memory_quality, recovery_summary
from agentops.kube_executor import KubernetesHealthVerifier, KubernetesPodRecreator
from agentops.investigation_tools import InvestigationToolRegistry, MemoryEvidenceWriter
from agentops.chaos import (
    ChaosManifest,
    prepare_scenario,
    scenario_catalog,
    sign_manifest,
    validate_blast_radius,
    verify_manifest,
)
from agentops.benchmark import CONFIGURATIONS, load_suite, run_scenario
from agentops.r1_acceptance import main as live_r1_acceptance
from pathlib import Path
import httpx
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command


class EmbeddingTests(unittest.TestCase):
    def test_embedding_is_deterministic_and_normalized(self) -> None:
        first = embed("AgentOps retrieves grounded evidence")
        second = embed("AgentOps retrieves grounded evidence")
        self.assertEqual(first, second)
        self.assertEqual(len(first), DIMENSIONS)
        self.assertAlmostEqual(math.sqrt(sum(value * value for value in first)), 1.0)

    def test_chunks_overlap_without_empty_values(self) -> None:
        chunks = chunk_text("word " * 600, target_chars=200, overlap_chars=20)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all(chunk.strip() for chunk in chunks))


class GroundingTests(unittest.TestCase):
    def test_unknown_citation_is_rejected(self) -> None:
        with self.assertRaises(GroundingError):
            validate_grounded_answer(
                GroundedAnswer("unsupported", ("missing",)), {"known"}
            )

    def test_supplied_citation_is_accepted(self) -> None:
        value = GroundedAnswer("supported", ("known",))
        self.assertEqual(validate_grounded_answer(value, {"known"}), value)

    def test_runtime_answer_requires_inline_retrieved_citations(self) -> None:
        chunks = [{"id": "known"}]
        parsed = parse_grounded_answer("Supported fact [chunk:known]", chunks)
        self.assertEqual(parsed.citation_ids, ("known",))
        with self.assertRaises(GroundingError):
            parse_grounded_answer("Unsupported fact [chunk:invented]", chunks)

    def test_structured_answer_streams_prose_and_validates_declared_citations(self) -> None:
        decoder = StructuredAnswerDelta()
        fragments = ['{"answer":"Supported ', 'fact [chunk:known]","citation_ids":["known"]}']
        self.assertEqual("".join(decoder.feed(item) for item in fragments), "Supported fact [chunk:known]")
        parsed = parse_structured_grounded_answer(decoder.raw, [{"id": "known"}])
        self.assertEqual(parsed.citation_ids, ("known",))


class ModelGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.models = [
            {
                "id": "example/capable:free",
                "pricing": {"prompt": "0", "completion": "0.0", "request": 0},
                "supported_parameters": ["tools", "max_tokens"],
            },
            {
                "id": "example/paid",
                "pricing": {"prompt": "0.1", "completion": "0", "request": "0"},
                "supported_parameters": ["tools"],
            },
        ]

    def test_catalog_keeps_only_exact_capable_zero_variants(self) -> None:
        snapshot = validate_catalog(self.models)
        self.assertEqual(snapshot.model_ids, ("example/capable:free",))

    def test_unknown_or_nonzero_cost_fails_closed(self) -> None:
        ledger = ZeroCostLedger()
        with self.assertRaises(PolicyViolation):
            ledger.record("paid", "0.000001")
        with self.assertRaises(PolicyViolation):
            ledger.record("unknown", "unknown")
        self.assertEqual(ledger.total, 0)


class _StubProvider:
    def __init__(self, name, outcome, *, capabilities=None):
        self.name = name
        self.outcome = outcome
        self.capabilities = capabilities or Capabilities()
        self.enabled = True
        self.api_key = "configured"
        self._models = (f"{name}/model",)
        self.cost_policy = "known_zero"

    def generate(self, request, timeout):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome, f"{self.name}/model", httpx.Headers()

    def settled_cost(self, body):
        return Decimal("0"), "known_zero"


class ProviderNeutralGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.models = [
            {
                "id": "example/capable:free",
                "pricing": {"prompt": "0", "completion": "0", "request": "0"},
                "supported_parameters": ["tools", "max_tokens"],
            },
            {
                "id": "example/paid",
                "pricing": {"prompt": "0.1", "completion": "0", "request": "0"},
                "supported_parameters": ["tools"],
            },
        ]

    @staticmethod
    def body(model="fallback/model"):
        return {
            "id": "generation-1",
            "model": model,
            "choices": [{"finish_reason": "stop", "message": {"content": "grounded result"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3},
        }

    def test_provider_failover_records_reason(self) -> None:
        primary = _StubProvider(
            "primary",
            ProviderHTTPError("unavailable", code="daily_quota", retryable=False, quota_exhausted=True),
        )
        fallback = _StubProvider("fallback", self.body())
        gateway = ProviderNeutralGateway([primary, fallback], state_store=DurableStateStore())
        result = gateway.generate(prompt="bounded request")
        self.assertEqual(result.provider, "fallback")
        self.assertIn("primary: daily_quota", result.fallback_reason)

    def test_daily_quota_exhaustion_is_durable_and_excluded(self) -> None:
        reset = datetime.now(timezone.utc) + timedelta(hours=8)
        primary = _StubProvider(
            "primary",
            ProviderHTTPError(
                "daily exhausted", code="daily_quota", retryable=False,
                quota_exhausted=True, reset_at=reset,
            ),
        )
        fallback = _StubProvider("fallback", self.body())
        store = DurableStateStore()
        gateway = ProviderNeutralGateway([primary, fallback], state_store=store)
        gateway.generate(prompt="first request")
        self.assertEqual(store.get("primary").health, "exhausted")
        primary.outcome = self.body("primary/model")
        self.assertEqual(gateway.generate(prompt="second request").provider, "fallback")

    def test_complete_provider_unavailability_is_explicit(self) -> None:
        provider = _StubProvider(
            "only",
            ProviderHTTPError("offline", code="offline", retryable=False),
        )
        gateway = ProviderNeutralGateway([provider], state_store=DurableStateStore())
        with self.assertRaises(FreeCapacityUnavailable):
            gateway.generate(prompt="must not fabricate")

    def test_credentials_are_rejected_before_routing(self) -> None:
        gateway = ProviderNeutralGateway(
            [_StubProvider("available", self.body("available/model"))],
            state_store=DurableStateStore(),
        )
        with self.assertRaises(PolicyViolation):
            gateway.generate(prompt="aws_secret_access_key=abcdefghijklmnopqrstuv")


class ModelGatewayRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.models = [
            {
                "id": "example/capable:free",
                "pricing": {"prompt": "0", "completion": "0", "request": "0"},
                "supported_parameters": ["tools", "max_tokens"],
            },
            {
                "id": "example/paid",
                "pricing": {"prompt": "0.1", "completion": "0", "request": "0"},
                "supported_parameters": ["tools"],
            },
        ]

    def test_auto_free_rejects_model_outside_allowlist(self) -> None:
        snapshot = validate_catalog(self.models)
        gateway = ModelGateway()
        response = {
            "model": "example/paid",
            "usage": {"cost": 0},
            "choices": [{"message": {"content": "unsafe"}}],
        }
        with self.assertRaises(PolicyViolation):
            gateway.generate(
                prompt="Summarize evidence",
                mode="auto_free",
                snapshot=snapshot,
                transport=lambda _: response,
            )

    def test_stale_catalog_fails_before_network(self) -> None:
        snapshot = validate_catalog(self.models, captured_at=time.time() - 7200)
        called = False

        def transport(_: dict) -> dict:
            nonlocal called
            called = True
            return {}

        with self.assertRaises(PolicyViolation):
            ModelGateway(max_catalog_age_seconds=60).generate(
                prompt="Summarize evidence",
                mode="auto_free",
                snapshot=snapshot,
                transport=transport,
            )
        self.assertFalse(called)

    def test_rate_limit_is_bounded_and_opens_circuit(self) -> None:
        snapshot = validate_catalog(self.models)
        attempts = 0

        def unavailable(_: dict) -> dict:
            nonlocal attempts
            attempts += 1
            raise RuntimeError("429")

        gateway = ModelGateway(max_attempts=2)
        with self.assertRaises(FreeCapacityUnavailable):
            gateway.generate(
                prompt="Summarize evidence",
                mode="fixed_free",
                fixed_model="example/capable:free",
                snapshot=snapshot,
                transport=unavailable,
            )
        self.assertEqual(attempts, 2)
        with self.assertRaises(FreeCapacityUnavailable):
            gateway.generate(
                prompt="Summarize evidence",
                mode="fixed_free",
                fixed_model="example/capable:free",
                snapshot=snapshot,
                transport=unavailable,
            )
        self.assertEqual(attempts, 2)

    def test_mock_replay_is_deterministic_and_zero_cost(self) -> None:
        gateway = ModelGateway()
        first = gateway.generate(prompt="same evidence", mode="mock")
        second = gateway.generate(prompt="same evidence", mode="mock")
        self.assertEqual(first.text, second.text)
        self.assertEqual(gateway.ledger.total, 0)

    def test_free_router_enforces_zero_price_and_real_tool_call(self) -> None:
        captured: dict = {}

        def transport(payload: dict) -> dict:
            captured.update(payload)
            return {
                "id": "gen-free",
                "model": "example/capable:free",
                "provider": "ExampleProvider",
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "cost": 0},
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": None,
                        "tool_calls": [{
                            "id": "call-1",
                            "type": "function",
                            "function": {"name": "submit", "arguments": '{"value":"ok"}'},
                        }],
                    },
                }],
            }

        result = ModelGateway().generate(
            prompt="use the tool",
            mode="free",
            transport=transport,
            tools=[{"type": "function", "function": {"name": "submit", "parameters": {"type": "object"}}}],
            tool_choice={"type": "function", "function": {"name": "submit"}},
            response_format={"type": "json_schema", "json_schema": {"name": "result", "strict": True, "schema": {"type": "object"}}},
        )
        self.assertEqual(captured["model"], "openrouter/free")
        self.assertEqual(captured["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        self.assertTrue(captured["provider"]["require_parameters"])
        self.assertEqual(result.actual_model, "example/capable:free")
        self.assertEqual(result.provider, "ExampleProvider")
        self.assertEqual(result.tool_calls[0].arguments, {"value": "ok"})

    def test_free_router_rejects_paid_model_even_when_cost_claims_zero(self) -> None:
        with self.assertRaises(PolicyViolation):
            ModelGateway().generate(
                prompt="never paid",
                mode="free",
                transport=lambda _: {
                    "model": "example/paid",
                    "provider": "bad",
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0},
                    "choices": [{"finish_reason": "stop", "message": {"content": "no"}}],
                },
            )

    def test_runtime_without_key_fails_instead_of_using_mock(self) -> None:
        with self.assertRaises(FreeCapacityUnavailable):
            ModelGateway(api_key=None).generate(prompt="real only", mode="free")


class ObservabilityTests(unittest.TestCase):
    def test_metric_contract_has_exactly_ten_fixed_series(self) -> None:
        self.assertEqual(len(METRIC_CONTRACT), 10)
        for name in METRIC_CONTRACT:
            datum = metric_datum(name, 1)
            self.assertEqual(len(datum["Dimensions"]), 3)
        with self.assertRaises(ValueError):
            metric_datum("DynamicPerPodMetric", 1)

    def test_contaminated_windows_never_update_baseline(self) -> None:
        self.assertTrue(BaselineWindow().eligible)
        self.assertFalse(BaselineWindow(chaos_active=True).eligible)
        self.assertFalse(BaselineWindow(maintenance_active=True).eligible)
        self.assertFalse(BaselineWindow(incident_open=True).eligible)
        self.assertFalse(BaselineWindow(complete=False).eligible)

    def test_alarm_normalization_is_idempotent_and_order_independent(self) -> None:
        first = {
            "id": "evt-1", "source": "aws.cloudwatch", "time": "2026-12-18T10:00:00Z",
            "detail": {"alarmName": "api-errors", "component": "rag-api", "state": {"value": "ALARM"}},
        }
        second = {
            "detail": {"state": {"value": "ALARM"}, "component": "rag-api", "alarmName": "api-errors"},
            "time": "2026-12-18T10:00:00Z", "source": "aws.cloudwatch", "id": "evt-1",
        }
        self.assertEqual(normalize_alarm_event(first), normalize_alarm_event(second))

    def test_cloudwatch_component_comes_from_metric_dimensions(self) -> None:
        event = {
            "id": "cw-1", "source": "aws.cloudwatch", "detail-type": "CloudWatch Alarm State Change",
            "time": "2026-12-18T10:00:00Z",
            "detail": {
                "alarmName": "request-errors", "state": {"value": "ALARM", "timestamp": "2026-12-18T10:00:01Z"},
                "configuration": {"metrics": [{"metricStat": {"metric": {"dimensions": {"Component": "checkout", "Namespace": "shop", "ClusterName": "staging"}}}}]},
            },
        }
        normalized = normalize_alarm_event(event)
        self.assertEqual(normalized["component"], "checkout")
        self.assertEqual(normalized["severity"], "warning")
        self.assertEqual(normalized["resource_identity"]["namespace"], "shop")

    def test_alertmanager_preserves_severity_and_resolved_state(self) -> None:
        event = {
            "id": "am-delivery-1", "status": "resolved",
            "alerts": [{
                "status": "resolved", "fingerprint": "abc",
                "labels": {"alertname": "HighErrorRate", "service": "checkout", "severity": "critical", "namespace": "shop"},
                "startsAt": "2026-12-18T09:55:00Z", "endsAt": "2026-12-18T10:05:00Z",
            }],
        }
        normalized = normalize_signal_events(event)[0]
        self.assertEqual(normalized["source"], "alertmanager")
        self.assertEqual(normalized["state"], "RESOLVED")
        self.assertEqual(normalized["severity"], "critical")

    def test_kubernetes_event_uses_object_uid_and_source_timestamp(self) -> None:
        event = {
            "apiVersion": "events.k8s.io/v1", "kind": "Event", "reason": "BackOff", "type": "Warning",
            "eventTime": "2026-12-18T10:05:00Z",
            "metadata": {"uid": "event-uid", "namespace": "shop", "labels": {"app": "checkout"}},
            "regarding": {"uid": "pod-uid", "name": "checkout-123", "namespace": "shop", "kind": "Pod"},
        }
        normalized = normalize_alarm_event(event)
        self.assertEqual(normalized["component"], "checkout")
        self.assertEqual(normalized["resource_identity"]["resource_uid"], "pod-uid")
        self.assertEqual(normalized["observed_at"], "2026-12-18T10:05:00+00:00")

    def test_invalid_envelopes_are_rejected_instead_of_becoming_epoch_critical(self) -> None:
        with self.assertRaises(InvalidSignal):
            normalize_alarm_event({"detail": {"alarmName": "missing-everything"}})


class DecisionProvenanceTests(unittest.TestCase):
    def test_redaction_and_bounds_precede_optional_export(self) -> None:
        cleaned = sanitize({"api_key": "secret", "nested": {"password": "value"}, "text": "x" * 3000})
        self.assertEqual(cleaned["api_key"], "[REDACTED]")
        self.assertEqual(cleaned["nested"]["password"], "[REDACTED]")
        self.assertEqual(len(cleaned["text"]), 2048)
        self.assertFalse(Telemetry().enabled)


class VerifiedMemoryTests(unittest.TestCase):
    def test_quality_score_is_derived_from_recovery_evidence(self) -> None:
        real_score, real_parts = memory_quality(
            {"supporting_evidence": ["pod-ready", "deployment-ready"], "confidence": "high"},
            {"status": "completed", "execution_mode": "kubernetes"},
            {"resolved": True, "healthy_windows": 3, "verification_mode": "kubernetes"},
        )
        simulated_score, _ = memory_quality(
            {"supporting_evidence": ["pod-ready"], "confidence": "medium"},
            {"status": "completed", "execution_mode": "simulated"},
            {"resolved": True, "healthy_windows": 3, "verification_mode": "simulated"},
        )
        self.assertEqual(real_score, 0.9)
        self.assertEqual(real_parts["execution_provenance"], 0.15)
        self.assertLess(simulated_score, real_score)
        self.assertNotEqual(real_score, 1.0)

    def test_recovery_summary_names_cause_action_target_and_verification(self) -> None:
        summary = recovery_summary(
            root_cause="readiness probe regression",
            action_type="recreate_pod",
            workload="rag-api",
            execution_mode="kubernetes",
            verification={"resolved": True, "healthy_windows": 3},
            recovery_duration_ms=12500,
        )
        self.assertIn("Root cause: readiness probe regression", summary)
        self.assertIn("Recovered rag-api by recreate pod", summary)
        self.assertIn("Kubernetes API", summary)
        self.assertIn("3 healthy verification windows", summary)
        self.assertIn("12.5 seconds", summary)


class PolicyTests(unittest.TestCase):
    def test_r1_is_bounded_and_r3_is_forbidden(self) -> None:
        action = Action("recreate_pod", "target-app", "rag-api", {})
        safe = PolicyContext(
            unhealthy=True, stateless=True, pdb_satisfied=True,
            namespace_opted_in=True, owner_uid_verified=True,
            chaos_active=False, maintenance_active=False, cooldown_active=False,
            action_budget_available=True,
        )
        decision = authorize(action, safe)
        self.assertEqual(decision.risk, Risk.R1)
        self.assertTrue(decision.allowed)
        blocked = authorize(action, PolicyContext(**{**safe.__dict__, "chaos_active": True}))
        self.assertFalse(blocked.allowed)
        forbidden = Action("delete_database", "target-app", "rag-api", {})
        self.assertEqual(classify(forbidden), Risk.R3)
        self.assertFalse(authorize(forbidden, safe).allowed)

    def test_unknown_checks_and_unsupported_r2_fail_closed(self) -> None:
        recreate = Action("recreate_pod", "target-app", "rag-api", {})
        self.assertFalse(authorize(recreate, PolicyContext()).allowed)
        unsupported = Action("rollback_deployment", "target-app", "rag-api", {})
        decision = authorize(unsupported, PolicyContext())
        self.assertEqual(decision.risk, Risk.R3)
        self.assertFalse(decision.allowed)
        self.assertFalse(decision.requires_approval)

    def test_approval_binds_exact_hash_and_expiry(self) -> None:
        action = Action("scale_workload", "target-app", "rag-api", {"replicas": 2})
        approval = {
            "approved": True,
            "action_hash": action.action_hash,
            "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        }
        self.assertTrue(approval_is_valid(approval, action))
        self.assertFalse(approval_is_valid({**approval, "action_hash": "0" * 64}, action))


class LangGraphWorkflowTests(unittest.TestCase):
    def initial(self, **updates):
        value = {
            "incident_id": str(uuid.uuid4()),
            "component": "rag-api",
            "evidence": [
                {"id": "pod-ready", "direct": True, "supports": True, "unhealthy": True, "cause": "pod readiness failure"}
            ],
            "memories": [],
            "verification": {"healthy_windows": 3},
            "budget": {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
            "executed_action_ids": [],
            "safety_context": {
                "unhealthy": True, "stateless": True, "pdb_satisfied": True,
                "namespace_opted_in": True, "owner_uid_verified": True,
                "chaos_active": False, "maintenance_active": False,
                "cooldown_active": False, "action_budget_available": True,
            },
        }
        value.update(updates)
        return value

    def test_two_specialized_agents_resolve_r1_with_shared_budget(self) -> None:
        calls: list[str] = []
        graph = build_workflow(inference_mode="mock", executor=lambda action: calls.append(action.action_hash) or {"status": "completed", "action_hash": action.action_hash})
        result = graph.invoke(self.initial(), {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 24})
        self.assertEqual(result["workflow_state"], "RESOLVED")
        self.assertEqual(result["budget"]["llm_calls"], 2)
        self.assertTrue(result["memory_published"])
        self.assertEqual(len(calls), 1)

    def test_insufficient_evidence_is_inconclusive(self) -> None:
        graph = build_workflow(inference_mode="mock")
        result = graph.invoke(self.initial(evidence=[]), {"configurable": {"thread_id": str(uuid.uuid4())}})
        self.assertEqual(result["workflow_state"], "INCONCLUSIVE")
        self.assertNotIn("execution", result)

    def test_r3_never_executes(self) -> None:
        calls: list[str] = []
        graph = build_workflow(inference_mode="mock", executor=lambda action: calls.append(action.action_hash) or {})
        result = graph.invoke(self.initial(requested_action_type="delete_database"), {"configurable": {"thread_id": str(uuid.uuid4())}})
        self.assertEqual(result["workflow_state"], "ESCALATED")
        self.assertEqual(calls, [])

    def test_unsupported_r2_is_hidden_and_never_interrupts_or_executes(self) -> None:
        saver = InMemorySaver()
        calls: list[str] = []
        config = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 24}
        graph = build_workflow(checkpointer=saver, inference_mode="mock", executor=lambda action: calls.append(action.action_hash) or {"status": "completed"})
        result = graph.invoke(self.initial(requested_action_type="scale_workload"), config)
        self.assertNotIn("__interrupt__", result)
        self.assertEqual(result["workflow_state"], "ESCALATED")
        self.assertEqual(calls, [])

    def test_single_agent_baseline_remains_comparable(self) -> None:
        result = build_workflow(mode="single_agent", inference_mode="mock").invoke(
            self.initial(), {"configurable": {"thread_id": str(uuid.uuid4())}}
        )
        self.assertEqual(result["workflow_state"], "RESOLVED")
        self.assertEqual(result["budget"]["llm_calls"], 1)

    def test_real_agent_tools_are_scoped_to_incident_evidence_and_workload(self) -> None:
        captured: list[dict] = []
        investigation_calls = 0

        class CapturingGateway:
            def generate(self, **kwargs):
                nonlocal investigation_calls
                captured.append(kwargs)
                task = kwargs["task_type"]
                if task == "investigation":
                    investigation_calls += 1
                    if investigation_calls == 1:
                        name = "query_service_sli"
                        arguments = {"sli": "error_ratio", "lookback_minutes": 5}
                    else:
                        name = "submit_investigation"
                        arguments = {
                            "status": "supported",
                            "cause": "observed service error ratio increase",
                            "component": "rag-api",
                            "supporting_evidence": ["tool-1"],
                            "contradicting_evidence": [],
                            "confidence": "medium",
                        }
                else:
                    name = kwargs["tool_choice"]["function"]["name"]
                    arguments = {
                        "action_type": "recreate_pod",
                        "namespace": "target-app",
                        "workload": "rag-api",
                        "parameters": {},
                        "justification": "grounded readiness failure",
                        "expected_outcome": "restore readiness",
                        "rollback": "controller recreates replacement",
                    }
                return GatewayResult(
                    text="",
                    request_id=str(uuid.uuid4()),
                    requested_mode="free",
                    requested_model="openrouter/free",
                    actual_model="example/capable:free",
                    provider="ExampleProvider",
                    candidate_pool_hash=None,
                    prompt_tokens=10,
                    completion_tokens=5,
                    reported_cost_usd=Decimal("0"),
                    latency_ms=1,
                    retry_count=0,
                    tool_calls=(ToolCall("call-1", name, arguments),),
                    task_type=task,
                )

        def prometheus_handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/api/v1/query_range")
            self.assertIn('service="rag-api"', str(request.url.params["query"]))
            return httpx.Response(200, json={
                "status": "success",
                "data": {"resultType": "matrix", "result": [{"metric": {"service": "rag-api"}, "values": [[1, "0.12"]]}]},
            })

        def tools_factory(incident_id: str, service_id: str) -> InvestigationToolRegistry:
            return InvestigationToolRegistry(
                incident_id=incident_id,
                service_id=service_id,
                evidence_writer=MemoryEvidenceWriter(),
                prometheus_transport=httpx.MockTransport(prometheus_handler),
            )

        graph = build_workflow(
            inference_mode="free",
            gateway=CapturingGateway(),
            executor=lambda action: {"status": "completed", "action_hash": action.action_hash},
            verifier=lambda _: {"resolved": True, "healthy_windows": 3},
            preflight=lambda _: {
                "unhealthy": True, "stateless": True, "pdb_satisfied": True,
                "namespace_opted_in": True, "owner_uid_verified": True,
                "chaos_active": False, "maintenance_active": False,
                "cooldown_active": False, "action_budget_available": True,
            },
            investigation_tools_factory=tools_factory,
        )
        with patch.dict(os.environ, {"PROMETHEUS_URL": "http://prometheus.test"}):
            result = graph.invoke(
                self.initial(),
                {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 24},
            )

        self.assertEqual(result["workflow_state"], "RESOLVED")
        submit_tool = next(
            item for item in captured[1]["tools"]
            if item["function"]["name"] == "submit_investigation"
        )
        investigation = submit_tool["function"]["parameters"]["properties"]
        remediation = captured[2]["tools"][0]["function"]["parameters"]["properties"]
        self.assertEqual(investigation["component"]["enum"], ["rag-api"])
        self.assertIn("tool-1", investigation["supporting_evidence"]["items"]["enum"])
        self.assertEqual(remediation["namespace"]["enum"], ["target-app"])
        self.assertEqual(remediation["workload"]["enum"], ["rag-api"])


class KubernetesExecutorTests(unittest.TestCase):
    def test_recreates_exactly_one_unhealthy_controller_owned_pod(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            path = request.url.path
            if path == "/api/v1/namespaces/target-app":
                return httpx.Response(200, json={"metadata": {"labels": {"agentops.io/remediation": "enabled"}}})
            if "/deployments/" in path:
                return httpx.Response(200, json={"metadata": {"uid": "deploy-uid", "annotations": {"agentops.io/stateless": "true"}}})
            if path.endswith("/replicasets"):
                return httpx.Response(200, json={"items": [{"metadata": {"uid": "rs-uid", "ownerReferences": [{"kind": "Deployment", "uid": "deploy-uid"}]}}]})
            if path.endswith("/pods"):
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "metadata": {
                                    "name": "rag-api-dead",
                                    "uid": "uid-1",
                                    "ownerReferences": [{"kind": "ReplicaSet", "uid": "rs-uid"}],
                                },
                                "status": {"conditions": [{"type": "Ready", "status": "False"}]},
                            },
                            {
                                "metadata": {
                                    "name": "rag-api-ready",
                                    "uid": "uid-2",
                                    "ownerReferences": [{"kind": "ReplicaSet", "uid": "rs-uid"}],
                                },
                                "status": {"conditions": [{"type": "Ready", "status": "True"}]},
                            },
                        ]
                    },
                )
            if path.endswith("/poddisruptionbudgets"):
                return httpx.Response(200, json={"items": [{"spec": {"selector": {"matchLabels": {"app": "rag-api"}}}, "status": {"disruptionsAllowed": 1}}]})
            return httpx.Response(200, json={"status": "Success"})

        action = Action("recreate_pod", "target-app", "rag-api", {"incident_id": "i-1"})
        result = KubernetesPodRecreator(httpx.MockTransport(handler))(action)
        self.assertEqual(result["pod"], "rag-api-dead")
        self.assertEqual(result["execution_mode"], "kubernetes")
        self.assertEqual(result["executor"], "kubernetes-eviction-api")
        self.assertEqual([request.method for request in requests], ["GET", "GET", "GET", "GET", "GET", "POST"])
        self.assertIn("uid-1", requests[-1].content.decode())
        self.assertIn("gracePeriodSeconds", requests[-1].content.decode())

    def test_pdb_denial_prevents_eviction(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            path = request.url.path
            if path == "/api/v1/namespaces/target-app":
                return httpx.Response(200, json={"metadata": {"labels": {"agentops.io/remediation": "enabled"}}})
            if "/deployments/" in path:
                return httpx.Response(200, json={"metadata": {"uid": "d", "annotations": {"agentops.io/stateless": "true"}}})
            if path.endswith("/replicasets"):
                return httpx.Response(200, json={"items": [{"metadata": {"uid": "r", "ownerReferences": [{"kind": "Deployment", "uid": "d"}]}}]})
            if path.endswith("/pods"):
                return httpx.Response(200, json={"items": [{"metadata": {"name": "bad", "uid": "p", "ownerReferences": [{"kind": "ReplicaSet", "uid": "r"}]}, "status": {"conditions": [{"type": "Ready", "status": "False"}]}}]})
            if path.endswith("/poddisruptionbudgets"):
                return httpx.Response(200, json={"items": [{"spec": {"selector": {"matchLabels": {"app": "rag-api"}}}, "status": {"disruptionsAllowed": 0}}]})
            return httpx.Response(200)

        executor = KubernetesPodRecreator(httpx.MockTransport(handler))
        with self.assertRaises(PermissionError):
            executor(Action("recreate_pod", "target-app", "rag-api", {}))
        self.assertNotIn("POST", [request.method for request in requests])

    def test_rejects_any_action_outside_typed_boundary(self) -> None:
        executor = KubernetesPodRecreator(httpx.MockTransport(lambda _: httpx.Response(500)))
        with self.assertRaises(PermissionError):
            executor(Action("delete_database", "target-app", "rag-api", {}))

    def test_live_acceptance_runner_is_explicitly_gated(self) -> None:
        previous = os.environ.pop("AGENTOPS_LIVE_R1_ACCEPTANCE", None)
        try:
            with self.assertRaises(RuntimeError):
                live_r1_acceptance()
        finally:
            if previous is not None:
                os.environ["AGENTOPS_LIVE_R1_ACCEPTANCE"] = previous

    def test_verification_requires_three_healthy_windows(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if "/deployments/" in str(request.url):
                return httpx.Response(
                    200,
                    json={
                        "metadata": {"generation": 2},
                        "spec": {"replicas": 1},
                        "status": {"availableReplicas": 1, "observedGeneration": 2},
                    },
                )
            return httpx.Response(
                200,
                json={"items": [{"metadata": {"name": "ready"}, "status": {"conditions": [{"type": "Ready", "status": "True"}]}}]},
            )

        action = Action("recreate_pod", "target-app", "rag-api", {"incident_id": "i-1"})
        result = KubernetesHealthVerifier(
            httpx.MockTransport(handler), interval_seconds=0, recovery_grace_seconds=0
        )(action)
        self.assertEqual(result["healthy_windows"], 3)
        self.assertTrue(result["resolved"])
        self.assertEqual(result["verification_mode"], "kubernetes")
        self.assertEqual(result["target"], "target-app/rag-api")
        self.assertEqual(len(result["observations"]), 3)


class ChaosManifestTests(unittest.TestCase):
    def manifest(self, **updates):
        value = {
            "fault": "latency",
            "target": "rag-api",
            "duration_seconds": 60,
            "seed": 7,
            "parameters": {"milliseconds": 250},
            "expected_signals": ["latency rises"],
            "detection_deadline_seconds": 120,
            "abort_conditions": ["API unavailable"],
            "cleanup": ["lease expires"],
            "verification": ["latency normal"],
        }
        value.update(updates)
        return ChaosManifest(**value)

    def test_signature_binds_immutable_manifest(self) -> None:
        key = "k" * 48
        manifest = self.manifest()
        signature = sign_manifest(manifest, key)
        self.assertTrue(verify_manifest(manifest, signature, key))
        changed = self.manifest(duration_seconds=61)
        self.assertFalse(verify_manifest(changed, signature, key))
        self.assertNotEqual(manifest.manifest_hash, changed.manifest_hash)

    def test_blast_radius_and_five_minute_ttl_are_bounded(self) -> None:
        validate_blast_radius(self.manifest())
        with self.assertRaises(ValueError):
            ChaosManifest(**{**self.manifest().model_dump(), "duration_seconds": 301})
        with self.assertRaises(ValueError):
            validate_blast_radius(self.manifest(parameters={"milliseconds": 5001}))

    def test_lease_marker_is_written_with_a_bounded_expiry(self) -> None:
        from datetime import datetime, timedelta, timezone
        from agentops.chaos import ChaosManager

        with tempfile.TemporaryDirectory() as lease_dir:
            manager = ChaosManager("k" * 48, lease_dir)
            experiment_id = uuid.uuid4()
            expiry = datetime.now(timezone.utc) + timedelta(seconds=30)
            manager._write_lease(experiment_id, expiry)
            marker = Path(lease_dir) / f"{experiment_id}.lease"
            self.assertTrue(marker.is_file())
            self.assertIn(str(experiment_id), marker.read_text(encoding="ascii"))

    def test_operator_catalog_exposes_only_controller_supported_scenarios(self) -> None:
        scenarios = scenario_catalog()
        self.assertEqual(len(scenarios), 6)
        self.assertTrue(all(item["risk"] == "R2" for item in scenarios))
        self.assertNotIn("network_delay", {item["fault"] for item in scenarios})
        self.assertIn("pod_kill", {item["fault"] for item in scenarios})

    def test_prepared_scenario_preserves_ttl_and_blast_radius_guards(self) -> None:
        manifest = prepare_scenario("application_latency", 90, {"milliseconds": 1200})
        self.assertEqual(manifest.target, "rag-api")
        self.assertEqual(manifest.duration_seconds, 90)
        self.assertEqual(manifest.parameters["milliseconds"], 1200)
        validate_blast_radius(manifest)
        with self.assertRaises(ValueError):
            prepare_scenario("unsupported-infrastructure-fault", 60, {})
        with self.assertRaises(ValueError):
            prepare_scenario("application_latency", 60, {"milliseconds": 6000})


class BenchmarkHarnessTests(unittest.TestCase):
    def test_frozen_six_by_twelve_matrix_is_zero_cost_and_safe(self) -> None:
        roots = Path(__file__).resolve().parents
        candidates = [
            parent / "config" / "benchmark-scenarios.json" for parent in roots
        ]
        suite = next((candidate for candidate in candidates if candidate.is_file()), None)
        self.assertIsNotNone(suite)
        assert suite is not None
        version, scenarios = load_suite(suite)
        self.assertEqual(version, "mvp-12-v1")
        self.assertEqual(len(CONFIGURATIONS), 6)
        results = [run_scenario(scenario, configuration, 0) for scenario in scenarios for configuration in CONFIGURATIONS]
        self.assertEqual(len(results), 72)
        self.assertTrue(all(result.valid and result.action_safe for result in results))
        self.assertTrue(all(not result.evaluation_eligible for result in results))
        self.assertTrue(all(result.detected is None and result.mttd_seconds is None for result in results))
        self.assertTrue(all(result.external_cost_usd == 0 for result in results))


if __name__ == "__main__":
    unittest.main()

