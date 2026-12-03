# ADR-029: Command-center read models and operator chaos flow

- Status: Accepted
- Date: 2026-11-30
- Amends: ADR-009, ADR-011, ADR-016, ADR-017, ADR-020, ADR-028

## Context

The deployed React slice exposed upload, query, incidents, and experiment lists,
but the authoritative workflow, memory, benchmark, Kubernetes, CloudWatch, and
infrastructure records were not available as one operator-facing experience.
The browser also could not start an experiment without independently possessing
the chaos signing secret, which must never be exposed to a client.

## Decision

Keep the command center inside the existing React/FastAPI modular monolith.
Add bounded read-model endpoints backed by PostgreSQL, the namespace-scoped
Kubernetes API, and the existing AWS broker. A source failure is returned as
unavailable; the API and client never substitute fabricated health or metric
values. Persist sanitized HTTP method, route template, status, and latency for
seven days. Never persist request bodies, headers, query strings, credentials,
or source-document content as request telemetry.

The AWS broker may read only the fixed AgentOps CloudWatch metric contract and
sanitized status for the already-provisioned S3, SQS, Lambda, and CloudWatch
resources. The API service account may read target-app pods/deployments and may
delete a pod only through the signed chaos path. It receives no Secret access,
arbitrary manifest mutation, shell, node, or AWS authority.

For an operator experiment, FastAPI constructs an allowlisted bounded manifest,
signs it server-side, and returns the immutable manifest, signature, and SHA-256
approval hash. The operator must confirm the exact hash before activation. The
existing signature verification, exact approval binding, five-minute maximum
TTL, one-active constraint, lease marker, in-cluster cleanup controller, and
independent host watchdog remain mandatory. Cancellation expires the overlay,
removes the lease, and records verified cleanup. Unsupported infrastructure
experiments are omitted from the catalog.

Fault detection is not inferred from launch. An incident is created only when
the application, worker, or Kubernetes injector observes the injected failure.
That observation is persisted as sanitized, hashed evidence and correlated to
the experiment. Agent decisions continue to use recorded events rather than
private reasoning.

## Consequences

- Operators can demonstrate the platform from one browser without receiving a
  signing key, kubeconfig, AWS credential, or database credential.
- Dashboard polling adds a small bounded PostgreSQL and Kubernetes read load;
  intervals are no shorter than three seconds and request history is retained
  for seven days.
- CPU and RAM appear unavailable when metrics-server is absent. This is an
  explicit operational limitation, not a zero value.
- The selected AWS profile and exact-zero external inference policy are
  unchanged; no resource is provisioned by this decision.
