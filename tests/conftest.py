from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_keyring(monkeypatch):
    passwords: dict[tuple[str, str], str] = {}
    monkeypatch.setenv(
        "PYTHON_KEYRING_BACKEND",
        "keyring.backends.null.Keyring",
    )

    def get_password(service: str, account: str) -> str | None:
        return passwords.get((service, account))

    def set_password(service: str, account: str, password: str) -> None:
        passwords[(service, account)] = password

    monkeypatch.setattr("keyring.get_password", get_password)
    monkeypatch.setattr("keyring.set_password", set_password)
