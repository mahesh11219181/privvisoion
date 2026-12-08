from __future__ import annotations

import random

from PIL import Image, ImageDraw

from benchmarks.research_evaluation import (
    _baseline_a,
    _mask_fraction,
    _page_metrics,
    generate_page,
)

from privvision.engine.analysis import _redact_image
from privvision.engine.schemas import Box


def test_seeded_generator_produces_exact_ground_truth_and_opaque_regions():
    page = generate_page(7, random.Random(42), [None])
    repeated = generate_page(7, random.Random(42), [None])

    assert page.request.screenshot_png_base64 == repeated.request.screenshot_png_base64
    assert len(page.occurrences) == 8
    assert {label.kind for label in page.labels} == {
        "name",
        "email",
        "phone",
        "account_number",
        "id",
        "PRIVATE_DOCUMENT",
        "face",
    }
    assert [element.kind for element in page.request.dom.opaque] == ["canvas", "img"]
    assert all(
        occurrence.box.x >= 0
        and occurrence.box.y >= 0
        and occurrence.box.x + occurrence.box.w <= page.image.width
        and occurrence.box.y + occurrence.box.h <= page.image.height
        for occurrence in page.occurrences
    )


def test_no_filter_baseline_is_a_total_leak_verifier():
    page = generate_page(0, random.Random(100), [None])

    metrics = _page_metrics(page, *_baseline_a(page))

    assert metrics.entity_leaks == metrics.entity_total
    assert metrics.page_leak == 1


def test_redaction_padding_covers_fractional_ground_truth_edges():
    image = Image.new("RGB", (32, 32), "white")
    ImageDraw.Draw(image).rectangle((8, 8, 20, 20), fill="black")
    ground_truth = Box(x=8, y=8, w=13, h=13)
    detection = Box(x=8.5, y=8.5, w=12, h=12)

    sanitized = _redact_image(image, [detection], "black")

    assert _mask_fraction(sanitized, ground_truth) == 1.0
