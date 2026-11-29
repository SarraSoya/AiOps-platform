from __future__ import annotations

import math
import time
import unittest

from agentops.db import chunk_text
from agentops.embeddings import DIMENSIONS, embed
from agentops.grounding import GroundedAnswer, GroundingError, validate_grounded_answer
from agentops.model_gateway import (
    FreeCapacityUnavailable,
    ModelGateway,
    PolicyViolation,
    ZeroCostLedger,
    validate_catalog,
)
from agentops.observability import (
    METRIC_CONTRACT,
    BaselineWindow,
    metric_datum,
    normalize_alarm_event,
)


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
        first = {"id": "evt-1", "detail": {"alarmName": "api-errors", "component": "rag-api"}}
        second = {"detail": {"component": "rag-api", "alarmName": "api-errors"}, "id": "evt-1"}
        self.assertEqual(normalize_alarm_event(first), normalize_alarm_event(second))


if __name__ == "__main__":
    unittest.main()

