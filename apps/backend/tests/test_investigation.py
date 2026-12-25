from __future__ import annotations

import json
import os
import tempfile
import unittest
import uuid
from decimal import Decimal
from unittest.mock import patch

import httpx

from agentops.investigation_agent import InvestigationLimits, run_investigation
from agentops.investigation_tools import InvestigationToolRegistry, MemoryEvidenceWriter, ToolError
from agentops.model_gateway import GatewayResult, ToolCall
from agentops.telemetry import Telemetry
from agentops.workloads import WorkloadConfigurationError, load_workload_registry


class WorkloadRegistryTests(unittest.TestCase):
    def _write(self, payload: dict) -> str:
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        self.addCleanup(lambda: os.unlink(handle.name) if os.path.exists(handle.name) else None)
        with handle:
            json.dump(payload, handle)
        return handle.name

    def test_unknown_fields_fail_closed(self) -> None:
        path = self._write({
            "version": 1,
            "environment": "test",
            "cluster": "test",
            "control_plane_namespace": "agentops",
            "workloads": [{
                "service_id": "sample", "namespace": "sample", "kind": "Deployment",
                "name": "sample", "selector": {"app": "sample"},
                "monitoring_enabled": True, "remediation_enabled": False,
                "trace_service": "sample", "sli_queries": {}, "dependencies": [],
                "runbooks": [], "unexpected": True,
            }],
        })
        with self.assertRaises(WorkloadConfigurationError):
            load_workload_registry(path)

    def test_non_deployment_remediation_is_rejected(self) -> None:
        path = self._write({
            "version": 1,
            "environment": "test",
            "cluster": "test",
            "control_plane_namespace": "agentops",
            "workloads": [{
                "service_id": "sample", "namespace": "sample", "kind": "StatefulSet",
                "name": "sample", "selector": {"app": "sample"},
                "monitoring_enabled": True, "remediation_enabled": True,
                "trace_service": "sample", "sli_queries": {}, "dependencies": [],
                "runbooks": [],
            }],
        })
        with self.assertRaisesRegex(WorkloadConfigurationError, "only for Deployment"):
            load_workload_registry(path)


class InvestigationToolTests(unittest.TestCase):
    def test_prometheus_query_is_registry_bounded_and_persisted(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={
                "status": "success",
                "data": {"resultType": "matrix", "result": [{"metric": {"service": "rag-api"}, "values": [[1, "0.2"]]}]},
            })

        writer = MemoryEvidenceWriter()
        registry = InvestigationToolRegistry(
            incident_id=str(uuid.uuid4()), service_id="rag-api",
            evidence_writer=writer,
            prometheus_transport=httpx.MockTransport(handler),
        )
        result = registry.execute("query_service_sli", {"sli": "error_ratio", "lookback_minutes": 5})
        self.assertTrue(result["available"])
        self.assertEqual(result["evidence_id"], "tool-1")
        self.assertEqual(len(requests), 1)
        self.assertIn('service="rag-api"', str(requests[0].url.params["query"]))
        unavailable = registry.execute("search_traces", {"lookback_minutes": 5, "limit": 2})
        self.assertFalse(unavailable["available"])
        self.assertEqual(unavailable["source"], "tempo")

    def test_arbitrary_promql_is_not_a_tool_argument(self) -> None:
        registry = InvestigationToolRegistry(
            incident_id=str(uuid.uuid4()), service_id="rag-api",
            evidence_writer=MemoryEvidenceWriter(),
        )
        with self.assertRaisesRegex(ToolError, "bounded schema"):
            registry.execute("query_service_sli", {"query": "up"})


class EvidenceGroundingTests(unittest.TestCase):
    def test_signal_only_submission_remains_inconclusive(self) -> None:
        class UnsupportedGateway:
            def generate(self, **_: object) -> GatewayResult:
                return GatewayResult(
                    text="", request_id=str(uuid.uuid4()), requested_mode="free",
                    requested_model="free", actual_model="free", provider="fixture",
                    candidate_pool_hash=None, prompt_tokens=5, completion_tokens=5,
                    reported_cost_usd=Decimal("0"), latency_ms=1, retry_count=0,
                    tool_calls=(ToolCall("submit", "submit_investigation", {
                        "status": "supported", "cause": "unsupported guess",
                        "component": "rag-api", "supporting_evidence": ["signal-1"],
                        "contradicting_evidence": [], "confidence": "high",
                    }),), task_type="investigation",
                )

        outcome = run_investigation(
            incident_id=str(uuid.uuid4()), service_id="rag-api",
            initial_evidence=[{"id": "signal-1", "kind": "signal", "available": True}],
            gateway=UnsupportedGateway(), mode="free",
            tools=InvestigationToolRegistry(
                incident_id=str(uuid.uuid4()), service_id="rag-api",
                evidence_writer=MemoryEvidenceWriter(),
            ),
            limits=InvestigationLimits(max_reasoning_rounds=2, max_tool_calls=2, max_llm_calls=2, max_execution_seconds=10),
            initial_budget={"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
        )
        self.assertIsNone(outcome.diagnosis)
        self.assertIn("budget exhausted", outcome.inconclusive_reason or "")


class TelemetryFailureIsolationTests(unittest.TestCase):
    def test_exporter_failure_does_not_mask_workflow_error(self) -> None:
        class BrokenManager:
            def __enter__(self):
                return object()

            def __exit__(self, *_: object) -> None:
                raise RuntimeError("export failed")

        class FakeClient:
            def start_as_current_observation(self, **_: object) -> BrokenManager:
                return BrokenManager()

            def create_trace_id(self, **_: object) -> str:
                return "trace"

        instance = Telemetry()
        instance.enabled = True
        instance.client = FakeClient()
        with self.assertRaisesRegex(ValueError, "workflow failed"):
            with instance.observation("test", "span", metadata={"incident_id": "incident"}):
                raise ValueError("workflow failed")


if __name__ == "__main__":
    unittest.main()
