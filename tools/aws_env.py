"""Strict loader for the ignored temporary AWS environment file."""

from __future__ import annotations

import os
from pathlib import Path


REQUIRED_AWS_ENV_VARS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_DEFAULT_REGION",
)
DEFAULT_AWS_REGION = "us-east-1"

AWS_ENV_ALIASES = {
    "aws_access_key_id": "AWS_ACCESS_KEY_ID",
    "aws_secret_access_key": "AWS_SECRET_ACCESS_KEY",
    "aws_session_token": "AWS_SESSION_TOKEN",
    "aws_region": "AWS_DEFAULT_REGION",
    "AWS_REGION": "AWS_DEFAULT_REGION",
}


def load_aws_env_file(path: Path) -> None:
    """Load allowlisted AWS variables without logging credential values."""
    if not path.is_file():
        raise ValueError(
            f"AWS environment file not found: {path}. Copy .env.aws.example to "
            ".env.aws and populate it outside chat."
        )

    loaded: set[str] = set()
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"Invalid environment entry in {path}; expected NAME=VALUE")
        name, value = (part.strip() for part in line.split("=", 1))
        name = AWS_ENV_ALIASES.get(name, name)
        if name not in REQUIRED_AWS_ENV_VARS:
            raise ValueError(f"Unexpected variable {name!r} in {path}")
        if name in loaded:
            raise ValueError(f"Duplicate variable {name!r} in {path}")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if not value or value.startswith("REPLACE_WITH_"):
            raise ValueError(f"Variable {name!r} is missing or still a placeholder")
        os.environ[name] = value
        loaded.add(name)

    if "AWS_DEFAULT_REGION" not in loaded:
        os.environ["AWS_DEFAULT_REGION"] = DEFAULT_AWS_REGION
        loaded.add("AWS_DEFAULT_REGION")

    missing = sorted(set(REQUIRED_AWS_ENV_VARS) - loaded)
    if missing:
        raise ValueError(f"Missing required AWS variables: {', '.join(missing)}")
