from __future__ import annotations

import argparse
import os
import re
import signal
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import config_dir as default_config_dir, load_or_create_token
from .config import data_dir
from .face import YuNetFaceBackend, ensure_yunet_model
from .ocr import get_default_ocr_service

_EXTENSION_ID = re.compile(r"^[a-p]{32}$")


def _port_available(port: int) -> bool:
    with socket.socket() as connection:
        return connection.connect_ex(("127.0.0.1", port)) != 0


def _token_for(config_dir: Path) -> str:
    return load_or_create_token(config_dir)


def _health(port: int, config_dir: Path) -> bool:
    token_file = config_dir / "pairing-token"
    if not token_file.exists():
        return False
    try:
        token = token_file.read_text(encoding="ascii").strip()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/health",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(request, timeout=1) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError, ValueError):
        return False


def _configure_process(config_dir: Path) -> None:
    os.environ["PRIVVISION_CONFIG_DIR"] = str(config_dir)
    extension_id_path = config_dir / "extension-id"
    if extension_id_path.exists():
        os.environ["PRIVVISION_EXTENSION_ID"] = extension_id_path.read_text(encoding="ascii").strip()


def _pid_file(config_dir: Path) -> Path:
    return config_dir / "engine.pid"


def _process_matches(pid: int) -> bool:
    command_line = Path(f"/proc/{pid}/cmdline")
    try:
        arguments = command_line.read_bytes().split(b"\0")
    except OSError:
        return False
    return (
        b"privvision.engine.cli" in arguments
        and b"_serve" in arguments
    )


def _serve(port: int, config_dir: Path) -> int:
    _configure_process(config_dir)
    import uvicorn

    try:
        uvicorn.run(
            "privvision.engine.app:app",
            host="127.0.0.1",
            port=port,
            access_log=False,
            log_level="info",
        )
        return 0
    finally:
        pid_path = _pid_file(config_dir)
        try:
            if pid_path.read_text().strip() == str(os.getpid()):
                pid_path.unlink()
        except FileNotFoundError:
            pass


def _start(port: int, config_dir: Path, background: bool) -> int:
    if not 1 <= port <= 65535:
        print("Port must be between 1 and 65535.", file=sys.stderr)
        return 2
    _token_for(config_dir)
    if not _port_available(port):
        if _health(port, config_dir):
            print(f"PrivVision is already running on http://127.0.0.1:{port}.")
            return 0
        print(f"Port {port} is already in use on 127.0.0.1.", file=sys.stderr)
        return 1
    if not background:
        return _serve(port, config_dir)

    log_path = config_dir / "engine.log"
    command = [
        sys.executable,
        "-m",
        "privvision.engine.cli",
        "_serve",
        "--port",
        str(port),
        "--config-dir",
        str(config_dir),
    ]
    environment = os.environ.copy()
    environment["PRIVVISION_CONFIG_DIR"] = str(config_dir)
    extension_id_path = config_dir / "extension-id"
    if extension_id_path.exists():
        environment["PRIVVISION_EXTENSION_ID"] = extension_id_path.read_text(encoding="ascii").strip()
    with log_path.open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    pid_path = _pid_file(config_dir)
    pid_path.write_text(str(process.pid), encoding="ascii")
    pid_path.chmod(0o600)
    for _ in range(50):
        if process.poll() is not None:
            print(f"PrivVision failed to start. Check {log_path}.", file=sys.stderr)
            return 1
        if _health(port, config_dir):
            print(f"PrivVision is running on http://127.0.0.1:{port} (pid {process.pid}).")
            return 0
        time.sleep(0.1)
    print(f"PrivVision did not become ready. Check {log_path}.", file=sys.stderr)
    return 1


def _stop(config_dir: Path) -> int:
    pid_path = _pid_file(config_dir)
    try:
        pid = int(pid_path.read_text(encoding="ascii").strip())
    except (FileNotFoundError, ValueError):
        print("No managed PrivVision engine process is running.")
        return 0
    if not _process_matches(pid):
        pid_path.unlink(missing_ok=True)
        print("The saved process is no longer a PrivVision engine.")
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        if not _process_matches(pid):
            pid_path.unlink(missing_ok=True)
            print("PrivVision stopped.")
            return 0
        time.sleep(0.1)
    print("PrivVision did not stop in time; inspect the engine process.", file=sys.stderr)
    return 1


def _status(port: int, config_dir: Path) -> int:
    if _health(port, config_dir):
        print(f"PrivVision is healthy on http://127.0.0.1:{port}.")
        return 0
    if _port_available(port):
        print("PrivVision is stopped.")
    else:
        print(f"Port {port} is occupied, but it is not the paired PrivVision engine.")
    return 1


def _pair(config_dir: Path, extension_id: str | None) -> int:
    config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = _token_for(config_dir)
    if extension_id is None and sys.stdin.isatty():
        extension_id = input("Chrome extension ID (from chrome://extensions; optional): ").strip() or None
    if extension_id:
        if not _EXTENSION_ID.fullmatch(extension_id):
            print("Extension ID must be the 32-character ID shown in chrome://extensions.", file=sys.stderr)
            return 2
        path = config_dir / "extension-id"
        path.write_text(extension_id, encoding="ascii")
        path.chmod(0o600)
        print("Extension origin paired. Restart the engine if it is already running.")
    else:
        print("No extension origin configured. Pass --extension-id before pairing from the extension.")
    print(f"Pairing token: {token}")
    return 0


def _doctor(port: int, config_dir: Path, model_dir: Path) -> int:
    problems = 0
    ocr_backend = get_default_ocr_service()
    active_ocr = ocr_backend.active_backend
    if active_ocr:
        print(f"OK OCR: active backend {active_ocr.name}")
        if ocr_backend.fallback_backend:
            print(f"OK OCR fallback: {ocr_backend.fallback_backend.name}")
        elif active_ocr.name != "rapidocr":
            print(
                "UNAVAILABLE OCR fallback: RapidOCR could not start; "
                "install the core packages again or inspect startup diagnostics."
            )
        else:
            print(
                "INFO OCR fallback: Tesseract is optional; install with "
                "`sudo apt install tesseract-ocr` to enable it."
            )
    else:
        print(
            "MISSING OCR: install RapidOCR with `pip install -e .` "
            "or install Tesseract with `sudo apt install tesseract-ocr`."
        )
        problems += 1

    if active_ocr and active_ocr.name == "tesseract":
        tesseract = shutil.which("tesseract")
        try:
            if tesseract is None:
                raise OSError("Tesseract executable is missing")
            version = subprocess.run(
                [tesseract, "--version"],
                check=True,
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout.splitlines()[0]
            print(f"INFO OCR version: {version}")
        except (OSError, subprocess.SubprocessError, IndexError):
            print("WARN OCR: Tesseract could not be queried.")
            problems += 1

    browser = next(
        (shutil.which(name) for name in ("chromium", "chromium-browser", "google-chrome") if shutil.which(name)),
        None,
    )
    if browser:
        print(f"OK browser: {browser}")
    else:
        print("WARN browser: Chromium is not installed. Kubuntu: sudo apt install chromium")

    try:
        model_path = ensure_yunet_model(model_dir)
        backend = YuNetFaceBackend(model_path)
        print(f"OK face detection: {backend.name} model verified in {model_dir}")
    except ImportError:
        print("UNAVAILABLE face detection: install with: pip install 'privvision[face]'")
    except RuntimeError as error:
        print(f"UNAVAILABLE face detection: {error}")
        problems += 1

    if _port_available(port):
        print(f"OK port: 127.0.0.1:{port} is available")
    elif _health(port, config_dir):
        print(f"OK port: PrivVision is responding on 127.0.0.1:{port}")
    else:
        print(f"BUSY port: 127.0.0.1:{port} is occupied by another process")
        problems += 1

    print(f"Config: {config_dir}")
    print(
        "Chromium runtime repair (if it fails to launch): "
        "sudo apt install libnss3 libatk1.0-0 libatk-bridge2.0-0 libx11-xcb1 "
        "libxcomposite1 libxdamage1 libxrandr2 libgbm1 libasound2"
    )
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    config_dir = default_config_dir()
    default_port = int(os.environ.get("PRIVVISION_PORT", "8765"))
    parser = argparse.ArgumentParser(prog="privvision-engine")
    parser.add_argument("--version", action="version", version="privvision-engine 0.1.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    start_parser = subparsers.add_parser("start", help="start the loopback engine (in the background)")
    start_parser.add_argument("--port", type=int, default=default_port)
    start_parser.add_argument("--foreground", action="store_true", help="run in the current terminal (for systemd)")
    start_parser.add_argument("--config-dir", type=Path, default=config_dir)

    stop_parser = subparsers.add_parser("stop", help="stop a background engine started by this CLI")
    stop_parser.add_argument("--config-dir", type=Path, default=config_dir)

    status_parser = subparsers.add_parser("status", help="check the paired engine and its port")
    status_parser.add_argument("--port", type=int, default=default_port)
    status_parser.add_argument("--config-dir", type=Path, default=config_dir)

    pair_parser = subparsers.add_parser("pair", help="show the token and optionally authorize an extension ID")
    pair_parser.add_argument("--extension-id")
    pair_parser.add_argument("--config-dir", type=Path, default=config_dir)

    doctor_parser = subparsers.add_parser("doctor", help="check local runtime dependencies")
    doctor_parser.add_argument("--port", type=int, default=default_port)
    doctor_parser.add_argument("--config-dir", type=Path, default=config_dir)
    doctor_parser.add_argument("--model-dir", type=Path, default=data_dir() / "models")

    serve_parser = subparsers.add_parser("_serve", help=argparse.SUPPRESS)
    serve_parser.add_argument("--port", type=int, required=True)
    serve_parser.add_argument("--config-dir", type=Path, required=True)

    arguments = parser.parse_args(argv)
    if arguments.command == "start":
        return _start(arguments.port, arguments.config_dir, background=not arguments.foreground)
    if arguments.command == "stop":
        return _stop(arguments.config_dir)
    if arguments.command == "status":
        return _status(arguments.port, arguments.config_dir)
    if arguments.command == "pair":
        return _pair(arguments.config_dir, arguments.extension_id)
    if arguments.command == "doctor":
        return _doctor(arguments.port, arguments.config_dir, arguments.model_dir)
    return _serve(arguments.port, arguments.config_dir)


if __name__ == "__main__":
    raise SystemExit(main())
