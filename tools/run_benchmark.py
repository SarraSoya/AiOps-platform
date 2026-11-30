from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "backend"))

from agentops.benchmark import run_suite  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--output", default="artifacts/benchmark/offline-replay.json")
    args = parser.parse_args()
    if args.seeds < 1 or args.seeds > 100:
        raise SystemExit("seeds must be between 1 and 100")
    report = run_suite(ROOT / "config" / "benchmark-scenarios.json", range(args.seeds))
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"output": str(output), "runs": len(report["results"]), "external_cost_usd": 0}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
