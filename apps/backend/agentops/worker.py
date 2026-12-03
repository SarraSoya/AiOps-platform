from __future__ import annotations

import signal
import time

from .config import settings
from .db import claim_job, complete_job, document_for_job, fail_job, migrate
from .object_store import BrokerObjectStore
from .chaos import ChaosManager


stopping = False


def request_stop(*_: object) -> None:
    global stopping
    stopping = True


def process_one() -> bool:
    job = claim_job(settings.worker_id, settings.lease_seconds)
    if not job:
        return False
    try:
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
    except Exception as error:
        fail_job(job, error)
    return True


def main() -> None:
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    migrate()
    while not stopping:
        if not process_one():
            time.sleep(1)


if __name__ == "__main__":
    main()

