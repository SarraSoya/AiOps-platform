# AgentOps controlled multi-agent architecture

```mermaid
flowchart LR
  cloudWatch["CloudWatch alarms"] --> eventBridge["EventBridge"]
  eventBridge --> incidentQueue["SQS incident queue"]
  incidentQueue --> intake["Transactional intake"]
  intake --> postgres["PostgreSQL and pgvector"]
  postgres --> langGraph["Deterministic LangGraph orchestrator"]
  langGraph --> investigation["Investigation agent"]
  investigation --> typedTools["Typed read-only tools"]
  investigation --> memory["Verified incident memory"]
  investigation --> remediation["Remediation agent"]
  remediation --> policy["Deterministic R0 to R3 policy"]
  policy --> approval["Human approval interrupt"]
  policy --> executor["Bounded Kubernetes executor"]
  approval --> executor
  executor --> verification["Three-window verification"]
  verification --> postgres
  verification --> evidence["Versioned S3 evidence"]
  langGraph -. "sanitized optional traces" .-> langfuse["Langfuse Cloud free tier"]
  typedTools --> awsBroker["Non-agent AWS broker"]
  awsBroker --> cloudWatch
```

## State and authority

```mermaid
stateDiagram-v2
  [*] --> DETECTED
  DETECTED --> TRIAGED
  TRIAGED --> INVESTIGATING
  INVESTIGATING --> DIAGNOSIS_PROPOSED
  INVESTIGATING --> INCONCLUSIVE
  DIAGNOSIS_PROPOSED --> REMEDIATION_PROPOSED
  REMEDIATION_PROPOSED --> AUTO_AUTHORIZED: R1 passes policy
  REMEDIATION_PROPOSED --> AWAITING_APPROVAL: R2
  REMEDIATION_PROPOSED --> ESCALATED: R3 or policy rejection
  AWAITING_APPROVAL --> EXECUTING: valid exact approval
  AWAITING_APPROVAL --> ESCALATED: reject or expiry
  AUTO_AUTHORIZED --> EXECUTING
  EXECUTING --> VERIFYING
  VERIFYING --> RESOLVED: three healthy windows
  VERIFYING --> ROLLED_BACK: failed verification
  ROLLED_BACK --> ESCALATED
  RESOLVED --> [*]
  ESCALATED --> [*]
  INCONCLUSIVE --> [*]
```

LangGraph checkpoints store resumable execution position. PostgreSQL domain
tables store the authoritative incident, evidence, proposal, approval, action,
verification, memory, and audit facts. A checkpoint can be replayed; an audited
side effect cannot be repeated because its action key is unique.
