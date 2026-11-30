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
COPY config/benchmark-scenarios.json ./config/benchmark-scenarios.json
USER agentops
EXPOSE 8080 8081
CMD ["uvicorn", "agentops.main:app", "--host", "0.0.0.0", "--port", "8080"]

