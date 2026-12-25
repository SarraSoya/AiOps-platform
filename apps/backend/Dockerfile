FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
RUN useradd --create-home --uid 10001 agentops
COPY apps/backend/requirements.txt .
RUN pip install --requirement requirements.txt
COPY apps/backend/agentops ./agentops
COPY apps/backend/migrations ./migrations
COPY apps/backend/tests ./tests
COPY tools/reindex_embeddings.py ./tools/reindex_embeddings.py
COPY tools/reset_test_operations.py ./tools/reset_test_operations.py
COPY config/benchmark-scenarios.json ./config/benchmark-scenarios.json
COPY config/workloads.example.json ./config/workloads.json
COPY docs/operations ./docs/operations
USER agentops
EXPOSE 8080 8081
CMD ["uvicorn", "agentops.main:app", "--host", "0.0.0.0", "--port", "8080"]

