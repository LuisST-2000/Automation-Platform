import json
import os
import re
from pathlib import Path

from dotenv import dotenv_values


def read_json(path: Path) -> dict:
    value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {Path(path).name}.")
    return value


def identifier(value, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", value):
        raise ValueError(
            f"{label} must start with a lowercase letter and contain only letters, digits, - or _."
        )
    return value


def load_environment(env_path: Path) -> dict:
    environment = {
        key: value
        for key, value in dotenv_values(Path(env_path), encoding="utf-8-sig").items()
        if value is not None
    }
    environment.update(os.environ)
    return environment
