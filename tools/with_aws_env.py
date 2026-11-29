"""Run a command with credentials loaded from the ignored .env.aws file.

Examples:
    python tools/with_aws_env.py aws sts get-caller-identity
    python tools/with_aws_env.py terraform plan
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from aws_env import load_aws_env_file


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.aws")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    command = args.command
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("A command is required.", file=sys.stderr)
        return 2

    try:
        load_aws_env_file(Path(args.env_file))
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    try:
        completed = subprocess.run(command, env=os.environ.copy(), check=False)
    except FileNotFoundError:
        print(f"Command not found: {command[0]}", file=sys.stderr)
        return 127
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
