from __future__ import annotations

import signal
import time

from .chaos import ChaosManager
from .db import migrate


stopping = False


def stop(*_: object) -> None:
    global stopping
    stopping = True


def main() -> None:
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    migrate()
    manager = ChaosManager()
    while not stopping:
        manager.expire_and_verify()
        time.sleep(2)


if __name__ == "__main__":
    main()
