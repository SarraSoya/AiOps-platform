from __future__ import annotations

import os
import unittest
import uuid
import tempfile
from datetime import datetime, timedelta, timezone

from agentops.db import (
    claim_job,
    connect,
    create_document,
    migrate,
    list_verified_memory,
    record_model_call,
    record_query,
)
from agentops.model_gateway import ModelGateway
from agentops.incidents import intake_event
from agentops.incidents import intake_fault_observation
from agentops.workflow import postgres_workflow
from agentops.workflow_repository import PostgresWorkflowRepository
from agentops.chaos import ChaosManager, ChaosManifest, sign_manifest
from langgraph.types import Command


@unittest.skipUnless(os.getenv("DATABASE_URL"), "DATABASE_URL is required")
class DatabaseIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        migrate()

    def test_idempotent_document_creation(self) -> None:
        key = f"integration-{uuid.uuid4()}"
        content = b"idempotency evidence"
        document_id = uuid.uuid5(uuid.NAMESPACE_URL, f"agentops/document/{key}")
        object_key = f"documents/{document_id}/source"
        first, first_created = create_document(
            idempotency_key=key, filename="test.txt", content=content,
            object_key=object_key, object_version_id="integration-version"
        )
        second, second_created = create_document(
            idempotency_key=key, filename="test.txt", content=content,
            object_key=object_key, object_version_id="integration-version"
        )
        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first["id"], second["id"])

    def test_query_audit_persists_json_citations_at_zero_cost(self) -> None:
        query_id = record_query(
            question="What is grounded?",
            answer="A grounded answer.",
            citations=["chunk-1"],
            outcome="grounded",
            generation_provider="mock",
            external_cost_usd=0,
        )
        with connect() as connection:
            row = connection.execute(
                "SELECT citation_ids, generation_provider, external_cost_usd "
                "FROM rag_queries WHERE id=%s",
                (query_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["citation_ids"], ["chunk-1"])
        self.assertEqual(row["generation_provider"], "mock")
        self.assertEqual(float(row["external_cost_usd"]), 0.0)

    def test_expired_lease_is_recovered(self) -> None:
        key = f"lease-{uuid.uuid4()}"
        content = b"lease recovery evidence"
        document_id = uuid.uuid5(uuid.NAMESPACE_URL, f"agentops/document/{key}")
        object_key = f"documents/{document_id}/source"
        document, _ = create_document(
            idempotency_key=key, filename="lease.txt", content=content,
            object_key=object_key, object_version_id="lease-version"
        )
        with connect() as connection:
            connection.execute(
                "UPDATE ingestion_jobs SET status='processing', lease_owner='crashed', "
                "lease_expires_at=now() - interval '1 second' WHERE document_id=%s",
                (document["id"],),
            )
        claimed = claim_job("recovery-test", 30, document_id=document["id"])
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed["document_id"], document["id"])
        self.assertEqual(claimed["lease_owner"], "recovery-test")

    def test_actual_model_metadata_is_persisted_at_zero_cost(self) -> None:
        result = ModelGateway().generate(prompt="persist model metadata", mode="mock")
        record_model_call(result, related_id="integration-test")
        with connect() as connection:
            row = connection.execute(
                "SELECT actual_model, provider, reported_cost_usd "
                "FROM model_calls WHERE id=%s",
                (result.request_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["actual_model"], "agentops/mock-v1")
        self.assertEqual(row["provider"], "mock")
        self.assertEqual(float(row["reported_cost_usd"]), 0.0)

    def test_duplicate_incident_event_is_transactionally_idempotent(self) -> None:
        alarm_name = f"phase3-test-{uuid.uuid4()}"
        event = {
            "id": f"event-{uuid.uuid4()}",
            "time": "2026-11-29T12:00:00+00:00",
            "detail": {"alarmName": alarm_name, "component": "rag-api"},
        }
        first_id, first_created = intake_event(event)
        second_id, second_created = intake_event(event)
        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first_id, second_id)
        with connect() as connection:
            row = connection.execute(
                "SELECT occurrence_count FROM incidents WHERE id=%s", (first_id,)
            ).fetchone()
        self.assertEqual(row["occurrence_count"], 1)

    def test_postgres_checkpoint_restart_and_verified_memory(self) -> None:
        incident_id = uuid.uuid4()
        with connect() as connection:
            connection.execute(
                "INSERT INTO incidents (id, fingerprint, state, severity, component, title, last_event_at) "
                "VALUES (%s, %s, 'DETECTED', 'critical', 'rag-api', 'checkpoint-test', now())",
                (incident_id, __import__("hashlib").sha256(str(incident_id).encode()).hexdigest()),
            )
        calls: list[str] = []
        initial = {
            "incident_id": str(incident_id),
            "component": "rag-api",
            "evidence": [{"id": "e1", "direct": True, "supports": True, "unhealthy": True, "cause": "readiness failure"}],
            "verification": {"healthy_windows": 3},
            "budget": {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
            "executed_action_ids": [],
        }
        config = {"configurable": {"thread_id": str(incident_id)}, "recursion_limit": 24}
        with postgres_workflow(
            executor=lambda action: calls.append(action.action_hash) or {"status": "completed", "action_hash": action.action_hash},
            repository=PostgresWorkflowRepository(),
            inference_mode="mock",
        ) as graph:
            result = graph.invoke(initial, config)
        self.assertEqual(result["workflow_state"], "RESOLVED")
        self.assertEqual(len(calls), 1)
        with connect() as connection:
            memory = connection.execute(
                "SELECT incident_id, summary, quality_score, verification_evidence, retrieval_text "
                "FROM verified_incident_memory WHERE incident_id=%s", (incident_id,)
            ).fetchone()
            remediation = connection.execute(
                "SELECT id FROM incident_transitions WHERE incident_id=%s "
                "AND to_state='REMEDIATION_PROPOSED' AND actor='remediation-agent'",
                (incident_id,),
            ).fetchone()
            model_calls = connection.execute(
                "SELECT count(*) AS count FROM model_calls WHERE related_id=%s",
                (str(incident_id),),
            ).fetchone()["count"]
        self.assertIsNotNone(memory)
        self.assertIn("Root cause: readiness failure", memory["summary"])
        self.assertNotEqual(float(memory["quality_score"]), 1.0)
        self.assertEqual(memory["verification_evidence"]["healthy_windows"], 3)
        self.assertIsNotNone(remediation)
        self.assertEqual(model_calls, 2)

        joined = next(item for item in list_verified_memory() if item["incident_id"] == incident_id)
        self.assertEqual(joined["action_type"], "recreate_pod")
        self.assertEqual(joined["target"]["workload"], "rag-api")
        self.assertEqual(joined["risk_level"], "R1")
        self.assertEqual(joined["execution_outcome"], "completed")
        self.assertEqual(joined["execution_mode"], "simulated")
        self.assertTrue(joined["recovery_duration_ms"] >= 0)

        investigation_id = uuid.uuid4()
        with connect() as connection:
            connection.execute(
                "INSERT INTO incidents (id, fingerprint, state, severity, component, title, last_event_at) "
                "VALUES (%s, %s, 'DETECTED', 'high', 'rag-api', 'memory-retrieval-test', now())",
                (
                    investigation_id,
                    __import__("hashlib").sha256(str(investigation_id).encode()).hexdigest(),
                ),
            )
        retrieved = PostgresWorkflowRepository().retrieve_memory(
            str(investigation_id), "rag-api", memory["retrieval_text"]
        )
        self.assertTrue(any(item["incident_id"] == incident_id for item in retrieved))
        selected = next(item for item in retrieved if item["incident_id"] == incident_id)
        self.assertGreaterEqual(float(selected["similarity"]), -1.0)
        self.assertLessEqual(float(selected["similarity"]), 1.0)
        with connect() as connection:
            provenance = connection.execute(
                "SELECT rank, similarity, used_in_prompt FROM incident_memory_retrievals "
                "WHERE investigating_incident_id=%s AND memory_incident_id=%s",
                (investigation_id, incident_id),
            ).fetchone()
        self.assertIsNotNone(provenance)
        self.assertTrue(provenance["used_in_prompt"])

    def test_postgres_r2_interrupt_resumes_after_graph_reconstruction(self) -> None:
        thread_id = str(uuid.uuid4())
        initial = {
            "incident_id": thread_id,
            "component": "rag-api",
            "requested_action_type": "scale_workload",
            "evidence": [{"id": "e1", "direct": True, "supports": True, "unhealthy": True}],
            "verification": {"healthy_windows": 3},
            "budget": {"reasoning_rounds": 0, "tool_calls": 0, "llm_calls": 0},
            "executed_action_ids": [],
        }
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 24}
        with postgres_workflow(executor=lambda _: {"status": "completed"}, inference_mode="mock") as graph:
            paused = graph.invoke(initial, config)
        payload = paused["__interrupt__"][0].value
        with postgres_workflow(executor=lambda _: {"status": "completed"}, inference_mode="mock") as rebuilt:
            result = rebuilt.invoke(
                Command(resume={
                    "approved": True,
                    "action_hash": payload["action_hash"],
                    "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
                }),
                config,
            )
        self.assertEqual(result["workflow_state"], "RESOLVED")

    def test_signed_chaos_lease_is_exclusive_and_cleanup_is_verified(self) -> None:
        key = "integration-chaos-key-" + "x" * 32
        manifest = ChaosManifest(
            fault="latency",
            target="rag-api",
            duration_seconds=1,
            seed=uuid.uuid4().int % 2_147_483_647,
            parameters={"milliseconds": 10},
            expected_signals=["latency rises"],
            detection_deadline_seconds=60,
            abort_conditions=["API unavailable"],
            cleanup=["lease expires"],
            verification=["latency normal"],
        )
        with tempfile.TemporaryDirectory() as lease_dir:
            manager = ChaosManager(key, lease_dir)
            started = manager.start(manifest, sign_manifest(manifest, key), manifest.manifest_hash)
            self.assertEqual(started["state"], "ACTIVE")
            second = manifest.model_copy(update={"seed": (manifest.seed + 1) % 2_147_483_647})
            with self.assertRaises(RuntimeError):
                manager.start(second, sign_manifest(second, key), second.manifest_hash)
            with connect() as connection:
                connection.execute(
                    "UPDATE chaos_experiments SET expires_at=now()-interval '1 second' WHERE id=%s",
                    (started["id"],),
                )
            self.assertEqual(manager.expire_and_verify(), 1)
            with connect() as connection:
                row = connection.execute(
                    "SELECT state, cleanup_verified FROM chaos_experiments WHERE id=%s",
                    (started["id"],),
                ).fetchone()
            self.assertEqual(row["state"], "COMPLETED")
            self.assertTrue(row["cleanup_verified"])

    def test_operator_cancellation_ends_overlay_and_verifies_cleanup(self) -> None:
        key = "integration-chaos-cancel-" + "x" * 32
        manifest = ChaosManifest(
            fault="error_rate", target="rag-api", duration_seconds=120,
            seed=uuid.uuid4().int % 2_147_483_647, parameters={"rate": 0.25},
            expected_signals=["error rate rises"], detection_deadline_seconds=60,
            abort_conditions=["operator cancellation"], cleanup=["lease expires"],
            verification=["error rate returns"],
        )
        with tempfile.TemporaryDirectory() as lease_dir:
            manager = ChaosManager(key, lease_dir)
            started = manager.start(manifest, sign_manifest(manifest, key), manifest.manifest_hash)
            incident_id = intake_fault_observation(
                str(started["id"]), manifest.model_dump(),
                observation="integration observed bounded error",
            )
            listed = next(
                item for item in manager.list_public() if item["id"] == started["id"]
            )
            self.assertEqual(str(listed["incident_id"]), incident_id)
            cancelled = manager.cancel(str(started["id"]))
            self.assertEqual(cancelled["state"], "CANCELLED")
            self.assertTrue(cancelled["cleanup_verified"])
            self.assertIsNone(manager.active("rag-api"))


if __name__ == "__main__":
    unittest.main()
