from privvision.engine.analysis import Candidate, _absorb_private_documents, _active, _fuse
from privvision.engine.schemas import Box


def candidate(kind, source, confidence, box, sources=None):
    return Candidate(
        kind=kind,
        box=box,
        confidence=confidence,
        source=source,
        text_hash="0" * 64,
        region_type="text",
        sources=sources or [],
    )


def test_fusion_merges_distinct_sources_with_noisy_or_confidence():
    fused = _fuse([
        candidate("email", "dom", 0.6, Box(x=10, y=10, w=40, h=10)),
        candidate("email", "ocr", 0.5, Box(x=11, y=10, w=38, h=10)),
    ])

    assert len(fused) == 1
    assert fused[0].sources == ["dom", "ocr"]
    assert fused[0].confidence == 0.8


def test_repeated_same_source_does_not_inflate_confidence():
    fused = _fuse([
        candidate("email", "ocr", 0.6, Box(x=10, y=10, w=40, h=10)),
        candidate("email", "ocr", 0.5, Box(x=11, y=10, w=38, h=10)),
    ])

    assert len(fused) == 1
    assert fused[0].sources == ["ocr"]
    assert fused[0].confidence == 0.6


def test_fusion_keeps_the_tighter_box_when_a_broad_region_contains_it():
    tight = Box(x=76, y=4, w=188, h=18)
    broad = Box(x=20, y=0, w=360, h=28)
    fused = _fuse([
        candidate("email", "dom", 0.99, tight),
        candidate("email", "ocr", 0.95, broad),
    ])

    assert len(fused) == 1
    assert fused[0].box == tight


def test_redaction_fusion_keeps_union_coverage_for_contained_evidence():
    tight = Box(x=76, y=4, w=188, h=18)
    broad = Box(x=20, y=0, w=360, h=28)
    fused = _fuse(
        [
            candidate("account_number", "ocr", 0.95, broad),
            candidate("account_number", "dom", 0.99, tight),
        ],
        preserve_tight_box=False,
    )

    assert len(fused) == 1
    assert fused[0].box == broad


def test_fusion_ablation_preserves_detection_source_metadata():
    item = candidate("email", "dom", 0.99, Box(x=10, y=10, w=40, h=10))

    active = _active([item], threshold=0.5, fuse=False)

    assert active == [item]
    assert item.sources == ["dom"]


def test_private_document_absorbs_overlapping_pii_and_combines_evidence():
    document = candidate(
        "PRIVATE_DOCUMENT",
        "document",
        0.85,
        Box(x=0, y=0, w=200, h=120),
    )
    inner_email = candidate("email", "ocr", 0.9, Box(x=20, y=30, w=80, h=10))

    absorbed = _absorb_private_documents([document, inner_email])

    assert absorbed == [document]
    assert document.sources == ["document", "ocr"]
    assert document.confidence == 0.985
