# PrivVision development-set research evaluation

- Development set only: 100 pages (seed 20260417). This is not the held-out result.
- Bootstrap: 1000 resamples, 95% percentile confidence intervals by page
- Dataset: generated Indian-format name, email, phone, Aadhaar-like number, PAN, bank-account text, two opaque private-document regions, and a procedurally drawn face.
- Variations: multiple available system fonts and font sizes, small page rotations, JPEG compression quality, and Gaussian blur. Ground-truth boxes are transformed with the page rotation.
- PII values and screenshots are synthetic. Results contain aggregate metrics only.
- Detection metrics: class-aware one-to-one matching at IoU >= 0.5; face and document regions are evaluated as their own classes.
- Entity leakage: a ground-truth value is leaked if its raw string remains in safe text or its ground-truth screenshot box is not at least 98% solid black in the sanitized image.
- PAGE leakage: fraction of pages with at least one leaked entity. Utility retention is exact-character retention of `Enrollment: July 2024` in safe text.

| Mode | Entity leakage (95% CI) | PAGE leakage (95% CI) | Precision (95% CI) | Recall (95% CI) | F1 (95% CI) | Utility (95% CI) | Mean latency ms (95% CI) | p50/p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A_no_filter | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0 (0.0–0.0) | 0.0/0.0 |
| B_dom_only | 37.5% (37.5%–37.5%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 62.5% (62.5%–62.5%) | 76.9% (76.9%–76.9%) | 100.0% (100.0%–100.0%) | 85.6 (83.7–87.5) | 88.0/98.8 |
| C_dom_ocr | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 99.3% (98.6%–99.9%) | 86.9% (86.2%–87.4%) | 92.7% (92.0%–93.2%) | 100.0% (100.0%–100.0%) | 2582.1 (2536.6–2636.2) | 2557.6/2997.9 |
| D_full | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 99.3% (98.7%–99.9%) | 89.1% (88.1%–90.1%) | 93.9% (93.2%–94.6%) | 100.0% (100.0%–100.0%) | 2644.1 (2596.1–2693.5) | 2630.6/3053.3 |
| ablation_no_ocr | 37.5% (37.5%–37.5%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 64.8% (63.7%–65.6%) | 78.6% (77.9%–79.2%) | 100.0% (100.0%–100.0%) | 257.9 (253.6–261.8) | 261.0/290.7 |
| ablation_no_face | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 99.3% (98.7%–99.9%) | 86.9% (86.4%–87.4%) | 92.7% (92.1%–93.2%) | 100.0% (100.0%–100.0%) | 2582.1 (2533.3–2630.5) | 2557.6/2997.9 |
| ablation_no_document | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 62.7% (62.1%–63.3%) | 64.1% (63.1%–65.2%) | 63.4% (62.6%–64.2%) | 100.0% (100.0%–100.0%) | 2621.3 (2572.9–2671.6) | 2604.5/3046.6 |
| ablation_no_fusion | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 47.5% (47.2%–47.9%) | 89.8% (88.9%–90.6%) | 62.2% (61.7%–62.7%) | 100.0% (100.0%–100.0%) | 2603.1 (2556.1–2655.2) | 2588.8/3007.8 |

## Modes

- **A_no_filter:** No detector, text filter, or image redaction.
- **B_dom_only:** DOM regex findings; masks are painted over matching screenshot boxes.
- **C_dom_ocr:** DOM and OCR with document classification and evidence fusion.
- **D_full:** DOM, OCR, YuNet face detection, document classification, and fusion.
- **ablation_no_ocr:** Full pipeline without OCR.
- **ablation_no_face:** Full pipeline without face inference (same detections as C).
- **ablation_no_document:** Full pipeline without document classification.
- **ablation_no_fusion:** Full pipeline without fusion or document absorption.

Mode A is a verifier sanity check and is required to show 100% entity and page leakage before results are written. These synthetic results are not a real-world accuracy or safety guarantee.

Reproduce with `python -m benchmarks.research_evaluation` after installing the project and downloading the YuNet model with `privvision-engine doctor`.
