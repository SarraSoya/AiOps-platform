# AgentOps Phase 1 backend

The backend is one FastAPI codebase with three process modes:

- `agentops.main:app`: document/query API;
- `python -m agentops.worker`: PostgreSQL-leased ingestion worker;
- `agentops.broker:app`: narrow S3 broker running with host networking.

Automated generation uses only the deterministic mock provider. Embeddings use
the pinned, dependency-free `agentops-hash-embedding-v1` 384-dimension local CPU
model. The deployed profile stores vectors in PostgreSQL 16/pgvector and source
documents in the private AWS S3 bucket through the broker.
