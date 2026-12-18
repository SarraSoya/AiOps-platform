"""Run repository and backend unit tests without starting local services."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "backend"))

# Repository tests must remain deterministic and must never download or invoke
# an external inference dependency. Runtime deployments do not set this flag.
os.environ.setdefault("AGENTOPS_AUTOMATED_TEST", "true")


def main() -> int:
    suite = unittest.TestSuite()
    loader = unittest.defaultTestLoader
    suite.addTests(loader.discover(str(ROOT / "tests"), pattern="test_*.py"))
    suite.addTests(
        loader.discover(str(ROOT / "apps" / "backend" / "tests"), pattern="test_unit.py")
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
