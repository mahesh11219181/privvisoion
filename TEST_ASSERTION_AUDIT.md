# Test assertion change audit

I reviewed the test-file history with `git log -p -- tests` through `bd85ae4`. The assertion edits below are the existing assertions that were replaced or changed; test additions are not presented as rewrites.

## Replaced or changed assertions

| Commit | Test | Change and reason |
|---|---|---|
| `fefbf96` | [tests/test_extension_e2e.py](tests/test_extension_e2e.py#L136) | Updated detector-shape expectations after private-document absorption: an inner `account_number` detection and `document` kind are no longer expected; the test now expects `PRIVATE_DOCUMENT` boxes with `region_type=document` and no separate inner account-number row. The former image-region expectation was replaced by a precise email-box check. These are findings/geometry assertions, not leak checks. |
| `306fd58` | [tests/test_cli.py](tests/test_cli.py#L97) | Changed the doctor assertion from unavailable face detection to a verified YuNet backend after adding the model. The multiline formatting of the doctor invocation changed, but its success assertion did not. |
| `885c23b` | [tests/test_cli.py](tests/test_cli.py#L90) | Replaced the Tesseract-only doctor expectation with RapidOCR-active and optional/fallback backend checks to match the new backend policy. |
| `885c23b` | [tests/test_engine_api.py](tests/test_engine_api.py#L75) | Split the single OCR-health assertion into `ocr_ok`, active-backend, and fallback checks. |
| `885c23b` | [tests/test_engine_api.py](tests/test_engine_api.py#L214) | Changed three exact-list ordinary-text checks to substring checks across safe-text rows because RapidOCR returns full lines rather than one item per word. |
| `bd85ae4` | [tests/test_cli.py](tests/test_cli.py#L27) | Replaced the extension-ID file-mode assertion with a check that the token returned by `pair` is the token retrieved through the configured credential-storage layer. |
| `bd85ae4` | [tests/test_engine_api.py](tests/test_engine_api.py#L70) | Replaced direct token-file contents and mode assertions with a token-store round trip after moving the primary token store to the OS keyring. The fallback-file permissions are covered separately on POSIX in [tests/test_cross_platform.py](tests/test_cross_platform.py#L53). |
| `bd85ae4` | [tests/test_cli.py](tests/test_cli.py#L90) | Replaced the Linux-specific Tesseract install-command assertion with an OS-specific command assertion and made the Chromium runtime-repair assertion Linux-only. |

The CLI integration test also changed how it obtains the token for a request—from reading `pairing-token` directly to calling `load_or_create_token`; that is setup, not an assertion change. The evaluation, face, and cross-platform commits primarily added assertions rather than replacing prior ones.

## Ground-truth PII checks retained

No assertion that explicitly checked a ground-truth PII string was removed or weakened in these rewrites. The ordinary-text assertions changed in `885c23b` remain paired with a ground-truth negative assertion, now also checked directly against `safe_text` in [tests/test_engine_api.py](tests/test_engine_api.py#L211).

- API responses continue to assert `GROUND_TRUTH` is absent from serialized `/analyze`, `/observe`, DOM-fast, OCR, document, threshold, cache, and validation responses; the log test also checks captured logs. See [tests/test_engine_api.py](tests/test_engine_api.py#L85), [tests/test_engine_api.py](tests/test_engine_api.py#L211), and [tests/test_engine_api.py](tests/test_engine_api.py#L364).
- The extension E2E checks every fixture secret is absent from the analysis safe text and serialized `/observe` response, then OCRs the sanitized PNG and checks every same ground-truth secret is absent from the recognized text. See [tests/test_extension_e2e.py](tests/test_extension_e2e.py#L142), [tests/test_extension_e2e.py](tests/test_extension_e2e.py#L207), and [tests/test_extension_e2e.py](tests/test_extension_e2e.py#L213).
- The CLI integration test continues to check the synthetic request secret is absent from both the API response and `engine.log`. See [tests/test_cli.py](tests/test_cli.py#L73) and [tests/test_cli.py](tests/test_cli.py#L76).

The extension E2E therefore still verifies both text and image sanitization against the same `GROUND_TRUTH` list after the document-fusion expectation changed. The full Python suite passed on Linux with the additional direct safe-text assertion included.
