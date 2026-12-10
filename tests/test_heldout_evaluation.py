from __future__ import annotations

from PIL import Image, ImageDraw

from benchmarks.heldout_evaluation import (
    FACE_FIXTURE,
    Field,
    _fuzzy_contains,
    _non_sensitive_masked_fraction,
    _unmodified_fraction,
    _verifier_crops,
    generate_heldout_page,
    heldout_seed_list,
)
from benchmarks.research_evaluation import _fonts
from privvision.engine.schemas import Box


def test_heldout_seeds_are_unique_and_separate_from_known_dev_seeds():
    seeds = heldout_seed_list(70)
    flattened = [seed for tier in seeds.values() for seed in tier]

    assert len(flattened) == 210
    assert len(set(flattened)) == len(flattened)
    assert not {42, 100, 20260417}.intersection(flattened)


def test_tiers_include_real_face_photos_and_five_required_task_fields():
    portrait = Image.open(FACE_FIXTURE).convert("RGB")
    page = generate_heldout_page(
        heldout_seed_list(1)["hard"][0],
        "hard",
        _fonts(),
        portrait,
    )

    assert len(page.utility) == 5
    assert set(page.utility) == {
        "Enrollment date",
        "Order ID",
        "Course price",
        "Course name",
        "Start date",
    }
    assert len(page.faces) == 2
    assert len(page.pii) >= 10
    assert [item.kind for item in page.request.dom.opaque] == ["canvas", "img", "img"]
    card = page.request.dom.opaque[1].box
    standalone = page.request.dom.opaque[2].box
    for face, photo in ((page.faces[1].box, card), (page.faces[0].box, standalone)):
        assert photo.x <= face.x
        assert photo.y <= face.y
        assert face.x + face.w <= photo.x + photo.w
        assert face.y + face.h <= photo.y + photo.h
    assert all(8 <= field.box.h <= 24 for field in page.pii[:5])


def test_heldout_generator_is_deterministic_for_same_tier_and_seed():
    portrait = Image.open(FACE_FIXTURE).convert("RGB")
    seed = heldout_seed_list(1)["medium"][0]

    first = generate_heldout_page(seed, "medium", _fonts(), portrait)
    second = generate_heldout_page(seed, "medium", _fonts(), portrait)

    assert first.request.screenshot_png_base64 == second.request.screenshot_png_base64
    assert first.pii == second.pii
    assert first.utility == second.utility


def test_fuzzy_verifier_matches_only_within_one_character():
    assert _fuzzy_contains("member12345678@example.test", "member12345678@example.test")
    assert _fuzzy_contains("member1234567@example.test", "member12345678@example.test")
    assert not _fuzzy_contains("member123456@example.test", "member12345678@example.test")


def test_verifier_tiles_are_upscaled_twice_and_keep_each_roi_separate():
    image = Image.new("RGB", (40, 30), "white")
    fields = [
        Field("one", Box(x=5, y=5, w=10, h=8)),
        Field("two", Box(x=20, y=10, w=8, h=6)),
    ]

    sheet, offsets = _verifier_crops(image, fields)

    assert sheet.width >= 40
    assert len(offsets) == 2
    assert offsets[0][1] < offsets[1][0]
    assert offsets[1][1] <= sheet.height


def test_non_sensitive_area_mask_metric_excludes_ground_truth_sensitive_boxes():
    original = Image.new("RGB", (10, 10), "white")
    sanitized = original.copy()
    ImageDraw.Draw(sanitized).rectangle((0, 0, 4, 9), fill="black")
    sensitive = Field("secret", Box(x=0, y=0, w=2, h=10))

    fraction = _non_sensitive_masked_fraction(original, sanitized, [sensitive])

    assert abs(fraction - 2 / 7) < 0.02


def test_utility_field_is_retained_when_its_screenshot_pixels_survive():
    original = Image.new("RGB", (20, 20), "white")
    field = Field("price", Box(x=4, y=4, w=8, h=6))

    assert _unmodified_fraction(original, original.copy(), field.box) == 1.0
    masked = original.copy()
    ImageDraw.Draw(masked).rectangle((4, 4, 11, 9), fill="black")
    assert _unmodified_fraction(original, masked, field.box) == 0.0
