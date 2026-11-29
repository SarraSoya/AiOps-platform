# ADR-017: Chaos safety and cleanup lifecycle

- Status: Accepted
- Date: 2026-11-29

## Context

Chaos must remain recoverable even if the in-cluster controller fails. Concurrent
or stale experiments can also invalidate evidence and increase blast radius.

## Decision

Run one immutable, approved experiment at a time through the states `DRAFT`,
`VALIDATED`, `AWAITING_APPROVAL`, `SCHEDULED`, `INJECTING`, `ACTIVE`,
`RECOVERING`, `VERIFYING`, and a terminal outcome.

Bind approval to the manifest hash. Limit fault injection to five minutes and a
complete experiment to 25 minutes. Require exact targets, parameters, random
seed, preconditions, expected signals, detection deadline, allowed remediation,
abort conditions, cleanup, verification, and TTL.

Use three cleanup layers: self-expiring application leases, Chaos Mesh duration
and cleanup, and an independent host watchdog that can remove only
experiment-owned stress processes and traffic-control rules. The watchdog cannot
create experiments or expose a general shell.

Abort on loss of all API replicas, node memory/disk above 85%, database outage
beyond 30 seconds, unavailable incident intake, unexpected critical alarms,
cost violation, missing heartbeat, or TTL breach. A new experiment cannot start
until cleanup verification succeeds.

## Consequences

- Controller failure does not make a bounded fault permanent.
- Cleanup failure is a first-class terminal state, not a successful experiment.
- Concurrency and blast radius are deliberately limited in the MVP.
