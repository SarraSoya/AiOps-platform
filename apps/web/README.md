# AgentOps command-center web application

The responsive React UI provides Overview, RAG Playground, Live Monitoring,
Incident Management, Agent Observatory, Chaos Laboratory, Verified Memory,
Evaluation, and Infrastructure views. All operational values come from backend
read models; unavailable data sources are labelled instead of replaced with
sample values. Nginx serves the built assets and proxies `/api` to FastAPI
without buffering SSE responses.

Verified Memory displays persisted root cause, successful action, target, risk,
execution provenance/result, recovery duration, verification evidence, and the
evidence-derived quality breakdown. Agent Observatory shows the historical
memories actually retrieved and included in each investigation prompt.
