# ADR-008: S3 document and evidence storage

- Status: Accepted
- Date: 2026-11-29

## Context

Raw documents, backups, benchmark artifacts, and incident evidence should not
consume PostgreSQL or node storage. The accepted PostgreSQL architecture must
remain the transactional system of record.

## Decision

Use a private, versioned, encrypted S3 data bucket with separate prefixes for
`documents/`, `database-backups/`, `incident-evidence/`, `benchmarks/`, and
detector control state. Block all public access.

For document ingestion:

1. Upload to an immutable versioned object key with an idempotency key.
2. Verify size and SHA-256 checksum.
3. Atomically create document metadata, object version, and ingestion job in
   PostgreSQL.
4. Process only database-authorized objects.
5. Remove unreferenced objects through an audited orphan sweeper.

PostgreSQL retains metadata, jobs, chunks, vectors, configuration versions,
query evidence, and incident memory. S3 is not used as a queue or transactional
database.

## Consequences

- Database backups and raw data survive node replacement.
- S3 and PostgreSQL cannot share one atomic transaction, so idempotency,
  checksums, object versioning, and orphan cleanup are required.
- Backup retention is 14 days and incident evidence retention is 30 days by
  default.
- Delete operations require a lifecycle rule or an approved cleanup action.
