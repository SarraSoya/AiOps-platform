from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ZeroCostInferencePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = json.loads(
            (ROOT / "config" / "agentops.example.json").read_text(encoding="utf-8")
        )

    def test_external_budget_is_exactly_zero(self) -> None:
        self.assertEqual(self.config["inference"]["external_budget_usd"], 0)

    def test_automated_tests_use_mock_inference(self) -> None:
        self.assertEqual(self.config["inference"]["automated_test_mode"], "mock")

    def test_paid_fallback_is_impossible(self) -> None:
        inference = self.config["inference"]
        self.assertFalse(inference["allow_paid_fallback"])
        self.assertEqual(inference["remote_default_mode"], "free")
        self.assertEqual(inference["remote_fallback_mode"], "controlled_error")
        self.assertEqual(
            set(inference["allowed_modes"]),
            {"mock", "auto_free", "free", "fixed_free"},
        )

    def test_every_openrouter_price_ceiling_is_zero(self) -> None:
        ceilings = self.config["inference"]["openrouter"]["price_ceiling"]
        self.assertEqual(set(ceilings.values()), {0})

    def test_free_unavailability_is_controlled(self) -> None:
        policy = self.config["inference"]["openrouter"]["free_unavailable"]
        self.assertEqual(policy["interactive_action"], "controlled_error")
        self.assertEqual(policy["asynchronous_action"], "bounded_postpone")
        self.assertLessEqual(policy["max_attempts"], 5)


if __name__ == "__main__":
    unittest.main()
