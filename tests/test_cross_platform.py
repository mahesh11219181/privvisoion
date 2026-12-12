from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest
from keyring.errors import NoKeyringError

from privvision.engine import autostart, cli, config, tray


def test_pairing_token_uses_keyring_and_migrates_legacy_file(tmp_path, monkeypatch):
    legacy = tmp_path / "pairing-token"
    legacy.write_text("legacy-token-value-with-more-than-32-characters", encoding="ascii")
    values = {}

    def get_password(service, account):
        return values.get((service, account))

    def set_password(service, account, value):
        values[(service, account)] = value

    monkeypatch.setattr(config.keyring, "get_password", get_password)
    monkeypatch.setattr(config.keyring, "set_password", set_password)

    token = config.load_or_create_token(tmp_path)

    assert token == "legacy-token-value-with-more-than-32-characters"
    assert not legacy.exists()
    assert config.load_or_create_token(tmp_path) == token
    fresh_directory = tmp_path / "fresh"
    fresh_token = config.load_or_create_token(fresh_directory)
    assert values[("PrivVision", str(fresh_directory.resolve()))] == fresh_token
    assert not (fresh_directory / "pairing-token").exists()


def test_pairing_token_falls_back_to_local_file_without_keyring(tmp_path, monkeypatch):
    def unavailable(*_args):
        raise NoKeyringError("test has no OS credential store")

    monkeypatch.setattr(config.keyring, "get_password", unavailable)
    monkeypatch.setattr(config.keyring, "set_password", unavailable)

    with pytest.warns(RuntimeWarning, match="OS keyring is unavailable"):
        token = config.load_or_create_token(tmp_path)

    assert len(token) >= 40
    assert (tmp_path / "pairing-token").read_text(encoding="ascii") == token
    if os.name != "nt":
        assert (tmp_path / "pairing-token").stat().st_mode & 0o077 == 0


def test_systemd_autostart_writes_user_unit_and_controls_service(tmp_path, monkeypatch):
    calls = []

    def run(arguments, **_kwargs):
        calls.append(arguments)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(autostart.subprocess, "run", run)
    monkeypatch.setattr(autostart.sys, "executable", "/usr/bin/python3")
    config_dir = PurePosixPath("/home/test-user/PrivVision config % sign")
    manager = autostart.SystemdAutostart(config_dir, tmp_path / "systemd")

    manager.install()
    unit = manager.unit_path.read_text(encoding="utf-8")
    expected_execstart = (
        'ExecStart="/usr/bin/python3" "-m" "privvision.engine.cli" '
        '"start" "--foreground" "--config-dir" '
        '"/home/test-user/PrivVision config %% sign"'
    )
    assert expected_execstart in unit
    assert calls[-1] == [
        "systemctl",
        "--user",
        "enable",
        "--now",
        "privvision.service",
    ]
    assert manager.is_installed()
    manager.remove()
    assert not manager.unit_path.exists()


def test_launchd_autostart_writes_a_user_agent_plist(tmp_path, monkeypatch):
    calls = []

    def run(arguments, **_kwargs):
        calls.append(arguments)
        return SimpleNamespace(returncode=1 if arguments[1] == "print" else 0)

    monkeypatch.setattr(autostart.subprocess, "run", run)
    plist = tmp_path / "LaunchAgents" / "com.privvision.engine.plist"
    manager = autostart.LaunchdAutostart(tmp_path / "config", plist)

    manager.install()

    with plist.open("rb") as source:
        definition = plistlib.load(source)
    assert definition["Label"] == "com.privvision.engine"
    assert definition["ProgramArguments"][-2:] == ["--config-dir", str(tmp_path / "config")]
    assert calls[-1][1] == "bootstrap"


def test_task_scheduler_autostart_quotes_windows_command(tmp_path, monkeypatch):
    calls = []

    def run(arguments, **_kwargs):
        calls.append(arguments)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(autostart.subprocess, "run", run)
    manager = autostart.TaskSchedulerAutostart(tmp_path / "config with spaces")

    manager.install()

    task_command = calls[0][calls[0].index("/TR") + 1]
    assert "privvision.engine.cli" in task_command
    assert f'"{tmp_path / "config with spaces"}"' in task_command
    assert manager.is_installed()


def test_autostart_backend_selects_native_implementation(tmp_path):
    assert isinstance(autostart.autostart_backend(tmp_path, "linux"), autostart.SystemdAutostart)
    assert isinstance(autostart.autostart_backend(tmp_path, "darwin"), autostart.LaunchdAutostart)
    assert isinstance(autostart.autostart_backend(tmp_path, "win32"), autostart.TaskSchedulerAutostart)


def test_autostart_cli_dispatches_native_backend(tmp_path, monkeypatch, capsys):
    class FakeBackend:
        def install(self):
            pass

        def remove(self):
            pass

        def is_installed(self):
            return True

    monkeypatch.setattr(cli, "autostart_backend", lambda _config: FakeBackend())

    assert cli.main(["autostart", "--config-dir", str(tmp_path), "status"]) == 0
    assert "autostart is installed" in capsys.readouterr().out


def test_tray_icon_exposes_live_status_and_controls(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_health", lambda _port, _config: True)

    class FakeMenuItem:
        def __init__(self, text, action=None, **kwargs):
            self.text = text
            self.action = action
            self.options = kwargs

    class FakeMenu:
        def __init__(self, *items):
            self.items = items

    class FakeIcon:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.menu = kwargs["menu"]
            self.title = args[2]

        def update_menu(self):
            pass

    fake_pystray = SimpleNamespace(MenuItem=FakeMenuItem, Menu=FakeMenu, Icon=FakeIcon)

    icon = tray.create_tray_icon(fake_pystray, tmp_path, 8765)

    assert icon.title == "PrivVision - Engine: running"
    assert icon.menu.items[0].text(None) == "Engine: running"
    assert [item.text for item in icon.menu.items[1:]] == [
        "Start engine",
        "Stop engine",
        "Quit",
    ]


def test_tray_cli_explains_optional_dependency(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "pystray", None)

    assert cli.main(["tray", "--config-dir", str(tmp_path)]) == 1
    assert "install it with" in capsys.readouterr().err


def test_config_directory_override_expands_user_home(tmp_path, monkeypatch):
    configured = tmp_path / "custom"
    monkeypatch.setenv("PRIVVISION_CONFIG_DIR", str(configured))

    assert config.config_dir() == Path(configured)


def test_doctor_finds_chrome_in_standard_windows_install_directory(tmp_path, monkeypatch):
    root = tmp_path / "Program Files"
    chrome = root / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.touch()
    monkeypatch.setattr(cli.platform, "system", lambda: "Windows")
    monkeypatch.setattr(cli.shutil, "which", lambda _name: None)
    monkeypatch.setenv("PROGRAMFILES", str(root))
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "missing-x86"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))

    assert cli._browser_executable() == str(chrome)
