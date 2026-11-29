from __future__ import annotations

import signal
import time

from .config import settings
from .db import claim_job, complete_job, document_for_job, fail_job, migrate
from .object_store import BrokerObjectStore


stopping = False


def request_stop(*_: object) -> None:
    global stopping
    stopping = True


def process_one() -> bool:
    job = claim_job(settings.worker_id, settings.lease_seconds)
    if not job:
        return False
    try:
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

