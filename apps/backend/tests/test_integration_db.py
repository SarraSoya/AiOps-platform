from __future__ import annotations

import os
import unittest
import uuid

from agentops.db import (
    claim_job,
    connect,
    create_document,
    migrate,
    record_model_call,
    record_query,
)
from agentops.model_gateway import ModelGateway
from agentops.incidents import intake_event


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
        claimed = claim_job("recovery-test", 30)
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


if __name__ == "__main__":
    unittest.main()
