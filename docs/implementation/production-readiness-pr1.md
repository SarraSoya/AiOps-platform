# Production readiness gate 1

Implemented from the 18 December 2026 production-readiness audit. This gate is
deliberately safety-first and does not claim that the platform is production-ready.

## Closed or materially reduced findings

- **A01:** CloudWatch, Alertmanager, and Kubernetes event adapters now validate
  timestamps, state, source shape, severity, component, and resource identity.
  Invalid envelopes are rejected; resolved signals are first-class.
- **A03:** chaos control truth is no longer copied into investigation evidence.
  The live path records only an observed symptom; the experiment link remains in
  the assessor/control-plane table.
- **A04/A05:** unknown policy predicates fail closed. The public remediation schema
  exposes only `recreate_pod`. Kubernetes execution rechecks namespace opt-in,
  stateless annotation, Deployment/ReplicaSet ownership, unhealthy state, and PDB
  allowance before using the graceful Eviction API. Failed verification is no
  longer labelled `ROLLED_BACK` when no compensating action ran.
- **A06:** approval identity is derived from headers accepted only with a
  server-configured trusted-gateway token. Approval and chaos mutations require
  explicit roles. Kubernetes mutation remains on the orchestrator service account;
  direct pod deletion permission was removed.
- **A07:** delivery deduplication is separate from incident episodes. Recovery closes
  an episode and a later recurrence creates a new incident. Out-of-order active
  deliveries inside a closed episode do not reopen it.
- **A08:** ingestion and orchestration leases now carry fencing tokens, use unique
  process identities, renew while work is active, and guard terminal writes against
  stale workers.
- **A11:** deterministic benchmark fixtures no longer publish fabricated detection,
  latency, cleanup, telemetry, or blinded-ground-truth claims.

## Migration 011

`011_production_safety.sql` removes the permanent unique incident fingerprint,
adds time-bounded episode fields and event-to-incident provenance, creates a partial
unique index for one open episode per signal, and adds lease fencing tokens.

Before deployment:

1. Back up PostgreSQL and test restore.
2. Run the migration against a disposable copy and inspect any incident whose state
   is `ROLLED_BACK`; migration 011 treats legacy rows in that state as closed.
3. Configure `MAINTENANCE_MODE` explicitly and inject a random
   `TRUSTED_GATEWAY_TOKEN` (at least 32 characters) into both the API and the trusted
   authentication gateway. The gateway must strip inbound identity headers and add
   `X-Authenticated-User`, `X-Authenticated-Roles`, and
   `X-AgentOps-Gateway-Token` after authentication.
4. Apply the revised RBAC before starting the orchestrator. Label the target
   namespace `agentops.io/remediation=enabled` and annotate explicitly stateless
   Deployments with `agentops.io/stateless=true`.

Approval and chaos mutation endpoints intentionally return 503 until the trusted
gateway secret is configured. Unknown maintenance state or missing PDB capacity
intentionally disables automated remediation.

## Verification evidence

- Fresh disposable `pgvector/pgvector:pg16` database: migrations 001 through
  012 applied with `ON_ERROR_STOP=1`.
- Database integration suite: 14 tests passed in the final rerun in 1.983 seconds. This includes
  concurrent ingestion claims, stale-worker fencing after reclaim,
  orchestration terminal-write fencing, single action-reservation ownership,
  checkpoint restart, lease recovery, event idempotency and post-recovery
  recurrence.
- Automated unit/integration discovery without a database: 69 tests passed and
  14 database tests were explicitly skipped rather than reported as successes.
- `python tools/project_checks.py`: passed.
- `python -m compileall -q apps/backend/agentops`: passed.
- `npm.cmd --prefix apps/web run build`: passed.
- `git diff --check`: passed.

The disposable database was removed after validation. These results validate
the migration and concurrency contracts; they do not replace backup/restore or
staging soak tests.

## Still open

This gate does not implement the audit's later staged work: live bounded RCA tool
collection (A02), full RED/OTel telemetry (A09), EKS/RDS/Helm architecture
(A15/A16), database pooling and a dedicated migration Job (A17), SLI-based recovery
verification (A19), or the expanded CI/staging matrix (A20). No AWS resources were
created, changed, or destroyed.
