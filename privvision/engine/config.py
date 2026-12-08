from __future__ import annotations

import os
import secrets
from pathlib import Path

from platformdirs import user_config_path, user_data_path


def config_dir() -> Path:
    configured = os.environ.get("PRIVVISION_CONFIG_DIR")
    if configured:
        return Path(configured).expanduser()
    return Path(user_config_path("privvision", appauthor=False))


def data_dir() -> Path:
    return Path(user_data_path("privvision", appauthor=False))


def load_or_create_token(directory: Path) -> str:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    token_file = directory / "pairing-token"
    try:
        token = token_file.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        token = secrets.token_urlsafe(32)
        descriptor = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as output:
            output.write(token)
    if len(token) < 32:
        raise RuntimeError(f"Invalid pairing token file: {token_file}")
    token_file.chmod(0o600)
    return token
