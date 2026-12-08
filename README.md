# PrivVision

PrivVision is a local-first browser privacy prototype. Its Python engine detects selected text patterns, faces, and visual content in screenshots, redacts the returned observation, and binds only to `127.0.0.1`. RapidOCR with ONNX Runtime is the default OCR backend; Tesseract is an optional automatic fallback. The MV3 extension shows masks on pages after you grant site access. Page data is processed on this computer; the extension does not send page content to a remote service.

> **Prototype limitations:** This is not a guarantee that a page is free of sensitive information. Detection is based on regular expressions, a contextual name heuristic, local OCR, and YuNet face detection. Do not rely on it as a security boundary or use it to release sensitive content without reviewing the result.

## Five-step quick start (Ubuntu/Kubuntu)

1. From the project folder run `bash setup.sh`. It creates an isolated Python environment under `~/.local/share/privvision/venv`, installs RapidOCR, ONNX Runtime, and OpenCV YuNet support, downloads and verifies the face model, and builds `extension/dist/` plus `extension/privvision-extension.zip`. Python 3.11+ and internet access are required for initial package/model downloads; OCR models are installed with the Python package.
2. In Chrome/Chromium, open `chrome://extensions`, enable **Developer mode**, choose **Load unpacked**, and select this project's `extension/dist` folder. Copy the extension ID shown on its card.
3. In a terminal run `~/.local/bin/privvision-engine pair --extension-id YOUR_EXTENSION_ID`, then `~/.local/bin/privvision-engine start`. Pairing creates a random token in `~/.config/privvision/pairing-token` with owner-only permissions.
4. Open the extension **Options**, enter `http://127.0.0.1:8765` and the token printed by `pair`, then select **Pair**. Open the popup on a site and choose **Enable protection on this site**; approve the browser's site-access prompt. You can optionally grant access to all sites from Options.
5. Reload or revisit that page. The popup shows engine and protection status; open the side panel for the safe observation and findings.

The extension asks for site access only when you opt in to an individual site or all sites. Browser restrictions prevent extensions from inspecting some internal browser pages. An extension reload or reinstall can change its ID; pair again if the ID changes.

## Screenshots and demo

- Popup: _Screenshot placeholder — protection status and one-click toggle._
- Side panel: _Screenshot placeholder — sanitized observation and detection list._
- Safe View: _GIF placeholder — page masks and sanitized agent observation._

## Build and test

The extension build uses only Python's standard library:

```sh
python3 extension/package.py
```

Load `extension/dist/` unpacked, or distribute `extension/privvision-extension.zip`. Extension unit tests use Node's built-in test runner: `node --test extension/test/*.test.mjs`. Run the full Python suite with `.venv/bin/python -m pytest -q`. The Chromium extension E2E test additionally needs Playwright and its Chromium browser; install the `e2e` extra and browser in a development environment, build the extension, then run `.venv/bin/python -m pytest -q tests/test_extension_e2e.py`.

## CLI and service

```sh
privvision-engine doctor
privvision-engine pair --extension-id YOUR_EXTENSION_ID
privvision-engine start
privvision-engine status
privvision-engine stop
```

`start --foreground` runs in the current terminal. The engine is loopback-only, requires its bearer token on every API route, limits request size and rate, restricts CORS to the paired extension origin, and disables HTTP access logging. It does not write request bodies, screenshots, or detected raw text to disk or logs. Pairing tokens and settings are stored under `~/.config/privvision/`; the extension stores settings and sanitized observations in local extension storage. A raw comparison screenshot is held in service-worker memory only.

An optional user service unit is in `packaging/systemd/privvision.service`. Install and enable it with:

```sh
mkdir -p ~/.config/systemd/user
cp packaging/systemd/privvision.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now privvision.service
```

The optional desktop launcher is in `packaging/desktop/privvision.desktop`; copy it into `~/.local/share/applications/` to add it to the application menu.

## API

All endpoints are under `/v1` and require `Authorization: Bearer <token>`:

- `GET /v1/health` reports health, OCR availability, and backend status. Face status is `yunet` only when OpenCV and the checksum-verified model are available.
- `POST /v1/analyze/dom` provides the fast DOM pass, text without recognized matching PII, and detections.
- `POST /v1/analyze` returns detections, sanitized text, a sanitized PNG, and timing/count statistics.
- `POST /v1/observe` returns only sanitized text, sanitized PNG, and statistics for downstream agents.
- `GET/PUT /v1/settings` reads or changes validated engine settings.

For safe text and image output, recognized sensitive patterns are redacted even when a category is unchecked. Category settings control which recognized detections are reported and page masks displayed; they do not disable this API-output safeguard. No API can guarantee sanitization of PII the current detectors fail to recognize.

## Troubleshooting

- **Engine offline:** run `privvision-engine status`; if stopped, use `privvision-engine start`. Check `~/.config/privvision/engine.log` for startup errors; it contains server diagnostics, not request bodies.
- **Pairing rejected:** confirm the configured extension ID matches the value in `chrome://extensions`, restart the engine after pairing, and enter the token shown by the CLI.
- **No page masks:** grant site access in the popup or enable sites in Options, then reload the page. Internal browser pages and some restricted contexts cannot be inspected.
- **OCR unavailable:** RapidOCR is installed by the normal setup. `privvision-engine doctor` reports the active backend. Tesseract is only an optional fallback: install it with `sudo apt install tesseract-ocr` if desired.
- **Face detector unavailable:** reinstall the engine dependencies with `pip install -e .`, then run `privvision-engine doctor` while online to download the model into the per-user data directory. The model SHA-256 is verified before use.
- **Chromium launch dependencies:** for the E2E browser, install the libraries reported by `privvision-engine doctor` and the Playwright Chromium browser.

## Limitations

- Face detection uses OpenCV YuNet; the normal Python dependencies install OpenCV and `privvision-engine doctor` downloads the model once to the per-user data directory with SHA-256 verification. The model comes from [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) under its MIT license. The regression test runs the backend on a NASA portrait fixture (`tests/fixtures/face/nasa-astronaut-cernan.jpg`). YuNet can miss small, occluded, profile, or low-resolution faces. Names are detected only by a small contextual heuristic; common structured patterns are regex-based. RapidOCR may miss small, blurry, rotated, stylized, or low-contrast text.
- Only the visible viewport is captured by default. Full-page stitching is not implemented. Cross-origin iframe content, closed shadow roots, and DRM video are restricted or unavailable.
- A normal extension cannot force another browser agent to use the sanitized view. Use **Safe View** or send `/v1/observe` output to an agent that you control. The optional agent handoff accepts loopback URLs only.
- An unchecked category still receives the API's baseline text/image sanitization for the patterns the engine recognizes; the category controls finding reports and page overlays. This can make a region disappear from the findings list while still being redacted in safe output.
- The privacy score summarizes detected findings; it is not a probability that the page is leak-free.

## Performance report

The fixture E2E test measures 12 local HTTP round trips for each API path and prints the observed p50/p95. With RapidOCR enabled, the latest successful run measured DOM-fast at **5.31/8.97 ms** and full-visual at **3026.33/3862.29 ms** in this environment. These are local fixture measurements, not universal performance guarantees. Re-run the E2E test on your machine for current measurements.

The OCR comparison uses a generated 1200×240 text fixture containing three synthetic entities (email, phone, and ID) plus ordinary enrollment text. In this environment, 12 warm inference samples per backend yielded **RapidOCR: 3/3 entity recall, p50 1168.982 ms, p95 1498.133 ms** and **Tesseract: 3/3 entity recall, p50 456.076 ms, p95 477.029 ms**. These measurements are hardware- and font-dependent, and exact-string recall on this small fixture is not a broad accuracy claim. Reproduce with `python -m benchmarks.ocr_comparison`.

The research evaluation is a separate, seeded run of at least 100 generated pages. It varies font files/sizes, rotation, JPEG quality, and blur; uses synthetic Indian-format identifiers and exact generated boxes; and writes aggregate baseline/ablation metrics with bootstrap 95% CIs to `out/results.csv` and `out/results.md`. In the checked-in 100-page run, Mode A leaked 100% of entities as required by the verifier; D_full measured 0% leakage, 99.3% precision, 89.1% recall, 93.9% F1, and 100% utility retention. D_full p50/p95 latency was 2630.6/3053.3 ms. These are measurements on this synthetic fixture, not a real-world guarantee. Run it with `python -m benchmarks.research_evaluation --pages 100`; an installed, checksum-verified YuNet model is required for the full and face-ablation modes.
