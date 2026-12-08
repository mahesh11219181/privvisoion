from __future__ import annotations

import base64
import json
import math
import io
import shutil
import socket
import statistics
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest
import httpx
import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright

from privvision.engine.analysis import _ocr
from privvision.engine.app import create_app

ROOT = Path(__file__).resolve().parents[1]
GROUND_TRUTH = [
    "jane.private@example.test",
    "+1 415 555 0199",
    "X12345678",
    "123456789012",
]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        return


def start_server(app):
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False))
    thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        server.should_exit = True
        raise RuntimeError("Local engine did not start")
    return server, thread, f"http://127.0.0.1:{port}"


def wait_for_analysis(worker, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = worker.evaluate("async () => (await chrome.storage.local.get('lastAnalysis')).lastAnalysis")
        if result:
            return result
        time.sleep(0.2)
    state = worker.evaluate("""async () => ({
      stored: await chrome.storage.local.get(['engineOnline', 'engineError']),
      tabs: (await chrome.tabs.query({})).map(({id, active, url}) => ({id, active, url}))
    })""")
    raise AssertionError(f"Extension did not complete local page analysis: {state}")


def test_extension_sanitizes_dom_images_canvas_and_offline_state(tmp_path):
    extension_source = ROOT / "extension" / "dist"
    if not (extension_source / "manifest.json").exists():
        pytest.fail("Build the unpacked extension before running browser E2E tests")
    extension = tmp_path / "extension"
    shutil.copytree(extension_source, extension)
    manifest_path = extension / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["host_permissions"].append("<all_urls>")
    manifest["content_scripts"] = [{
        "matches": ["http://127.0.0.1/*"],
        "js": ["src/lib/coordinates.js", "src/content.js"],
        "all_frames": True,
        "run_at": "document_idle",
    }]
    manifest_path.write_text(json.dumps(manifest))

    fixture_root = ROOT / "tests" / "fixtures" / "site"
    site = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=fixture_root))
    site_thread = threading.Thread(target=site.serve_forever, daemon=True)
    site_thread.start()
    fixture_url = f"http://127.0.0.1:{site.server_port}/"

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(tmp_path / "profile"),
            channel="chromium",
            headless=True,
            args=[
                f"--disable-extensions-except={extension}",
                f"--load-extension={extension}",
                "--no-sandbox",
            ],
        )
        engine_server = None
        try:
            worker = context.service_workers[0] if context.service_workers else context.wait_for_event("serviceworker", timeout=15000)
            extension_id = urlparse(worker.url).hostname
            engine_app = create_app(config_dir=tmp_path / "engine", extension_id=extension_id)
            engine_server, engine_thread, engine_url = start_server(engine_app)
            token = engine_app.state.pairing_token
            worker.evaluate(
                """async ({engineUrl, token}) => chrome.storage.local.set({
                  engineUrl, pairingToken: token, enabled: true,
                  settings: {mode: 'mask', threshold: 0.55,
                    categories: ['names','emails','phones','ids','documents','account_numbers'],
                    redaction_style: 'black'}
                })""",
                {"engineUrl": engine_url, "token": token},
            )
            page = context.new_page()
            page_errors = []
            page.on("console", lambda message: page_errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.set_viewport_size({"width": 1100, "height": 900})
            page.goto(fixture_url, wait_until="networkidle")
            raw_page_image = page.screenshot()
            analysis = wait_for_analysis(worker)

            assert analysis["stats"]["n_detections"] >= 3
            assert any(item["kind"] == "email" and "dom" in item["sources"] for item in analysis["detections"]), {
                "detection_kinds": [(item["kind"], item["sources"]) for item in analysis["detections"]],
                "safe_text_shapes": [(len(item), "@" in item, "[EMAIL]" in item) for item in analysis["safe_text"]],
            }
            email_detection = next(item for item in analysis["detections"] if item["kind"] == "email")
            assert email_detection["box"]["x"] > 24
            assert sum(item["kind"] == "PRIVATE_DOCUMENT" for item in analysis["detections"]) >= 2
            assert all(item["region_type"] == "document" for item in analysis["detections"] if item["kind"] == "PRIVATE_DOCUMENT")
            assert not any(item["kind"] == "account_number" for item in analysis["detections"])
            assert "Enrollment: July 2024" in analysis["safe_text"]
            for secret in GROUND_TRUTH:
                assert secret not in json.dumps(analysis["safe_text"])

            image_rect = page.locator("#identity-card").bounding_box()
            assert image_rect
            page.wait_for_selector("div[aria-hidden='true']")
            center = (int(image_rect["x"] + image_rect["width"] / 2), int(image_rect["y"] + image_rect["height"] / 2))
            screenshot = None
            for _ in range(20):
                screenshot = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
                if screenshot.getpixel(center) == (16, 24, 40):
                    break
                page.wait_for_timeout(100)
            page.screenshot(path=str(tmp_path / "overlay.png"))
            engine_state = worker.evaluate(
                "async () => chrome.storage.local.get(['engineOnline', 'engineError'])"
            )
            assert not page_errors, page_errors
            assert engine_state["engineOnline"] is True, engine_state
            assert screenshot.getpixel(center) == (16, 24, 40), {
                "pixel": screenshot.getpixel(center),
                "center": center,
                "image_rect": image_rect,
                "detection_boxes": [item["box"] for item in analysis["detections"]],
                "page_errors": page_errors,
            }

            request_dom = page.evaluate("""() => {
              const rect = (selector) => {
                const r = document.querySelector(selector).getBoundingClientRect();
                return {x:r.x, y:r.y, w:r.width, h:r.height};
              };
              return {
                nodes: [
                  {text: document.querySelector('body > p').textContent, box: rect('body > p')},
                  {text: document.querySelectorAll('body > p')[1].textContent, box: rect('body > p:nth-of-type(2)')}
                ],
                opaque: [
                  {kind:'img', box:rect('#identity-card')},
                  {kind:'canvas', box:rect('#statement')}
                ],
                inputs: [{value:document.querySelector('input').value, input_type:'text', box:rect('input')}]
              };
            }""")
            safe_observation = worker.evaluate(
                """async ({engineUrl, token, body}) => {
                  const response = await fetch(`${engineUrl}/v1/observe`, {
                    method: 'POST',
                    headers: {Authorization: `Bearer ${token}`, 'Content-Type': 'application/json'},
                    body: JSON.stringify(body)
                  });
                  return response.json();
                }""",
                {"engineUrl": engine_url, "token": token, "body": {
                    "url": fixture_url,
                    "viewport": {"w": 1100, "h": 900, "dpr": 1, "scrollX": 0, "scrollY": 0},
                    "dom": request_dom,
                    "screenshot_png_base64": base64.b64encode(raw_page_image).decode("ascii"),
                    "settings": {"mode": "safe_view", "threshold": 0.55,
                        "categories": ["names","emails","phones","ids","documents","account_numbers"],
                        "redaction_style": "black"},
                }},
            )
            serialized_observation = json.dumps(safe_observation)
            for secret in GROUND_TRUTH:
                assert secret not in serialized_observation
            sanitized_bytes = base64.b64decode(safe_observation["sanitized_png_base64"])
            recognized_safe_text = " ".join(
                row["text"] for row in _ocr(sanitized_bytes) if row.get("text", "").strip()
            )
            for secret in GROUND_TRUTH:
                assert secret not in recognized_safe_text
            assert "Enrollment" in " ".join(safe_observation["safe_text"])
            assert "July" in " ".join(safe_observation["safe_text"])

            dom_request = {
                "url": fixture_url,
                "viewport": {"w": 1100, "h": 900, "dpr": 1, "scrollX": 0, "scrollY": 0},
                "dom": request_dom,
                "settings": {"mode": "mask", "threshold": 0.55,
                    "categories": ["names","emails","phones","ids","documents","account_numbers"],
                    "redaction_style": "black"},
            }
            full_request = {
                **dom_request,
                "screenshot_png_base64": base64.b64encode(raw_page_image).decode("ascii"),
            }
            measurements = {"DOM-fast": [], "full-visual": []}
            with httpx.Client(timeout=40) as api_client:
                for index in range(12):
                    for label, endpoint, payload in (
                        ("DOM-fast", "/v1/analyze/dom", dom_request),
                        ("full-visual", "/v1/analyze", full_request),
                    ):
                        measured_request = {**payload, "url": f"{fixture_url}?bench={label}-{index}"}
                        started = time.perf_counter()
                        response = api_client.post(
                            f"{engine_url}{endpoint}",
                            headers={"Authorization": f"Bearer {token}"},
                            json=measured_request,
                        )
                        measurements[label].append((time.perf_counter() - started) * 1000)
                        assert response.status_code == 200
            summary = {}
            for label, samples in measurements.items():
                ordered = sorted(samples)
                summary[label] = {
                    "p50_ms": round(statistics.median(ordered), 2),
                    "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2),
                }
            print(f"Measured fixture latency (12 samples, localhost round-trip ms): {summary}")

            popup = context.new_page()
            popup.goto(f"chrome-extension://{extension_id}/src/popup.html")
            popup.get_by_role("button", name="Turn protection off").click()
            page.bring_to_front()
            page.locator("body").evaluate("(element) => element.append(document.createElement('span'))")
            page.wait_for_timeout(800)
            assert page.locator("div[aria-hidden='true']").count() == 0

            popup.get_by_role("button", name="Turn protection on").click()
            page.bring_to_front()
            engine_server.should_exit = True
            engine_thread.join(timeout=5)
            page.locator("body").evaluate("(element) => element.append(document.createElement('span'))")
            popup.reload()
            assert "Engine offline" in popup.locator("#status").inner_text() or "Engine offline" in popup.locator("body").inner_text()
        finally:
            if engine_server is not None:
                engine_server.should_exit = True
            context.close()
            site.shutdown()
            site.server_close()
            site_thread.join(timeout=2)
