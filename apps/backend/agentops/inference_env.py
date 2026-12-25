"""Load local inference credentials without shell evaluation or logging values."""
from __future__ import annotations

import os
from pathlib import Path


def load_inference_env(path: Path | None = None) -> None:
    # Kubernetes injects secrets directly. Offline tests must never read local keys.
    if os.getenv("AGENTOPS_AUTOMATED_TEST", "false").lower() == "true":
        return
    source = path or Path(os.getenv("INFERENCE_ENV_FILE", ".env.openrouter"))
    if not source.is_file():
        return
    allowed = {"GROQ_API_KEY", "OPENROUTER_API_KEY", "GROQ_FREE_TIER_CONFIRMED"}
    for raw in source.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = (part.strip() for part in line.split("=", 1))
        if name not in allowed:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if value:
            os.environ.setdefault(name, value)
