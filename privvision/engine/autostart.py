from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Protocol

from platformdirs import user_config_path

TASK_NAME = "PrivVision Engine"
LAUNCHD_LABEL = "com.privvision.engine"


class AutostartBackend(Protocol):
    def install(self) -> None: ...

    def remove(self) -> None: ...

    def is_installed(self) -> bool: ...


def _engine_command(config_dir: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "privvision.engine.cli",
        "start",
        "--foreground",
        "--config-dir",
        str(config_dir),
    ]


def _systemd_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


class SystemdAutostart:
    def __init__(self, config_dir: Path, unit_dir: Path | None = None):
        self.config_dir = config_dir
        self.unit_dir = unit_dir or Path(user_config_path("systemd/user", appauthor=False))
        self.unit_path = self.unit_dir / "privvision.service"

    def install(self) -> None:
        self.unit_dir.mkdir(parents=True, exist_ok=True)
        command = " ".join(_systemd_quote(value) for value in _engine_command(self.config_dir))
        self.unit_path.write_text(
            "[Unit]\n"
            "Description=PrivVision local privacy engine\n"
            "After=network.target\n\n"
            "[Service]\n"
            "Type=simple\n"
            f"ExecStart={command}\n"
            "Restart=on-failure\n"
            "RestartSec=3\n"
            "NoNewPrivileges=true\n"
            "PrivateTmp=true\n\n"
            "[Install]\n"
            "WantedBy=default.target\n",
            encoding="utf-8",
        )
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
        subprocess.run(
            ["systemctl", "--user", "enable", "--now", "privvision.service"],
            check=True,
        )

    def remove(self) -> None:
        if self.is_installed():
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", "privvision.service"],
                check=True,
            )
        self.unit_path.unlink(missing_ok=True)
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)

    def is_installed(self) -> bool:
        return subprocess.run(
            ["systemctl", "--user", "is-enabled", "privvision.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0


class LaunchdAutostart:
    def __init__(self, config_dir: Path, plist_path: Path | None = None):
        self.config_dir = config_dir
        self.plist_path = plist_path or Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
        self.domain = f"gui/{os.getuid() if hasattr(os, 'getuid') else 0}"

    def install(self) -> None:
        self.plist_path.parent.mkdir(parents=True, exist_ok=True)
        definition = {
            "Label": LAUNCHD_LABEL,
            "ProgramArguments": _engine_command(self.config_dir),
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
        }
        with self.plist_path.open("wb") as output:
            plistlib.dump(definition, output)
        if not self.is_installed():
            subprocess.run(
                ["launchctl", "bootstrap", self.domain, str(self.plist_path)],
                check=True,
            )

    def remove(self) -> None:
        if self.is_installed():
            subprocess.run(
                ["launchctl", "bootout", f"{self.domain}/{LAUNCHD_LABEL}"],
                check=True,
            )
        self.plist_path.unlink(missing_ok=True)

    def is_installed(self) -> bool:
        return subprocess.run(
            ["launchctl", "print", f"{self.domain}/{LAUNCHD_LABEL}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0


class TaskSchedulerAutostart:
    def __init__(self, config_dir: Path):
        self.config_dir = config_dir

    def install(self) -> None:
        command = subprocess.list2cmdline(_engine_command(self.config_dir))
        subprocess.run(
            [
                "schtasks",
                "/Create",
                "/TN",
                TASK_NAME,
                "/SC",
                "ONLOGON",
                "/TR",
                command,
                "/F",
            ],
            check=True,
        )

    def remove(self) -> None:
        if self.is_installed():
            subprocess.run(
                ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def is_installed(self) -> bool:
        return subprocess.run(
            ["schtasks", "/Query", "/TN", TASK_NAME],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0


def autostart_backend(config_dir: Path, platform: str = sys.platform) -> AutostartBackend:
    if platform == "win32":
        return TaskSchedulerAutostart(config_dir)
    if platform == "darwin":
        return LaunchdAutostart(config_dir)
    if platform.startswith("linux"):
        return SystemdAutostart(config_dir)
    raise ValueError(f"Autostart is not supported on platform {platform!r}")
