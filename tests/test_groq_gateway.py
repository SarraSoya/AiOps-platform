"""Offline routing regressions; no provider or AWS requests."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx

from agentops.inference_env import load_inference_env
from agentops.model_gateway import PolicyViolation, FreeCapacityUnavailable
from agentops.provider_gateway import InferenceRequest, ProviderNeutralGateway


class GroqGatewayTests(unittest.TestCase):
    def gateway(self, **settings):
        with patch.dict(os.environ, {"AGENTOPS_AUTOMATED_TEST": "true", **settings}, clear=True):
            return ProviderNeutralGateway.from_environment()

    def test_unconfirmed_free_plan_is_not_routed(self):
        gateway = self.gateway(GROQ_API_KEY="test-only")
        self.assertFalse(gateway.providers[0].enabled)
        self.assertNotIn(gateway.providers[0], gateway._candidates(InferenceRequest("hi")))

    def test_confirmed_groq_precedes_openrouter(self):
        gateway = self.gateway(GROQ_API_KEY="test-only", GROQ_FREE_TIER_CONFIRMED="true")
        self.assertEqual(gateway._candidates(InferenceRequest("hi"))[0].name, "groq")
        self.assertNotIn("test-only", repr(gateway.providers[0]))

    def test_tools_with_schema_routes_to_compatible_fallback(self):
        gateway = self.gateway(GROQ_FREE_TIER_CONFIRMED="true")
        request = InferenceRequest("hi", tools=[{"type": "function"}], response_format={"type": "json_schema"})
        self.assertEqual([p.name for p in gateway._candidates(request)], ["openrouter"])

    def test_schema_model_selection_filters_live_catalog(self):
        provider = self.gateway().providers[0]
        with patch.object(provider, "available_models", return_value=("llama-3.1-8b-instant", "openai/gpt-oss-120b")):
            self.assertEqual(provider.choose_model(10, InferenceRequest("hi", response_format={"type": "json_schema"})), "openai/gpt-oss-120b")
        with patch.object(provider, "available_models", return_value=("llama-3.1-8b-instant",)):
            with self.assertRaises(FreeCapacityUnavailable):
                provider.choose_model(10, InferenceRequest("hi", response_format={"type": "json_schema"}))

    def test_nonzero_budget_and_mock_stream_rejected(self):
        with self.assertRaises(PolicyViolation):
            self.gateway(INFERENCE_EXTERNAL_BUDGET_USD="1")
        with self.assertRaises(PolicyViolation):
            self.gateway().stream(prompt="hi", mode="mock", on_token=lambda _: None)

    def test_loader_allowlist_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / ".env.openrouter"
            source.write_text('GROQ_API_KEY="file-test"\nOPENROUTER_API_KEY=fallback-test\nPATH=untrusted\n', encoding="utf-8-sig")
            with patch.dict(os.environ, {"GROQ_API_KEY": "injected-test"}, clear=True):
                load_inference_env(source)
                self.assertEqual(os.environ["GROQ_API_KEY"], "injected-test")
                self.assertEqual(os.environ["OPENROUTER_API_KEY"], "fallback-test")
                self.assertNotIn("PATH", os.environ)

    def test_credentials_in_message_history_blocked(self):
        with self.assertRaises(PolicyViolation):
            self.gateway().generate(prompt="hi", messages=[{"role": "user", "content": "api_key=abcdefghijklmnopqrstuv"}])

    def test_buffered_structured_rag_keeps_groq_priority(self):
        gateway = self.gateway(GROQ_FREE_TIER_CONFIRMED="true")
        provider = gateway.providers[0]
        body = {"model": "openai/gpt-oss-20b", "choices": [{"message": {"content": '{"answer":"grounded"}'}}], "usage": {"prompt_tokens": 10, "completion_tokens": 8}}
        chunks = []
        with patch.object(provider, "generate", return_value=(body, body["model"], httpx.Headers())) as generate:
            result = gateway.stream(prompt="JSON answer", response_format={"type": "json_schema"}, on_token=chunks.append)
        self.assertEqual(result.provider, "groq")
        self.assertEqual(chunks, [result.text])
        self.assertFalse(generate.call_args.args[0].streaming)

    def test_exhausted_quota_is_excluded_until_reset(self):
        gateway = self.gateway(GROQ_FREE_TIER_CONFIRMED="true")
        provider = gateway.providers[0]
        gateway._record_success(provider, 10, httpx.Headers({"x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "1m30s"}))
        self.assertNotIn(provider, gateway._candidates(InferenceRequest("hi")))
        self.assertIsNotNone(gateway.state_store.get("groq").quota_reset_at)

    def test_groq_schema_translation_preserves_original(self):
        from agentops.grounding import grounded_response_format, parse_structured_grounded_answer, GroundingError
        chunks = [{"id": "probe"}]
        schema = grounded_response_format(chunks)
        provider = self.gateway().providers[0]
        payload = provider.payload(InferenceRequest("hi", response_format=schema), "openai/gpt-oss-20b", stream=False)
        self.assertNotIn("uniqueItems", payload["response_format"]["json_schema"]["schema"]["properties"]["citation_ids"])
        self.assertTrue(schema["json_schema"]["schema"]["properties"]["citation_ids"]["uniqueItems"])
        with self.assertRaises(GroundingError):
            parse_structured_grounded_answer('{"answer":"Two replicas [chunk:probe].","citation_ids":["probe","probe"]}', chunks)
