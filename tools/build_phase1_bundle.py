"""Build a deterministic, whitelisted Phase 1 deployment bundle."""

from __future__ import annotations

import argparse
import hashlib
import os
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    ROOT / "apps" / "backend",
    ROOT / "apps" / "web",
    ROOT / "deploy" / "kubernetes" / "phase1.yaml",
    ROOT / "deploy" / "kubernetes" / "inference-verification.yaml",
    ROOT / "deploy" / "aws" / "bootstrap-phase1.sh",
    ROOT / "deploy" / "aws" / "agentops-chaos-watchdog.sh",
    ROOT / "deploy" / "aws" / "backup-postgres.sh",
    ROOT / "deploy" / "aws" / "restore-postgres.sh",
    ROOT / "deploy" / "chaos",
    ROOT / "infra" / "terraform" / "main.tf",
    ROOT / "infra" / "terraform" / "optional.tf",
    ROOT / "infra" / "terraform" / "ha.tf",
    ROOT / "infra" / "terraform" / "outputs.tf",
    ROOT / "infra" / "terraform" / "variables.tf",
    ROOT / "infra" / "terraform" / "versions.tf",
    ROOT / "config" / "agentops.example.json",
    ROOT / "config" / "benchmark-scenarios.json",
    ROOT / "tests",
    ROOT / "tools" / "run_tests.py",
    ROOT / "tools" / "phase1_acceptance.py",
    ROOT / "tools" / "phase3_acceptance.py",
    ROOT / "tools" / "reindex_embeddings.py",
    ROOT / "tools" / "reset_test_operations.py",
)


def iter_files():
    for source in SOURCES:
        if source.is_file():
            yield source
        else:
            for path in sorted(source.rglob("*")):
                if (
                    path.is_file()
                    and "__pycache__" not in path.parts
                    and "node_modules" not in path.parts
                    and "dist" not in path.parts
                ):
                    yield path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="artifacts/phase1-bundle.zip")
    args = parser.parse_args()
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in iter_files():
            relative = path.relative_to(ROOT).as_posix()
            info = zipfile.ZipInfo(relative, date_time=(2026, 11, 29, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if path.suffix == ".sh" else 0o644) << 16
            archive.writestr(info, path.read_bytes())
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    print(f"{output.resolve()} {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
