# PrivVision

PrivVision is a local-first browser privacy prototype. Its Python engine detects selected text patterns, faces, and visual content in screenshots, redacts the returned observation, and binds only to `127.0.0.1`. RapidOCR with ONNX Runtime is the default OCR backend; Tesseract is an optional automatic fallback. The MV3 extension shows masks on pages after you grant site access. Page data is processed on this computer; the extension does not send page content to a remote service.

> **Prototype limitations:** This is not a guarantee that a page is free of sensitive information. Detection is based on regular expressions, a contextual name heuristic, local OCR, and YuNet face detection. Do not rely on it as a security boundary or use it to release sensitive content without reviewing the result.

## Five-step quick start (Ubuntu/Kubuntu)

1. From the project folder run `bash setup.sh`. It creates an isolated Python environment in the platform's user data directory, installs RapidOCR, ONNX Runtime, and OpenCV YuNet support, downloads and verifies the face model, and builds `extension/dist/` plus `extension/privvision-extension.zip`. Python 3.11+ and internet access are required for initial package/model downloads; OCR models are installed with the Python package.
2. In Chrome/Chromium, open `chrome://extensions`, enable **Developer mode**, choose **Load unpacked**, and select this project's `extension/dist` folder. Copy the extension ID shown on its card.
3. In a terminal run `~/.local/bin/privvision-engine pair --extension-id YOUR_EXTENSION_ID`, then `~/.local/bin/privvision-engine start`. Pairing stores a random token in the OS credential store when available.
4. Open the extension **Options**, enter `http://127.0.0.1:8765` and the token printed by `pair`, then select **Pair**. Open the popup on a site and choose **Enable protection on this site**; approve the browser's site-access prompt. You can optionally grant access to all sites from Options.
5. Reload or revisit that page. The popup shows engine and protection status; open the side panel for the safe observation and findings.

The extension asks for site access only when you opt in to an individual site or all sites. Browser restrictions prevent extensions from inspecting some internal browser pages. An extension reload or reinstall can change its ID; pair again if the ID changes.

## Install on Windows and macOS

The Ubuntu `setup.sh` script is intentionally Linux-specific. On Windows, use PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[desktop]"
.\.venv\Scripts\python.exe extension\package.py
.\.venv\Scripts\privvision-engine.exe doctor
.\.venv\Scripts\privvision-engine.exe pair --extension-id YOUR_EXTENSION_ID
.\.venv\Scripts\privvision-engine.exe start
```

On macOS:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[desktop]"
.venv/bin/python extension/package.py
.venv/bin/privvision-engine doctor
.venv/bin/privvision-engine pair --extension-id YOUR_EXTENSION_ID
.venv/bin/privvision-engine start
```

On Windows, keyring uses the OS credential store; on macOS, it uses Keychain; on Linux, it uses a supported Secret Service backend. If no keyring backend is available (common in headless Linux sessions), PrivVision warns and falls back to a file in the platformdirs config directory. That fallback is owner-only on POSIX and inherits the current user's profile ACL on Windows. The config and data locations are printed by `privvision-engine doctor`.

All three platforms provide `privvision-engine autostart install|remove|status` (Task Scheduler on Windows, a LaunchAgent on macOS, and a user systemd unit on Linux). Install the optional tray app with `pip install -e ".[desktop]"`, then run `privvision-engine tray`; Linux desktops need a compatible tray/GTK environment.

### CI coverage by operating system

The [GitHub Actions workflow](.github/workflows/tests.yml) configures the same checks on each runner:

- **Ubuntu:** build the extension, install Playwright Chromium and Linux runtime libraries, run all pytest tests (including browser E2E), then run the Node extension tests. This checkout has been validated locally on Linux.
- **Windows:** build the extension, install Playwright Chromium, run all pytest tests (including browser E2E), then run the Node extension tests. A Windows runner result has not been observed in this checkout.
- **macOS:** build the extension, install Playwright Chromium, run all pytest tests (including browser E2E), then run the Node extension tests. A macOS runner result has not been observed in this checkout.

The workflow configuration is not evidence that a runner passed. Check the Actions run status before treating Windows or macOS as validated.

## Screenshots and demo

- Popup: _Screenshot placeholder — protection status and one-click toggle._
- Side panel: _Screenshot placeholder — sanitized observation and detection list._
- Safe View: _GIF placeholder — page masks and sanitized agent observation._

## Build and test

The extension build uses only Python's standard library:

```sh
python3 extension/package.py
```

Load `extension/dist/` unpacked, or distribute `extension/privvision-extension.zip`. Extension unit tests use Node's built-in test runner: `node --test extension/test/*.test.mjs`. Run the full Python suite with `.venv/bin/python -m pytest -q` on Linux/macOS or `.\.venv\Scripts\python.exe -m pytest -q` on Windows. The Chromium extension E2E test additionally needs Playwright and its Chromium browser; install the `e2e` extra and browser in a development environment, build the extension, then run the full Python suite.

## CLI and service

```sh
privvision-engine doctor
privvision-engine pair --extension-id YOUR_EXTENSION_ID
privvision-engine start
privvision-engine status
privvision-engine stop
```

`start --foreground` runs in the current terminal. The engine is loopback-only, requires its bearer token on every API route, limits request size and rate, restricts CORS to the paired extension origin, and disables HTTP access logging. It does not write request bodies, screenshots, or detected raw text to disk or logs. Pairing tokens use the OS credential store when available, while settings and runtime files use the platformdirs config directory; the extension stores settings and sanitized observations in local extension storage. A raw comparison screenshot is held in service-worker memory only.

Use `privvision-engine autostart install` to configure the native login-start mechanism, or `privvision-engine tray` for the optional desktop controls. The token is stored in the OS credential store when available; see the platform install section for the documented fallback behavior.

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

- **Engine offline:** run `privvision-engine status`; if stopped, use `privvision-engine start`. Check `engine.log` in the config directory shown by `privvision-engine doctor`; it contains server diagnostics, not request bodies.
- **Pairing rejected:** confirm the configured extension ID matches the value in `chrome://extensions`, restart the engine after pairing, and enter the token shown by the CLI.
- **No page masks:** grant site access in the popup or enable sites in Options, then reload the page. Internal browser pages and some restricted contexts cannot be inspected.
- **OCR unavailable:** RapidOCR is installed by the normal setup. `privvision-engine doctor` reports the active backend and the OS-appropriate Tesseract install command for the optional fallback.
- **Face detector unavailable:** reinstall the engine dependencies with `pip install -e .`, then run `privvision-engine doctor` while online to download the model into the per-user data directory. The model SHA-256 is verified, and the doctor command runs a CPU inference check before reporting the detector as available.
- **Chromium launch dependencies:** for the E2E browser, install the libraries reported by `privvision-engine doctor` on Linux and the Playwright Chromium browser on any platform.

## Limitations

- Face detection uses OpenCV YuNet; the normal Python dependencies install OpenCV and `privvision-engine doctor` downloads the model once to the per-user data directory with SHA-256 verification. The model comes from [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) under its MIT license. The regression test runs the backend on a NASA portrait fixture (`tests/fixtures/face/nasa-astronaut-cernan.jpg`). YuNet can miss small, occluded, profile, or low-resolution faces. Names are detected only by a small contextual heuristic; common structured patterns are regex-based. RapidOCR may miss small, blurry, rotated, stylized, or low-contrast text.
- Only the visible viewport is captured by default. Full-page stitching is not implemented. Cross-origin iframe content, closed shadow roots, and DRM video are restricted or unavailable.
- A normal extension cannot force another browser agent to use the sanitized view. Use **Safe View** or send `/v1/observe` output to an agent that you control. The optional agent handoff accepts loopback URLs only.
- An unchecked category still receives the API's baseline text/image sanitization for the patterns the engine recognizes; the category controls finding reports and page overlays. This can make a region disappear from the findings list while still being redacted in safe output.
- The privacy score summarizes detected findings; it is not a probability that the page is leak-free.

## Performance report

The fixture E2E test measures 12 local HTTP round trips for each API path and prints the observed p50/p95. With RapidOCR enabled, the latest successful run measured DOM-fast at **5.31/8.97 ms** and full-visual at **3026.33/3862.29 ms** in this environment. These are local fixture measurements, not universal performance guarantees. Re-run the E2E test on your machine for current measurements.

The OCR comparison uses a generated 1200×240 text fixture containing three synthetic entities (email, phone, and ID) plus ordinary enrollment text. In this environment, 12 warm inference samples per backend yielded **RapidOCR: 3/3 entity recall, p50 1168.982 ms, p95 1498.133 ms** and **Tesseract: 3/3 entity recall, p50 456.076 ms, p95 477.029 ms**. These measurements are hardware- and font-dependent, and exact-string recall on this small fixture is not a broad accuracy claim. Reproduce with `python -m benchmarks.ocr_comparison`.

The 100-page `research_evaluation` run is a development set and is preserved as `out/dev-results.csv` and `out/dev-results.md`; do not interpret it as held-out performance. The held-out evaluation uses a committed seed list (`out/heldout_seeds.txt`), 70 pages per difficulty tier, and the engine freeze tagged `eval-freeze`. It reports baselines and ablations, paired box-coverage and alternate-OCR fuzzy leakage, utility by task field (safe text or a ≥98%-unchanged screenshot crop), non-sensitive area changed, p50/p95 latency, and bootstrap 95% CIs to `out/results.csv` and `out/results.md`. Reproduce with `python -m benchmarks.heldout_evaluation --pages-per-tier 70 --bootstrap-repetitions 1000`. An installed, checksum-verified YuNet model and an alternate OCR backend are required for all independent checks to run.
