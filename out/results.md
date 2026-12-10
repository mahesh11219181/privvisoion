# PrivVision held-out evaluation

- Frozen engine tag: `eval-freeze` -> `86db5c09cf6ec71450fe2b9484d8e81deb51a2df`
- Held-out pages: 210 (clean=70, medium=70, hard=70)
- Seed list: [`heldout_seeds.txt`](heldout_seeds.txt); generated from the fixed held-out namespace and never used by the earlier development run.
- Bootstrap: 1000 page-resampled percentile replicates; 95% CIs.
- Dataset: synthetic Indian-format PII; one NASA public-domain portrait reused as an ID-card photo and a standalone photo. This is a face smoke-test, not a population-level face benchmark.
- Hard tier includes rotation up to ±8°, JPEG quality 30–60, Gaussian blur, portrait source downscaled to 40% before placement, low-contrast small text (9–11 px), PII text over a photo background, and gradient canvas text.
- Independent OCR verifier backend: `tesseract`; each PII crop is expanded and upscaled 2×, OCR'd in a per-field tile sheet, and fuzzy-matched at Levenshtein distance ≤1 after alphanumeric normalization.
- Box leakage: raw value in safe text OR under 98% of its ground-truth box is black. OCR-fuzzy leakage is reported separately for text PII; face coverage is separate.
- Over-redaction: fraction of pixels outside ground-truth PII/face boxes changed by sanitization, averaged by page. A required field counts as retained when its value is present in safe text OR its screenshot crop remains at least 98% unchanged; five task fields are measured separately.
- Detection metrics: class-aware one-to-one matching at IoU ≥0.5. Latency is local in-process engine analysis; verification OCR time is excluded and shared repeated OCR is charged its original detection duration.

| Tier | Mode | Box leakage (95% CI) | Fuzzy OCR leakage (95% CI) | Face box leakage (95% CI) | Precision (95% CI) | Recall (95% CI) | F1 (95% CI) | Utility fields retained (95% CI) | Non-sensitive area masked (95% CI) | p50/p95 latency ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| clean | A_no_filter | 100.0% (100.0%–100.0%) | 94.0% (92.3%–95.7%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 0.0/0.0 |
| clean | B_dom_only | 50.0% (50.0%–50.0%) | 45.1% (43.3%–47.1%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 35.7% (35.7%–35.7%) | 52.6% (52.6%–52.6%) | 100.0% (100.0%–100.0%) | 0.2% (0.2%–0.2%) | 129.3/164.9 |
| clean | C_dom_ocr | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 50.0% (50.0%–50.0%) | 100.0% (100.0%–100.0%) | 50.0% (50.0%–50.0%) | 66.7% (66.7%–66.7%) | 60.0% (60.0%–60.0%) | 39.1% (39.0%–39.2%) | 3014.1/3581.2 |
| clean | D_fieldlevel | 4.0% (2.7%–5.4%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 57.1% (57.1%–57.1%) | 72.7% (72.7%–72.7%) | 60.0% (60.0%–60.0%) | 8.4% (8.1%–8.7%) | 3056.2/3615.4 |
| clean | D_whole_document | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 50.0% (50.0%–50.0%) | 100.0% (100.0%–100.0%) | 57.1% (57.1%–57.1%) | 72.7% (72.7%–72.7%) | 60.0% (60.0%–60.0%) | 39.1% (39.0%–39.2%) | 3034.4/3591.8 |
| clean | ablation_no_ocr | 50.0% (50.0%–50.0%) | 45.1% (43.0%–47.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 50.0% (50.0%–50.0%) | 66.7% (66.7%–66.7%) | 100.0% (100.0%–100.0%) | 0.2% (0.2%–0.2%) | 313.3/369.6 |
| clean | ablation_no_face | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 50.0% (50.0%–50.0%) | 100.0% (100.0%–100.0%) | 50.0% (50.0%–50.0%) | 66.7% (66.7%–66.7%) | 60.0% (60.0%–60.0%) | 39.1% (39.0%–39.2%) | 3014.1/3581.2 |
| clean | ablation_no_document | 4.0% (2.7%–5.3%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 54.0% (53.2%–54.8%) | 54.0% (53.2%–54.8%) | 54.0% (53.2%–54.8%) | 60.0% (60.0%–60.0%) | 8.4% (8.1%–8.7%) | 3056.2/3615.4 |
| clean | ablation_no_fusion | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 50.0% (50.0%–50.0%) | 45.5% (45.0%–46.1%) | 68.3% (67.4%–69.2%) | 54.6% (54.0%–55.3%) | 60.0% (60.0%–60.0%) | 39.1% (39.0%–39.2%) | 3000.6/3553.3 |
| medium | A_no_filter | 100.0% (100.0%–100.0%) | 83.7% (80.4%–86.7%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 0.0/0.0 |
| medium | B_dom_only | 50.0% (50.0%–50.0%) | 46.4% (44.4%–48.1%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 35.7% (35.7%–35.7%) | 52.6% (52.6%–52.6%) | 100.0% (100.0%–100.0%) | 0.1% (0.1%–0.1%) | 108.8/157.5 |
| medium | C_dom_ocr | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 50.0% (50.0%–50.0%) | 100.0% (100.0%–100.0%) | 50.0% (50.0%–50.0%) | 66.7% (66.7%–66.7%) | 60.0% (60.0%–60.0%) | 42.4% (41.9%–42.9%) | 2437.2/3103.5 |
| medium | D_fieldlevel | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 95.7% (94.3%–97.0%) | 54.7% (53.9%–55.4%) | 69.6% (68.6%–70.5%) | 60.0% (60.0%–60.0%) | 7.1% (6.8%–7.5%) | 2474.4/3235.4 |
| medium | D_whole_document | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 50.0% (50.0%–50.0%) | 95.7% (94.1%–97.1%) | 54.7% (53.8%–55.5%) | 69.6% (68.4%–70.6%) | 60.0% (60.0%–60.0%) | 42.4% (41.9%–42.9%) | 2468.8/3179.4 |
| medium | ablation_no_ocr | 50.0% (50.0%–50.0%) | 46.4% (44.3%–48.1%) | 100.0% (100.0%–100.0%) | 91.6% (89.0%–94.3%) | 45.8% (44.5%–47.1%) | 61.1% (59.3%–62.9%) | 100.0% (100.0%–100.0%) | 0.1% (0.1%–0.1%) | 268.1/340.4 |
| medium | ablation_no_face | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 50.0% (50.0%–50.0%) | 100.0% (100.0%–100.0%) | 50.0% (50.0%–50.0%) | 66.7% (66.7%–66.7%) | 60.0% (60.0%–60.0%) | 42.4% (41.9%–42.9%) | 2437.2/3103.5 |
| medium | ablation_no_document | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 46.0% (44.5%–47.3%) | 46.0% (44.5%–47.3%) | 46.0% (44.5%–47.3%) | 60.0% (60.0%–60.0%) | 7.1% (6.7%–7.5%) | 2474.4/3235.4 |
| medium | ablation_no_fusion | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 50.0% (50.0%–50.0%) | 40.2% (39.2%–41.2%) | 60.3% (58.8%–61.7%) | 48.2% (47.0%–49.4%) | 60.0% (60.0%–60.0%) | 42.4% (41.8%–42.9%) | 2429.5/3130.0 |
| hard | A_no_filter | 100.0% (100.0%–100.0%) | 9.0% (6.1%–12.2%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 0.0/0.0 |
| hard | B_dom_only | 54.5% (54.5%–54.5%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 33.3% (33.3%–33.3%) | 50.0% (50.0%–50.0%) | 100.0% (100.0%–100.0%) | 0.1% (0.1%–0.1%) | 51.6/55.2 |
| hard | C_dom_ocr | 14.4% (12.3%–16.4%) | 0.0% (0.0%–0.0%) | 52.1% (50.0%–55.0%) | 93.1% (91.0%–95.1%) | 44.9% (44.0%–45.6%) | 60.5% (59.5%–61.6%) | 44.6% (39.4%–49.7%) | 36.5% (33.8%–38.9%) | 1649.7/1726.7 |
| hard | D_fieldlevel | 23.6% (21.3%–26.1%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 85.1% (83.0%–87.2%) | 47.0% (45.9%–48.0%) | 60.5% (59.2%–61.9%) | 74.6% (71.4%–77.7%) | 3.5% (3.2%–3.7%) | 1685.5/1758.4 |
| hard | D_whole_document | 14.4% (12.3%–16.9%) | 0.0% (0.0%–0.0%) | 52.1% (50.0%–55.0%) | 85.1% (83.1%–87.2%) | 47.0% (45.9%–48.0%) | 60.5% (59.2%–61.8%) | 44.6% (40.0%–49.1%) | 36.5% (33.8%–39.1%) | 1687.2/1773.8 |
| hard | ablation_no_ocr | 54.5% (54.5%–54.5%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 80.6% (77.6%–83.5%) | 37.6% (36.2%–39.0%) | 51.3% (49.4%–53.1%) | 100.0% (100.0%–100.0%) | 0.1% (0.1%–0.1%) | 189.9/202.0 |
| hard | ablation_no_face | 14.4% (12.3%–16.6%) | 0.0% (0.0%–0.0%) | 52.1% (50.0%–55.0%) | 93.1% (90.8%–95.2%) | 44.9% (43.9%–45.6%) | 60.5% (59.4%–61.6%) | 44.6% (39.7%–49.4%) | 36.5% (33.7%–38.9%) | 1649.7/1726.7 |
| hard | ablation_no_document | 23.6% (21.2%–26.1%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 47.0% (44.9%–49.1%) | 37.6% (36.3%–39.0%) | 41.8% (40.2%–43.3%) | 74.6% (71.1%–78.0%) | 3.5% (3.2%–3.7%) | 1685.5/1758.4 |
| hard | ablation_no_fusion | 14.4% (12.5%–16.6%) | 0.0% (0.0%–0.0%) | 52.1% (50.0%–55.0%) | 42.8% (41.6%–44.2%) | 49.1% (47.6%–50.7%) | 45.8% (44.5%–47.0%) | 44.6% (39.7%–49.4%) | 36.5% (33.6%–38.8%) | 1642.7/1721.0 |

## Utility retention by required field

| Tier | Mode | Enrollment date | Order ID | Course price | Course name | Start date |
|---|---|---:|---:|---:|---:|---:|
| clean | A_no_filter | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| clean | B_dom_only | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| clean | C_dom_ocr | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| clean | D_fieldlevel | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| clean | D_whole_document | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| clean | ablation_no_ocr | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| clean | ablation_no_face | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| clean | ablation_no_document | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| clean | ablation_no_fusion | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| medium | A_no_filter | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| medium | B_dom_only | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| medium | C_dom_ocr | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| medium | D_fieldlevel | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| medium | D_whole_document | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| medium | ablation_no_ocr | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| medium | ablation_no_face | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| medium | ablation_no_document | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| medium | ablation_no_fusion | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%) | 0.0% (0.0%–0.0%) | 100.0% (100.0%–100.0%)|
| hard | A_no_filter | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| hard | B_dom_only | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| hard | C_dom_ocr | 67.1% (55.7%–78.6%) | 18.6% (10.0%–28.6%) | 61.4% (50.0%–72.9%) | 7.1% (1.4%–14.3%) | 68.6% (57.1%–78.6%)|
| hard | D_fieldlevel | 95.7% (90.0%–100.0%) | 25.7% (15.7%–35.7%) | 100.0% (100.0%–100.0%) | 51.4% (40.0%–62.9%) | 100.0% (100.0%–100.0%)|
| hard | D_whole_document | 67.1% (55.7%–77.1%) | 18.6% (10.0%–28.6%) | 61.4% (50.0%–71.4%) | 7.1% (1.4%–14.3%) | 68.6% (57.1%–78.6%)|
| hard | ablation_no_ocr | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%) | 100.0% (100.0%–100.0%)|
| hard | ablation_no_face | 67.1% (55.7%–78.6%) | 18.6% (10.0%–28.6%) | 61.4% (50.0%–71.4%) | 7.1% (1.4%–14.3%) | 68.6% (57.1%–78.6%)|
| hard | ablation_no_document | 95.7% (90.0%–100.0%) | 25.7% (15.7%–37.1%) | 100.0% (100.0%–100.0%) | 51.4% (40.0%–62.9%) | 100.0% (100.0%–100.0%)|
| hard | ablation_no_fusion | 67.1% (55.7%–77.1%) | 18.6% (10.0%–28.6%) | 61.4% (48.6%–72.9%) | 7.1% (1.4%–14.3%) | 68.6% (58.6%–78.6%)|

## D versus C

- **clean:** ΔF1(D−C) +6.1% (95% CI +6.1% to +6.1%). D measurably improves F1 over C (paired 95% CI excludes zero).
- **medium:** ΔF1(D−C) +2.9% (95% CI +1.9% to +4.0%). D measurably improves F1 over C (paired 95% CI excludes zero).
- **hard:** ΔF1(D−C) -0.0% (95% CI -1.0% to +1.0%). D is not measurably better than C on F1 (paired 95% CI includes zero).

## Findings

- **clean:** Whole-document masking changed 39.1% of non-sensitive pixels versus 8.4% for field-level masking. Whole-document field retention was 60.0%; field-level retention was 60.0%.
  D_whole_document measurably improved detection F1 over C by 6.1% (paired 95% CI excludes zero).
  Fuzzy OCR leakage was 0.0% for whole-document masking and 0.0% for field-level masking.
- **medium:** Whole-document masking changed 42.4% of non-sensitive pixels versus 7.1% for field-level masking. Whole-document field retention was 60.0%; field-level retention was 60.0%.
  D_whole_document measurably improved detection F1 over C by 2.9% (paired 95% CI excludes zero).
  Fuzzy OCR leakage was 0.0% for whole-document masking and 0.0% for field-level masking.
- **hard:** Whole-document masking changed 36.5% of non-sensitive pixels versus 3.5% for field-level masking. Whole-document field retention was 44.6%; field-level retention was 74.6%.
  D_whole_document was not measurably better than C on detection F1 (paired 95% CI includes zero).
  Fuzzy OCR leakage was 0.0% for whole-document masking and 0.0% for field-level masking.

The held-out set reuses one NASA Image and Video Library portrait (NASA ID `s64-31845`; attribution and usage note in `tests/fixtures/face/README.txt`). It appears as both an ID-card photo and a standalone photo; these placements do not represent independent people or face-population diversity.

Mode A must show 100% box-based entity leakage in each tier before result files are written. Fuzzy OCR can undercount unmasked text if its OCR itself fails; it is reported independently and is not substituted for box leakage.

Reproduce with `python -m benchmarks.heldout_evaluation --pages-per-tier 70 --bootstrap-repetitions 1000`.
