"""Dependency-free repository, secret, and zero-cost policy checks."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_PARTS = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    "artifacts",
    "results",
}
TEXT_SUFFIXES = {
    ".env",
    ".example",
    ".json",
    ".md",
    ".py",
    ".ps1",
    ".sh",
    ".tf",
    ".toml",
    ".txt",
    ".yaml",
    ".yml",
}


def tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if result.returncode == 0:
        return [ROOT / item.decode() for item in result.stdout.split(b"\0") if item]
    return [
        path
        for path in ROOT.rglob("*")
        if path.is_file() and not EXCLUDED_PARTS.intersection(path.relative_to(ROOT).parts)
    ]


def text_files() -> list[Path]:
    files: list[Path] = []
    for path in tracked_files():
        if path.name in {".gitignore", ".gitattributes", ".editorconfig"}:
            files.append(path)
        elif path.suffix.lower() in TEXT_SUFFIXES:
            files.append(path)
    return files


def check_adr_index(errors: list[str]) -> None:
    index_path = ROOT / "docs" / "architecture" / "README.md"
    index = index_path.read_text(encoding="utf-8")
    for path in sorted((ROOT / "docs" / "architecture" / "adrs").glob("ADR-*.md")):
        text = path.read_text(encoding="utf-8")
        if f"adrs/{path.name}" not in index:
            errors.append(f"{path.relative_to(ROOT)} is missing from the ADR index")
        status = re.search(r"^- Status: (.+)$", text, flags=re.MULTILINE)
        if status is None or not status.group(1).startswith("Accepted"):
            errors.append(f"{path.relative_to(ROOT)} does not have an accepted status")


def check_secrets(errors: list[str]) -> None:
    patterns = {
        "AWS access key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
        "OpenRouter key": re.compile(r"\bsk-or-v1-[A-Za-z0-9_-]{20,}\b"),
        "Groq key": re.compile(r"\bgsk_[A-Za-z0-9_-]{20,}\b"),
        "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    }
    for path in text_files():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(lines, start=1):
            for label, pattern in patterns.items():
                if pattern.search(line):
                    errors.append(f"{path.relative_to(ROOT)}:{number}: possible {label}")


def check_markdown_links(errors: list[str]) -> None:
    link_pattern = re.compile(r"\[[^\]]+\]\((?!https?://|mailto:|#)([^)#]+)(?:#[^)]+)?\)")
    for path in ROOT.joinpath("docs").rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for target in link_pattern.findall(text):
            resolved = (path.parent / target).resolve()
            if not resolved.exists():
                errors.append(f"{path.relative_to(ROOT)}: broken link {target}")


def check_zero_cost_config(errors: list[str]) -> None:
    config_path = ROOT / "config" / "agentops.example.json"
    schema_path = ROOT / "config" / "agentops.schema.json"
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"configuration JSON is invalid: {exc}")
        return

    inference = config.get("inference", {})
    expected_modes = {"mock", "auto_free", "free", "fixed_free"}
    if inference.get("external_budget_usd") != 0:
        errors.append("external inference budget must equal zero")
    if inference.get("allow_paid_fallback") is not False:
        errors.append("paid fallback must be disabled")
    if inference.get("automated_test_mode") != "mock":
        errors.append("automated tests must use mock inference")
    if set(inference.get("allowed_modes", [])) != expected_modes:
        errors.append("inference modes must be exactly mock/auto_free/free/fixed_free")
    router = inference.get("openrouter", {})
    if router.get("auto_model") != "openrouter/auto":
        errors.append("auto-free routing must use openrouter/auto")
    if router.get("free_model") != "openrouter/free":
        errors.append("free fallback must use openrouter/free")
    if router.get("require_free_variant") is not True:
        errors.append("real models must be validated free variants")
    if router.get("require_known_zero_price") is not True:
        errors.append("unknown model pricing must fail closed")
    ceilings = router.get("price_ceiling", {})
    if any(value != 0 for value in ceilings.values()) or len(ceilings) != 3:
        errors.append("all OpenRouter price ceilings must equal zero")


def check_forbidden_architecture_terms(errors: list[str]) -> None:
    forbidden = ("auto_capped", "$0.10 per incident", "$1.00 per day combined")
    for path in ROOT.joinpath("docs", "architecture").rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for term in forbidden:
            if term in text:
                errors.append(f"{path.relative_to(ROOT)}: obsolete inference policy {term}")


def check_local_credential_file(errors: list[str]) -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    if ".env.aws" not in gitignore:
        errors.append(".env.aws is not listed in .gitignore")
    if not (ROOT / ".env.aws.example").exists():
        errors.append(".env.aws.example is missing")
    if not (ROOT / ".git").exists():
        return
    ignored = subprocess.run(
        ["git", "check-ignore", "--quiet", ".env.aws"], cwd=ROOT, check=False
    )
    if ignored.returncode != 0:
        errors.append("Git does not ignore .env.aws")
    tracked = subprocess.run(
        ["git", "ls-files", "--error-unmatch", ".env.aws"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if tracked.returncode == 0:
        errors.append(".env.aws must never be tracked")


def main() -> int:
    errors: list[str] = []
    check_secrets(errors)
    check_markdown_links(errors)
    check_adr_index(errors)
    check_zero_cost_config(errors)
    check_forbidden_architecture_terms(errors)
    check_local_credential_file(errors)
    if errors:
        print("Project checks failed:")
        for error in errors:
            print(f"- {error}")
        return 1
    print("Project checks passed: links, secrets, credentials, and $0 inference policy.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
