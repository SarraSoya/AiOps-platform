"""Transactionally reindex or roll back versioned local semantic embeddings."""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]
SOURCE_BACKEND = ROOT / "apps" / "backend"
sys.path.insert(0, str(SOURCE_BACKEND if SOURCE_BACKEND.is_dir() else ROOT))

from agentops.embeddings import DIMENSIONS, MODEL_ID, as_pgvector, embed  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    parser.add_argument("--rollback-run-id")
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("DATABASE_URL is required")
    with psycopg.connect(args.database_url, row_factory=dict_row) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(84739202)")
        if args.rollback_run_id:
            run_id = uuid.UUID(args.rollback_run_id)
            chunk_count = connection.execute(
                """
                UPDATE chunks target SET embedding=backup.embedding,
                    embedding_model=backup.embedding_model,
                    embedding_version=backup.embedding_version
                FROM embedding_reindex_backups backup
                WHERE backup.run_id=%s AND backup.object_type='chunk'
                  AND backup.object_id=target.id::text
                """, (run_id,),
            ).rowcount
            memory_count = connection.execute(
                """
                UPDATE verified_incident_memory target SET embedding=backup.embedding,
                    embedding_model=backup.embedding_model,
                    embedding_version=backup.embedding_version
                FROM embedding_reindex_backups backup
                WHERE backup.run_id=%s AND backup.object_type='memory'
                  AND backup.object_id=target.incident_id::text
                """, (run_id,),
            ).rowcount
            print(f"rollback_run_id={run_id} chunks={chunk_count} memories={memory_count}")
            return 0

        run_id = uuid.uuid4()
        chunks = list(connection.execute("SELECT id, content FROM chunks ORDER BY id").fetchall())
        memories = list(connection.execute(
            "SELECT incident_id, retrieval_text FROM verified_incident_memory ORDER BY incident_id"
        ).fetchall())
        # Compute before taking row locks so a model failure cannot leave partial data.
        chunk_vectors = {row["id"]: as_pgvector(embed(row["content"], purpose="passage")) for row in chunks}
        memory_vectors = {
            row["incident_id"]: as_pgvector(embed(row["retrieval_text"] or "", purpose="passage"))
            for row in memories
        }
        connection.execute(
            """
            INSERT INTO embedding_reindex_backups
                (run_id, object_type, object_id, embedding, embedding_model, embedding_version)
            SELECT %s, 'chunk', id::text, embedding, embedding_model, embedding_version FROM chunks
            """, (run_id,),
        )
        connection.execute(
            """
            INSERT INTO embedding_reindex_backups
                (run_id, object_type, object_id, embedding, embedding_model, embedding_version)
            SELECT %s, 'memory', incident_id::text, embedding, embedding_model, embedding_version
            FROM verified_incident_memory
            """, (run_id,),
        )
        for object_id, vector in chunk_vectors.items():
            connection.execute(
                "UPDATE chunks SET embedding=%s::vector, embedding_model=%s, embedding_version=2 WHERE id=%s",
                (vector, MODEL_ID, object_id),
            )
        for object_id, vector in memory_vectors.items():
            connection.execute(
                "UPDATE verified_incident_memory SET embedding=%s::vector, embedding_model=%s, "
                "embedding_version=2 WHERE incident_id=%s",
                (vector, MODEL_ID, object_id),
            )
        print(
            f"run_id={run_id} model={MODEL_ID} dimensions={DIMENSIONS} "
            f"chunks={len(chunks)} memories={len(memories)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
