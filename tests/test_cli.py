from __future__ import annotations

import platform
import re
import shutil
import socket

import httpx

from privvision.engine.cli import _tesseract_install_command, main
from privvision.engine.config import load_or_create_token


def free_port():
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def test_pair_configures_exact_extension_origin_and_token(tmp_path, capsys):
    extension_id = "d" * 32
    assert main(["pair", "--config-dir", str(tmp_path), "--extension-id", extension_id]) == 0
    output = capsys.readouterr().out
    token = re.search(r"Pairing token: ([A-Za-z0-9_-]+)", output).group(1)
    assert len(token) >= 40
    assert (tmp_path / "extension-id").read_text() == extension_id
    assert load_or_create_token(tmp_path) == token


def test_start_status_stop_and_logs_do_not_contain_request_pii(tmp_path, capsys, monkeypatch):
    port = free_port()
    extension_id = "e" * 32
    assert main(["pair", "--config-dir", str(tmp_path), "--extension-id", extension_id]) == 0
    capsys.readouterr()
    token = load_or_create_token(tmp_path)
    (tmp_path / "pairing-token").write_text(token, encoding="ascii")
    (tmp_path / "pairing-token").chmod(0o600)
    monkeypatch.setattr(
        "privvision.engine.cli._token_for",
        lambda _config_dir: token,
    )
    assert main(["start", "--config-dir", str(tmp_path), "--port", str(port)]) == 0
    secret = "local.private@example.test"
    assert main(["status", "--config-dir", str(tmp_path), "--port", str(port)]) == 0
    try:
        origin = f"chrome-extension://{extension_id}"
        allowed = httpx.options(
            f"http://127.0.0.1:{port}/v1/health",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )
        denied = httpx.options(
            f"http://127.0.0.1:{port}/v1/health",
            headers={"Origin": "https://attacker.example", "Access-Control-Request-Method": "GET"},
        )
        assert allowed.headers.get("access-control-allow-origin") == origin
        assert "access-control-allow-origin" not in denied.headers

        response = httpx.post(
            f"http://127.0.0.1:{port}/v1/analyze/dom",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "url": "https://example.test/",
                "viewport": {"w": 100, "h": 40, "dpr": 1, "scrollX": 0, "scrollY": 0},
                "dom": {
                    "nodes": [{"text": secret, "box": {"x": 1, "y": 2, "w": 80, "h": 10}}],
                    "opaque": [],
                    "inputs": [],
                },
                "settings": {
                    "mode": "mask",
                    "threshold": 0.55,
                    "categories": ["emails"],
                    "redaction_style": "black",
                },
            },
            timeout=5,
        )
        assert response.status_code == 200
        assert secret not in response.text
    finally:
        assert main(["stop", "--config-dir", str(tmp_path)]) == 0
    assert secret not in (tmp_path / "engine.log").read_text(encoding="utf-8")


def test_doctor_reports_runtime_checks_and_repair_commands(tmp_path, capsys):
    assert main([
        "doctor",
        "--config-dir",
        str(tmp_path),
        "--model-dir",
        str(tmp_path / "models"),
        "--port",
        str(free_port()),
    ]) == 0
    output = capsys.readouterr().out
    assert "OK OCR: active backend rapidocr" in output
    if shutil.which("tesseract"):
        assert "OK OCR fallback: tesseract" in output
    else:
        assert "INFO OCR fallback: Tesseract is optional" in output
        assert _tesseract_install_command() in output
    assert "OK port: 127.0.0.1:" in output
    assert "OK face detection: yunet model loaded and CPU inference verified" in output
    if platform.system() == "Linux":
        assert "Chromium runtime repair" in output
