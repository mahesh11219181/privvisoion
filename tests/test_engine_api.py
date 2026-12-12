from __future__ import annotations

import base64
import io
import json
import logging
import re

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from benchmarks.research_evaluation import _fonts
from privvision.engine.app import create_app
from privvision.engine.config import load_or_create_token

TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{40,}$")
GROUND_TRUTH = "jane.private@example.test"


def fixture_font(size: int):
    for font_path in _fonts():
        if font_path:
            try:
                return ImageFont.truetype(font_path, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def make_client(tmp_path, extension_id="a" * 32):
    app = create_app(config_dir=tmp_path, extension_id=extension_id)
    token = app.state.pairing_token
    client = TestClient(app, client=("127.0.0.1", 9000))
    return app, client, token


def png_base64() -> str:
    image = Image.new("RGB", (240, 100), "white")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return base64.b64encode(output.getvalue()).decode("ascii")


def image_with_text_base64() -> str:
    image = Image.new("RGB", (1000, 220), "white")
    font = fixture_font(36)
    draw = ImageDraw.Draw(image)
    draw.text((20, 20), GROUND_TRUTH, font=font, fill="black")
    draw.text((20, 90), "Enrollment: July 2024", font=font, fill="black")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return base64.b64encode(output.getvalue()).decode("ascii")


def request_body(text=GROUND_TRUTH):
    return {
        "url": "https://example.test/",
        "viewport": {"w": 240, "h": 100, "dpr": 1, "scrollX": 0, "scrollY": 0},
        "dom": {
            "nodes": [{"text": text, "box": {"x": 4, "y": 5, "w": 180, "h": 20}}],
            "opaque": [],
            "inputs": [],
        },
        "screenshot_png_base64": png_base64(),
        "settings": {
            "mode": "mask",
            "threshold": 0.55,
            "categories": ["emails", "phones", "ids", "documents", "account_numbers"],
            "redaction_style": "black",
        },
    }


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_token_created_and_required_for_api(tmp_path):
    _, client, token = make_client(tmp_path)
    assert TOKEN_PATTERN.fullmatch(token)
    assert load_or_create_token(tmp_path) == token

    assert client.get("/v1/health").status_code == 401
    assert client.get("/v1/health", headers=headers("incorrect")).status_code == 401
    health = client.get("/v1/health", headers=headers(token)).json()
    assert health["ocr_ok"] is True
    assert health["models"]["ocr"] == "rapidocr"
    assert health["models"]["ocr_fallback"] in (None, "tesseract")


def test_analyze_returns_redacted_text_and_hmac_not_raw_pii(tmp_path):
    _, client, token = make_client(tmp_path)
    response = client.post("/v1/analyze", json=request_body(), headers=headers(token))
    assert response.status_code == 200
    content = response.text
    assert GROUND_TRUTH not in content
    payload = response.json()
    assert payload["safe_text"] == ["[EMAIL]"]
    assert payload["detections"][0]["kind"] == "email"
    assert payload["detections"][0]["sources"] == ["dom"]
    assert re.fullmatch(r"[a-f0-9]{64}", payload["detections"][0]["text_hash"])
    sanitized = Image.open(io.BytesIO(base64.b64decode(payload["sanitized_png_base64"])))
    assert sanitized.size == (240, 100)


def test_observe_omits_detection_metadata_and_preserves_ordinary_text(tmp_path):
    _, client, token = make_client(tmp_path)
    body = request_body("Enrollment: July 2024 and " + GROUND_TRUTH)
    response = client.post("/v1/observe", json=body, headers=headers(token))
    assert response.status_code == 200
    assert GROUND_TRUTH not in response.text
    payload = response.json()
    assert "detections" not in payload
    assert payload["safe_text"] == ["Enrollment: July 2024 and [EMAIL]"]


def test_observe_stays_sanitized_when_ui_mode_is_off(tmp_path):
    _, client, token = make_client(tmp_path)
    body = request_body()
    body["settings"]["mode"] = "off"
    response = client.post("/v1/observe", json=body, headers=headers(token))
    assert response.status_code == 200
    assert GROUND_TRUTH not in response.text
    assert response.json()["safe_text"] == ["[EMAIL]"]


def test_unselected_categories_are_still_sanitized_in_every_response(tmp_path):
    _, client, token = make_client(tmp_path)
    body = request_body()
    body["settings"]["categories"] = ["names"]

    dom_response = client.post(
        "/v1/analyze/dom",
        json={key: body[key] for key in ("url", "viewport", "dom", "settings")},
        headers=headers(token),
    )
    assert dom_response.status_code == 200
    assert GROUND_TRUTH not in dom_response.text
    assert dom_response.json()["safe_text"] == ["[EMAIL]"]
    assert dom_response.json()["detections"] == []

    observe_response = client.post("/v1/observe", json=body, headers=headers(token))
    assert observe_response.status_code == 200
    assert GROUND_TRUTH not in observe_response.text
    assert observe_response.json()["safe_text"] == ["[EMAIL]"]
    image = Image.open(io.BytesIO(base64.b64decode(observe_response.json()["sanitized_png_base64"])))
    assert image.getpixel((4, 5)) == (0, 0, 0)


def test_dom_boxes_are_scaled_to_screenshot_pixels(tmp_path):
    _, client, token = make_client(tmp_path)
    body = request_body()
    body["viewport"]["dpr"] = 2
    body["dom"]["nodes"][0]["box"] = {"x": 4, "y": 5, "w": 30, "h": 10}
    response = client.post("/v1/analyze", json=body, headers=headers(token))
    assert response.status_code == 200
    detection = response.json()["detections"][0]
    assert detection["box"] == {"x": 8, "y": 10, "w": 60, "h": 20}
    image = Image.open(io.BytesIO(base64.b64decode(response.json()["sanitized_png_base64"])))
    assert image.getpixel((8, 10)) == (0, 0, 0)


def test_dom_detection_uses_word_range_box_not_text_node_box(tmp_path):
    _, client, token = make_client(tmp_path)
    body = request_body("")
    text = f"Email: {GROUND_TRUTH} is private"
    start = text.index(GROUND_TRUTH)
    body["dom"]["nodes"] = [{
        "text": text,
        "box": {"x": 0, "y": 2, "w": 360, "h": 24},
        "spans": [{
            "start": start,
            "end": start + len(GROUND_TRUTH),
            "box": {"x": 76, "y": 4, "w": 188, "h": 18},
        }],
    }]
    dom_request = {key: body[key] for key in ("url", "viewport", "dom", "settings")}

    response = client.post("/v1/analyze/dom", json=dom_request, headers=headers(token))

    assert response.status_code == 200
    assert GROUND_TRUTH not in response.text
    assert response.json()["detections"][0]["box"] == {
        "x": 76,
        "y": 4,
        "w": 188,
        "h": 18,
    }


def test_indian_pan_and_aadhaar_formats_are_redacted(tmp_path):
    _, client, token = make_client(tmp_path)
    pan = "ABCDE1234F"
    aadhaar = "234567890123"
    body = request_body(f"PAN: {pan}; Aadhaar: {aadhaar}")
    dom_request = {key: body[key] for key in ("url", "viewport", "dom", "settings")}

    response = client.post(
        "/v1/analyze/dom",
        json=dom_request,
        headers=headers(token),
    )

    assert response.status_code == 200
    assert pan not in response.text
    assert aadhaar not in response.text
    assert {item["kind"] for item in response.json()["detections"]} == {
        "id",
        "account_number",
    }


def test_visual_ocr_redacts_sensitive_text_and_keeps_ordinary_text(tmp_path):
    _, client, token = make_client(tmp_path)
    body = request_body("")
    body["dom"]["nodes"] = []
    body["screenshot_png_base64"] = image_with_text_base64()
    body["viewport"].update({"w": 1000, "h": 220})
    response = client.post("/v1/observe", json=body, headers=headers(token))
    assert response.status_code == 200
    observation = response.json()
    assert GROUND_TRUTH not in response.text
    assert GROUND_TRUTH not in " ".join(observation["safe_text"])
    assert "[EMAIL]" in observation["safe_text"]
    assert any("Enrollment:" in item for item in observation["safe_text"])
    assert any("July" in item for item in observation["safe_text"])
    assert any("2024" in item for item in observation["safe_text"])
    sanitized = Image.open(io.BytesIO(base64.b64decode(observation["sanitized_png_base64"])))
    assert sanitized.getpixel((24, 32)) == (0, 0, 0)


def test_opaque_region_with_two_ocr_pii_hits_is_private_document(tmp_path):
    _, client, token = make_client(tmp_path)
    image = Image.new("RGB", (1000, 220), "white")
    font = fixture_font(36)
    draw = ImageDraw.Draw(image)
    draw.text((20, 20), GROUND_TRUTH, font=font, fill="black")
    draw.text((20, 90), "X12345678", font=font, fill="black")
    output = io.BytesIO()
    image.save(output, format="PNG")
    body = request_body("")
    body["dom"]["nodes"] = []
    body["dom"]["opaque"] = [{"kind": "img", "box": {"x": 0, "y": 0, "w": 1000, "h": 220}}]
    body["screenshot_png_base64"] = base64.b64encode(output.getvalue()).decode("ascii")
    body["viewport"].update({"w": 1000, "h": 220})

    response = client.post("/v1/observe", json=body, headers=headers(token))

    assert response.status_code == 200
    assert GROUND_TRUTH not in response.text
    detections = client.post("/v1/analyze", json=body, headers=headers(token)).json()["detections"]
    documents = [item for item in detections if item["kind"] == "PRIVATE_DOCUMENT"]
    assert len(documents) == 1
    assert set(documents[0]["sources"]) == {"document", "ocr"}
    assert {item["kind"] for item in detections} == {"PRIVATE_DOCUMENT"}
    sanitized = Image.open(io.BytesIO(base64.b64decode(response.json()["sanitized_png_base64"])))
    assert sanitized.getpixel((500, 110)) == (0, 0, 0)


def test_ocr_threshold_does_not_disable_safe_observation_redaction(tmp_path):
    _, client, token = make_client(tmp_path)
    body = request_body("")
    body["dom"]["nodes"] = []
    body["screenshot_png_base64"] = image_with_text_base64()
    body["viewport"].update({"w": 1000, "h": 220})
    body["settings"].update({"threshold": 1.0, "categories": ["names"]})

    response = client.post("/v1/observe", json=body, headers=headers(token))

    assert response.status_code == 200
    assert GROUND_TRUTH not in response.text
    assert "[EMAIL]" in response.json()["safe_text"]
    sanitized = Image.open(io.BytesIO(base64.b64decode(response.json()["sanitized_png_base64"])))
    assert sanitized.getpixel((24, 32)) == (0, 0, 0)


def test_dom_first_endpoint_returns_fast_sanitized_findings(tmp_path):
    _, client, token = make_client(tmp_path)
    full = request_body("Enrollment: July 2024 and " + GROUND_TRUTH)
    body = {key: full[key] for key in ("url", "viewport", "dom", "settings")}
    first = client.post("/v1/analyze/dom", json=body, headers=headers(token))
    assert first.status_code == 200
    result = first.json()
    assert GROUND_TRUTH not in first.text
    assert result["safe_text"] == ["Enrollment: July 2024 and [EMAIL]"]
    assert result["detections"][0]["kind"] == "email"
    assert "sanitized_png_base64" not in result
    assert set(result["stats"]["latency_ms"]) == {"dom_ms", "total_ms"}
    repeated = client.post("/v1/analyze/dom", json=body, headers=headers(token)).json()
    assert repeated["stats"]["cache_hit"] is True


def test_settings_are_validated_persisted_and_returned(tmp_path):
    _, client, token = make_client(tmp_path)
    updated = {
        "mode": "safe_view",
        "threshold": 0.8,
        "categories": ["emails"],
        "redaction_style": "pixelate",
    }
    response = client.put("/v1/settings", json=updated, headers=headers(token))
    assert response.status_code == 200
    assert client.get("/v1/settings", headers=headers(token)).json() == updated
    assert json.loads((tmp_path / "settings.json").read_text()) == updated
    invalid = {**updated, "mode": "unsafe"}
    assert client.put("/v1/settings", json=invalid, headers=headers(token)).status_code == 422


def test_cache_returns_same_sanitized_result_without_pii(tmp_path):
    _, client, token = make_client(tmp_path)
    first = client.post("/v1/analyze", json=request_body(), headers=headers(token)).json()
    second_response = client.post("/v1/analyze", json=request_body(), headers=headers(token))
    second = second_response.json()
    assert second_response.status_code == 200
    assert second["stats"]["cache_hit"] is True
    assert second["detections"] == first["detections"]
    assert GROUND_TRUTH not in second_response.text


def test_cors_is_restricted_to_configured_extension(tmp_path):
    _, client, _ = make_client(tmp_path, extension_id="b" * 32)
    allowed = client.options(
        "/v1/health",
        headers={
            "Origin": f"chrome-extension://{'b' * 32}",
            "Access-Control-Request-Method": "GET",
        },
    )
    denied = client.options(
        "/v1/health",
        headers={
            "Origin": "https://attacker.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.headers.get("access-control-allow-origin") == f"chrome-extension://{'b' * 32}"
    assert "access-control-allow-origin" not in denied.headers


def test_non_loopback_peer_is_rejected(tmp_path):
    app = create_app(config_dir=tmp_path, extension_id="c" * 32)
    token = app.state.pairing_token
    client = TestClient(app, client=("192.0.2.10", 9000))
    response = client.get("/v1/health", headers=headers(token))
    assert response.status_code == 403


def test_request_validation_and_body_limit(tmp_path):
    _, client, token = make_client(tmp_path)
    invalid = request_body()
    invalid["unexpected"] = True
    assert client.post("/v1/analyze", json=invalid, headers=headers(token)).status_code == 422
    too_large = client.post(
        "/v1/observe",
        content=b"x" * (16 * 1024 * 1024 + 1),
        headers={**headers(token), "Content-Type": "application/json"},
    )
    assert too_large.status_code == 413


def test_validation_errors_do_not_echo_untrusted_pii(tmp_path):
    _, client, token = make_client(tmp_path)
    body = request_body()
    body["dom"]["nodes"][0]["text"] = {"untrusted": GROUND_TRUTH}
    response = client.post("/v1/observe", json=body, headers=headers(token))
    assert response.status_code == 422
    assert GROUND_TRUTH not in response.text


def test_application_logs_never_include_request_pii(tmp_path, caplog):
    _, client, token = make_client(tmp_path)
    with caplog.at_level(logging.DEBUG):
        response = client.post("/v1/observe", json=request_body(), headers=headers(token))
    assert response.status_code == 200
    assert GROUND_TRUTH not in caplog.text
