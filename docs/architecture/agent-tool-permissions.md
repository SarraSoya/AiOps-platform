# Agent and tool permission matrix

| Capability | Investigation agent | Remediation agent | Deterministic executor |
| --- | --- | --- | --- |
| Verified-memory retrieval | Read compatible summaries | Read action outcomes | No |
| Metric/log/trace templates | Read bounded results | Read cited results | No |
| Kubernetes status/events | Read allowlisted target data | Read cited status | Validate target |
| Hypothesis generation | Yes, structured | No | No |
| Action proposal | No | Yes, typed only | No |
| Risk classification | No | No | Yes |
| Approval decision | No | No | Validate durable approval |
| Pod recreation | No | No | R1 only, one unhealthy stateless pod |
| AWS mutation | No | No | Forbidden |
| Shell, arbitrary SQL/API | Forbidden | Forbidden | Forbidden |

Both agents share the incident budget and receive distinct, minimized context.
Memory can suggest but never authorize. Tool output is untrusted evidence with a
source, collection time, template version, redaction/truncation flags, and hash.
