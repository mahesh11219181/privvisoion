from __future__ import annotations

import base64
import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from privvision.engine.app import create_app
from privvision.engine.face import ensure_yunet_model

FIXTURE = Path(__file__).parent / "fixtures" / "face" / "nasa-astronaut-cernan.jpg"


def test_yunet_detects_and_redacts_a_real_face(tmp_path):
    model_dir = tmp_path / "models"
    model_path = ensure_yunet_model(model_dir)
    assert ensure_yunet_model(model_dir) == model_path

    image = Image.open(FIXTURE).convert("RGB")
    encoded = io.BytesIO()
    image.save(encoded, format="PNG")
    app = create_app(config_dir=tmp_path / "config", model_dir=model_dir)
    client = TestClient(app, client=("127.0.0.1", 9000))
    payload = {
        "url": "https://example.test/portrait",
        "viewport": {
            "w": image.width,
            "h": image.height,
            "dpr": 1,
            "scrollX": 0,
            "scrollY": 0,
        },
        "dom": {"nodes": [], "opaque": [], "inputs": []},
        "screenshot_png_base64": base64.b64encode(encoded.getvalue()).decode("ascii"),
        "settings": {
            "mode": "mask",
            "threshold": 0.55,
            "categories": ["faces"],
            "redaction_style": "black",
        },
    }

    auth = {"Authorization": f"Bearer {app.state.pairing_token}"}
    health = client.get("/v1/health", headers=auth)
    assert health.json()["face_backend"] == "yunet"
    assert health.json()["face_status"] == {"status": "ready", "backend": "yunet"}
    response = client.post(
        "/v1/analyze",
        json=payload,
        headers=auth,
    )

    assert response.status_code == 200
    face = next(item for item in response.json()["detections"] if item["kind"] == "face")
    assert face["sources"] == ["face"]
    assert face["conf"] >= 0.6
    sanitized = Image.open(
        io.BytesIO(base64.b64decode(response.json()["sanitized_png_base64"]))
    )
    center_x = int(face["box"]["x"] + face["box"]["w"] / 2)
    center_y = int(face["box"]["y"] + face["box"]["h"] / 2)
    assert sanitized.getpixel((center_x, center_y)) == (0, 0, 0)


def test_health_reports_face_backend_inference_failure_without_error_details(tmp_path, monkeypatch):
    def fail_backend(_model_dir):
        raise RuntimeError("failure that may contain a local path")

    monkeypatch.setattr("privvision.engine.app.load_face_backend", fail_backend)
    app = create_app(config_dir=tmp_path / "config", model_dir=tmp_path / "models")
    client = TestClient(app, client=("127.0.0.1", 9000))
    response = client.get(
        "/v1/health",
        headers={"Authorization": f"Bearer {app.state.pairing_token}"},
    )

    assert response.status_code == 200
    assert response.json()["face_status"] == {
        "status": "unavailable",
        "reason": "YuNet initialization or inference failed (RuntimeError)",
    }
    assert "local path" not in response.text
