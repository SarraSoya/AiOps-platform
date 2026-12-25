from __future__ import annotations

import os
import signal
import time
import threading
from contextlib import contextmanager

from .config import settings, validate_runtime_settings
from .db import claim_job, complete_job, document_for_job, fail_job, migrate, renew_job_lease
from .object_store import BrokerObjectStore
from .chaos import ChaosManager
from .instrumentation import (
    INGESTION_BACKLOG,
    INGESTION_JOBS,
    INGESTION_OLDEST_AGE,
    configure_structured_logging,
    configure_worker_opentelemetry,
    start_metrics_server,
)
from .db import connect


stopping = False


def request_stop(*_: object) -> None:
    global stopping
    stopping = True


@contextmanager
def lease_heartbeat(job: dict, lease_seconds: int):
    stopped = threading.Event()

    def renew() -> None:
        interval = max(1.0, lease_seconds / 3)
        while not stopped.wait(interval):
            if not renew_job_lease(job, lease_seconds):
                return

    thread = threading.Thread(target=renew, name=f"ingestion-lease-{job['id']}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(timeout=2)


def process_one() -> bool:
    with connect() as connection:
        backlog = connection.execute(
            "SELECT count(*) AS count, COALESCE(EXTRACT(EPOCH FROM (now()-min(created_at))), 0) AS age "
            "FROM ingestion_jobs WHERE status IN ('pending','retry','processing')"
        ).fetchone()
    service = os.getenv("OTEL_SERVICE_NAME", "ingestion-worker")
    INGESTION_BACKLOG.labels(service).set(int(backlog["count"]))
    INGESTION_OLDEST_AGE.labels(service).set(max(0.0, float(backlog["age"])))
    job = claim_job(settings.worker_id, settings.lease_seconds)
    if not job:
        return False
    try:
        with lease_heartbeat(job, settings.lease_seconds):
            active_fault = ChaosManager().active("ingestion-worker")
            if active_fault and active_fault["manifest"]["fault"] == "ingestion_failure":
                from .incidents import intake_fault_observation
                intake_fault_observation(
                    str(active_fault["id"]), active_fault["manifest"],
                    observation="ingestion job failure observed after claim",
                )
                raise RuntimeError("bounded ingestion worker failure experiment")
            document = document_for_job(job)
            payload = BrokerObjectStore().get(
                str(document["object_key"]), str(document["object_version_id"])
            )
            text = payload.decode("utf-8")
            complete_job(job, text)
            INGESTION_JOBS.labels("completed").inc()
    except Exception as error:
        fail_job(job, error)
        INGESTION_JOBS.labels("failed").inc()
    return True


def main() -> None:
    validate_runtime_settings()
    configure_structured_logging()
    configure_worker_opentelemetry("ingestion-worker")
    start_metrics_server()
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    migrate()
    while not stopping:
        if not process_one():
            time.sleep(1)


if __name__ == "__main__":
    main()

