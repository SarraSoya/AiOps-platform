from __future__ import annotations

import signal
import time

import httpx

from .config import settings, validate_runtime_settings
from .incidents import intake_events
from .instrumentation import configure_structured_logging, configure_worker_opentelemetry, start_metrics_server


stopping = False


def stop(*_: object) -> None:
    global stopping
    stopping = True


def process_one() -> bool:
    with httpx.Client(timeout=25) as client:
        response = client.post(f"{settings.object_broker_url}/incident-queue/receive")
        response.raise_for_status()
        message = response.json()
        if not message:
            return False
        # Alertmanager may batch multiple independent alerts in one delivery.
        # Validate and persist every source signal before acknowledging the queue item.
        intake_events(message["event"])
        acknowledgement = client.post(
            f"{settings.object_broker_url}/incident-queue/ack",
            json={"receipt_handle": message["receipt_handle"]},
        )
        acknowledgement.raise_for_status()
        return True


def main() -> None:
    validate_runtime_settings()
    configure_structured_logging()
    configure_worker_opentelemetry("incident-intake")
    start_metrics_server()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        try:
            if not process_one():
                time.sleep(2)
        except Exception:
            time.sleep(5)


if __name__ == "__main__":
    main()
