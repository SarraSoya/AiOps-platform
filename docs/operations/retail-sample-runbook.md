# Retail sample monitoring runbook

The AWS Retail Store Sample Application is an independent demonstration target.
AgentOps monitoring is opt-in and remediation is disabled by default.

For UI errors or latency, first inspect the registered request-rate and error
ratio SLIs. Then compare UI traces with catalog, cart and orders service health,
Kubernetes events and the latest deployment revision. A dependency probe is a
connectivity observation only; it does not establish root cause by itself.

Escalate as inconclusive when metrics, traces and workload evidence do not
identify a supported cause. Do not restart, scale or roll back a retail workload
without a separately approved remediation policy and executor capability.
