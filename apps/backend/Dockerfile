FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
RUN useradd --create-home --uid 10001 agentops
COPY requirements.txt .
RUN pip install --requirement requirements.txt
COPY agentops ./agentops
COPY migrations ./migrations
COPY tests ./tests
USER agentops
EXPOSE 8080 8081
CMD ["uvicorn", "agentops.main:app", "--host", "0.0.0.0", "--port", "8080"]

