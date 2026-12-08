# PrivVision detector audit

The initial audit was performed against the committed tree before item-1 changes. The resolution below records the behavior after implementation.

## Initial findings

1. **Fusion was partial.** `_fuse` required equal kinds and sufficient overlap, merged boxes and source names, but did not combine confidence. The API allowed a face source, although there was no face backend. There was no document parent absorption.
2. **DOM ranges existed, but matching used broad boxes.** The content script measured individual words with `Range.getBoundingClientRect()` and also submitted whole text-node bounds. The engine assigned the whole text-node box to every regex match.
3. **Document classification used OCR keywords only.** It emitted a lowercase `document` candidate and left contained PII detections separate. It had no threshold for multiple PII hits.

## Implemented behavior and references

1. **Fusion and confidence:** `_fuse` merges sufficiently overlapping candidates of the same entity kind and unions source evidence ([analysis.py](privvision/engine/analysis.py#L165)). `_merge_evidence` applies noisy-OR when a new source contributes evidence and does not inflate confidence for repeated evidence from the same source ([analysis.py](privvision/engine/analysis.py#L188)). `PRIVATE_DOCUMENT` candidates absorb overlapping inner findings, including their sources and confidence ([analysis.py](privvision/engine/analysis.py#L201)). Face candidates will be available only after a face backend is added; the original schema's `"face"` source alone was not face detection.

2. **DOM match geometry:** content extraction now submits each word's start/end and `Range.getBoundingClientRect()` box ([content.js](extension/src/content.js#L89), [content.js](extension/src/content.js#L93)). The engine maps the matched text interval to those word boxes and unions only words intersecting that match ([analysis.py](privvision/engine/analysis.py#L126)). The original line box remains a fallback when a request has no spans.

3. **Opaque document classification:** every visible opaque element is classified as `PRIVATE_DOCUMENT` when OCR finds a document cue or at least two distinct, overlapping PII hits ([analysis.py](privvision/engine/analysis.py#L496)). The classification absorbs contained detections through the fusion path. The real-image API regression test covers the two-PII-hit rule ([test_engine_api.py](tests/test_engine_api.py#L196)).

## Regression tests

- Noisy-OR across distinct sources: [test_fusion.py](tests/test_fusion.py#L17).
- Same-source confidence does not inflate: [test_fusion.py](tests/test_fusion.py#L28).
- Document absorption and combined evidence: [test_fusion.py](tests/test_fusion.py#L39).
- Word-range match box: [test_engine_api.py](tests/test_engine_api.py#L150).
- Two PII hits classify an opaque image as `PRIVATE_DOCUMENT` and absorb inner findings: [test_engine_api.py](tests/test_engine_api.py#L196).
