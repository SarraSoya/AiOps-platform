# AgentOps Phase 1 web application

The React UI supports document upload, live ingestion status, streamed grounded
questions and answers, citations, and API health. Nginx serves the built assets
and proxies `/api` to the FastAPI service without buffering SSE responses.
