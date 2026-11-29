# ADR-010: Proactive detection and idempotent incident delivery

- Status: Accepted
- Date: 2026-11-29

## Context

Critical incidents have a two-minute detection SLO, while trend forecasting does
not need one-minute execution. SQS delivers at least once, so duplicate incident
messages are normal. Baselines must not learn from chaos, maintenance, incidents,
deployments, or remediation effects.

## Decision

Use two detection paths:

- CloudWatch evaluates critical application alarms every 60 seconds. Alarm state
  changes flow through EventBridge to SQS immediately.
- EventBridge Scheduler invokes one bounded Lambda every five minutes for EWMA,
  median/MAD, and disk, memory, queue, and CPU-credit forecasting. A daily
  invocation evaluates cumulative project cost.

Read-only discovery confirmed Scheduler create/update/delete/read permissions,
scheduled EventBridge rule permissions, `LabRole` trust for Scheduler,
EventBridge, and Lambda, and permission to pass `LabRole` to those services. Use
scheduled EventBridge rules only if Scheduler deployment fails.

Each event has a deterministic `event_id` and an incident `fingerprint`. The
Incident Intake consumer performs one short PostgreSQL transaction:

1. Insert `event_id` into an event ledger with a unique constraint.
2. Create or update the incident by fingerprint.
3. Persist the initial evidence and enqueue investigation work.
4. Commit.
5. Delete the SQS message only after the commit succeeds.

On database or commit failure, do not acknowledge the message. Duplicate
delivery becomes a no-op or an occurrence-count update. Investigation is
asynchronous and never holds the SQS message open. Use a DLQ after five failed
deliveries.

## Baseline contamination protection

- Chaos and maintenance begin/end events are recorded in PostgreSQL and a small
  S3 detector-control object accessible to Lambda.
- Structured logs include `chaos_active`, `experiment_id`,
  `maintenance_window_id`, `deployment_id`, and `configuration_version`.
- Adaptive baselines exclude chaos, maintenance, open incidents, incomplete
  telemetry, deployment cooldown, and remediation cooldown intervals.
- Require at least 30 clean one-minute windows before enabling adaptive rules.
- Static alarms remain active during cold start and contaminated windows.
- Forecast confidence represents persistence, clean sample count, and signal
  agreement; it is not presented as an incident probability.

## Consequences

- Critical alerting is independent of the five-minute forecasting cadence.
- Managed detection and SQS persist signals while k3s is unavailable.
- Incident creation is safe under duplicate and delayed delivery.
- Baseline versions and excluded intervals are reproducible evidence.
