from __future__ import annotations

import os
import secrets
import warnings
from pathlib import Path

import keyring
from keyring.errors import KeyringError
from platformdirs import user_config_path, user_data_path

_KEYRING_SERVICE = "PrivVision"


def config_dir() -> Path:
    configured = os.environ.get("PRIVVISION_CONFIG_DIR")
    if configured:
        return Path(configured).expanduser()
    return Path(user_config_path("privvision", appauthor=False))


def data_dir() -> Path:
    return Path(user_data_path("privvision", appauthor=False))


def _validate_token(token: str, token_file: Path) -> str:
    if len(token) < 32:
        raise RuntimeError(f"Invalid pairing token file: {token_file}")
    return token


def _load_or_create_file_token(token_file: Path, initial_token: str | None = None) -> str:
    try:
        token = token_file.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        token = initial_token or secrets.token_urlsafe(32)
        try:
            descriptor = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            token = token_file.read_text(encoding="ascii").strip()
        else:
            with os.fdopen(descriptor, "w", encoding="ascii") as output:
                output.write(token)
    if os.name != "nt":
        token_file.chmod(0o600)
    return _validate_token(token, token_file)


def load_or_create_token(directory: Path) -> str:
    directory = directory.expanduser()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    token_file = directory / "pairing-token"
    account = str(directory.resolve())
    token: str | None = None
    try:
        token = keyring.get_password(_KEYRING_SERVICE, account)
        if token is not None:
            token = _validate_token(token, token_file)
            token_file.unlink(missing_ok=True)
            return token

        try:
            token = token_file.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            token = secrets.token_urlsafe(32)
        else:
            token = _validate_token(token, token_file)
        keyring.set_password(_KEYRING_SERVICE, account, token)
        token_file.unlink(missing_ok=True)
        return token
    except KeyringError as error:
        warnings.warn(
            "The OS keyring is unavailable; storing the pairing token in a "
            f"local fallback file ({type(error).__name__}).",
            RuntimeWarning,
            stacklevel=2,
        )
        return _load_or_create_file_token(token_file, token)
