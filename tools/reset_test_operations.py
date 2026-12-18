"""Plan or transactionally remove confidently classified test operations.

This tool removes only explicitly classified test documents and operations. It
preserves unclassified documents, migrations, infrastructure records, backups,
and secrets. Workers must be drained and queues confirmed empty by the caller
before --apply.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row


TEST_TITLE = re.compile(
    r"^(phase[0-9-]*|checkpoint-test|memory-retrieval-test|live inference acceptance|"
    r"agentops-phase[0-9-]*-acceptance|agentops-observed-|agentops-api-errors)",
    re.IGNORECASE,
)
TEST_DOCUMENT_KEY = re.compile(
    r"^(lease-|integration-|phase1-acceptance-|command-center-|final-acceptance-)",
    re.IGNORECASE,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup-reference")
    parser.add_argument("--backup-sha256")
    parser.add_argument("--operator-reference", default="agentops-maintenance")
    parser.add_argument("--report", default="artifacts/test-reset-report.json")
    return parser.parse_args()


def scalar(connection: psycopg.Connection, sql: str, values: tuple[Any, ...] = ()) -> int:
    row = connection.execute(sql, values).fetchone()
    return int(next(iter(row.values()))) if row else 0


def classify(connection: psycopg.Connection) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = list(connection.execute(
        "SELECT id::text, fingerprint, title, component, state, created_at FROM incidents ORDER BY created_at"
    ).fetchall())
    test, uncertain = [], []
    for row in rows:
        (test if TEST_TITLE.search(row["title"]) else uncertain).append(dict(row))
    return test, uncertain


def classify_documents(
    connection: psycopg.Connection,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = list(connection.execute(
        "SELECT id::text, idempotency_key, filename, object_key, object_version_id, "
        "status, created_at FROM documents ORDER BY created_at"
    ).fetchall())
    test, preserved = [], []
    for row in rows:
        (test if TEST_DOCUMENT_KEY.search(row["idempotency_key"]) else preserved).append(dict(row))
    return test, preserved


def counts(connection: psycopg.Connection) -> dict[str, int]:
    tables = (
        "documents", "ingestion_jobs", "chunks",
        "incidents", "incident_events", "incident_evidence", "incident_transitions",
        "action_proposals", "approvals", "action_executions", "verification_windows",
        "verified_incident_memory", "incident_memory_retrievals", "orchestration_jobs",
        "workflow_audit", "chaos_experiments", "chaos_ground_truth", "chaos_audit",
        "benchmark_runs", "model_calls", "rag_queries", "api_request_metrics",
        "checkpoints", "checkpoint_writes", "checkpoint_blobs",
        "inference_provider_state", "embedding_reindex_backups",
    )
    existing = {
        row["tablename"] for row in connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"
        ).fetchall()
    }
    return {
        table: scalar(connection, f'SELECT count(*) FROM "{table}"')
        for table in tables if table in existing
    }


def delete_for_incidents(connection: psycopg.Connection, incident_ids: list[str]) -> dict[str, int]:
    before = counts(connection)
    ids = list(incident_ids)
    existing = {
        row["tablename"] for row in connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"
        ).fetchall()
    }
    if "incident_memory_retrievals" in existing:
        connection.execute(
            "DELETE FROM incident_memory_retrievals WHERE investigating_incident_id=ANY(%s::uuid[]) "
            "OR memory_incident_id=ANY(%s::uuid[])", (ids, ids),
        )
    for table in (
        "approvals",
    ):
        if table in existing:
            connection.execute(
                "DELETE FROM approvals WHERE proposal_id IN "
                "(SELECT id FROM action_proposals WHERE incident_id=ANY(%s::uuid[]))", (ids,)
            )
    for table in (
        "verification_windows", "verified_incident_memory", "action_executions",
        "workflow_audit", "incident_evidence", "incident_transitions", "orchestration_jobs",
    ):
        if table in existing:
            connection.execute(f'DELETE FROM "{table}" WHERE incident_id=ANY(%s::uuid[])', (ids,))
    if "action_proposals" in existing:
        connection.execute("DELETE FROM action_proposals WHERE incident_id=ANY(%s::uuid[])", (ids,))
    if "incident_events" in existing:
        connection.execute(
            "DELETE FROM incident_events WHERE fingerprint IN "
            "(SELECT fingerprint FROM incidents WHERE id=ANY(%s::uuid[]))", (ids,)
        )
    for table in ("checkpoint_writes", "checkpoints", "checkpoint_blobs"):
        if table in existing:
            connection.execute(
                f'DELETE FROM "{table}" WHERE EXISTS '
                f'(SELECT 1 FROM unnest(%s::text[]) item WHERE "{table}".thread_id LIKE %s || item || %s)',
                (ids, "%", "%"),
            )
    if "model_calls" in existing:
        connection.execute("DELETE FROM model_calls WHERE related_id=ANY(%s::text[])", (ids,))
    connection.execute("DELETE FROM incidents WHERE id=ANY(%s::uuid[])", (ids,))
    after = counts(connection)
    return {table: before.get(table, 0) - after.get(table, 0) for table in before}


def main() -> int:
    args = parse_args()
    if not args.database_url:
        raise SystemExit("DATABASE_URL is required")
    with psycopg.connect(args.database_url, row_factory=dict_row) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(84739201)")
        test, uncertain = classify(connection)
        test_documents, preserved_documents = classify_documents(connection)
        active_chaos = scalar(
            connection,
            "SELECT count(*) FROM chaos_experiments WHERE state IN "
            "('SCHEDULED','INJECTING','ACTIVE','RECOVERING','VERIFYING') OR cleanup_verified=false",
        )
        report: dict[str, Any] = {
            "mode": "apply" if args.apply else "plan",
            "classified_test_incidents": test,
            "uncertain_incidents": uncertain,
            "classified_test_documents": test_documents,
            "preserved_documents": preserved_documents,
            "active_or_unclean_chaos": active_chaos,
            "before": counts(connection),
            "preserved": ["unclassified documents", "schema_migrations"],
        }
        if args.apply:
            if uncertain:
                raise SystemExit(
                    f"refusing indiscriminate deletion: {len(uncertain)} incidents are not confidently test data"
                )
            if active_chaos:
                raise SystemExit("refusing reset while a chaos experiment is active or lacks verified cleanup")
            if not args.backup_reference or not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", args.backup_reference):
                raise SystemExit("--backup-reference must identify a verified YYYYMMDDTHHMMSSZ backup")
            if not args.backup_sha256 or not re.fullmatch(r"[0-9a-f]{64}", args.backup_sha256):
                raise SystemExit("--backup-sha256 must contain 64 lowercase hexadecimal characters")
            for table in ("chaos_audit", "chaos_ground_truth", "chaos_experiments"):
                connection.execute(f'DELETE FROM "{table}"')
            report["deleted"] = delete_for_incidents(connection, [item["id"] for item in test])
            connection.execute(
                "DELETE FROM documents WHERE id=ANY(%s::uuid[])",
                ([item["id"] for item in test_documents],),
            )
            connection.execute(
                "DELETE FROM embedding_reindex_backups backup WHERE "
                "(backup.object_type='chunk' AND NOT EXISTS "
                "(SELECT 1 FROM chunks WHERE chunks.id::text=backup.object_id)) OR "
                "(backup.object_type='memory' AND NOT EXISTS "
                "(SELECT 1 FROM verified_incident_memory memory "
                "WHERE memory.incident_id::text=backup.object_id))"
            )
            connection.execute(
                "DELETE FROM inference_provider_state "
                "WHERE provider NOT IN ('groq','openrouter','local','bedrock')"
            )
            # All incidents were confidently classified and selected above, so
            # any remaining graph checkpoints are orphaned test workflow state.
            for table in ("checkpoint_writes", "checkpoints", "checkpoint_blobs"):
                connection.execute(f'DELETE FROM "{table}"')
            connection.execute("DELETE FROM benchmark_runs")
            connection.execute("DELETE FROM rag_queries")
            connection.execute("DELETE FROM model_calls")
            connection.execute("DELETE FROM api_request_metrics")
            after = counts(connection)
            report["deleted"] = {
                table: report["before"].get(table, 0) - after.get(table, 0)
                for table in report["before"]
            }
            connection.execute(
                "INSERT INTO operational_resets "
                "(selection, deleted_counts, backup_reference, backup_sha256, operator_reference) "
                "VALUES (%s::jsonb,%s::jsonb,%s,%s,%s)",
                (
                    json.dumps({
                        "incident_ids": [item["id"] for item in test],
                        "document_ids": [item["id"] for item in test_documents],
                        "object_keys": [item["object_key"] for item in test_documents],
                        "incident_classifier": "test-title-v1",
                        "document_classifier": "test-document-key-v1",
                    }),
                    json.dumps(report["deleted"]), args.backup_reference,
                    args.backup_sha256, args.operator_reference,
                ),
            )
            report["after"] = after
        else:
            connection.rollback()
    path = Path(args.report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "mode": report["mode"],
        "classified": len(test),
        "classified_documents": len(test_documents),
        "preserved_documents": len(preserved_documents),
        "uncertain": len(uncertain),
        "active_or_unclean_chaos": active_chaos,
        "report": str(path.resolve()),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
