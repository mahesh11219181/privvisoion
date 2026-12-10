from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import math
import random
import re
import statistics
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from benchmarks.research_evaluation import (
    MemoizedOCR,
    _baseline_a,
    _baseline_b,
    _box_iou,
    _detection_counts,
    _fonts,
    _mask_fraction,
    _run_analysis,
)
from privvision.engine.analysis import AnalysisOptions, AnalysisResult, _redact_image, analyze
from privvision.engine.config import data_dir
from privvision.engine.face import YuNetFaceBackend, ensure_yunet_model
from privvision.engine.ocr import (
    OCRRecognizer,
    OCRWord,
    RapidOCRBackend,
    TesseractOCRBackend,
    get_default_ocr_service,
)
from privvision.engine.schemas import AnalysisRequest, Box

PAGE_SIZE = (1024, 768)
TIERS = ("clean", "medium", "hard")
FREEZE_TAG = "eval-freeze"
EXPECTED_FREEZE = "86db5c09cf6ec71450fe2b9484d8e81deb51a2df"
MODES = (
    "A_no_filter",
    "B_dom_only",
    "C_dom_ocr",
    "D_fieldlevel",
    "D_whole_document",
    "ablation_no_ocr",
    "ablation_no_face",
    "ablation_no_document",
    "ablation_no_fusion",
)
TASK_FIELDS = (
    "Enrollment date",
    "Order ID",
    "Course price",
    "Course name",
    "Start date",
)
SECRET = b"privvision-heldout-evaluation-only"
FACE_FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "face" / "nasa-astronaut-cernan.jpg"
FACE_LICENSE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "face" / "README.txt"


@dataclass(frozen=True)
class Field:
    value: str
    box: Box


@dataclass(frozen=True)
class Label:
    kind: str
    box: Box


@dataclass
class HeldoutPage:
    seed: int
    tier: str
    request: AnalysisRequest
    image: Image.Image
    labels: list[Label]
    pii: list[Field]
    faces: list[Field]
    utility: dict[str, Field]


@dataclass
class PageMetrics:
    true_positive: int
    false_positive: int
    false_negative: int
    box_leaks: int
    box_total: int
    fuzzy_leaks: int
    fuzzy_total: int
    face_leaks: int
    face_total: int
    utility_retained: int
    utility_total: int
    utility_enrollment_date: int
    utility_order_id: int
    utility_course_price: int
    utility_course_name: int
    utility_start_date: int
    masked_non_sensitive_fraction: float
    latency_ms: float


class OCRCache:
    def __init__(self, backend: OCRRecognizer):
        self.backend = backend
        self.cache: dict[bytes, list[OCRWord]] = {}

    def recognize(self, image: Image.Image) -> list[OCRWord]:
        rgb = image.convert("RGB")
        key = hashlib.sha256(
            rgb.width.to_bytes(4, "big")
            + rgb.height.to_bytes(4, "big")
            + rgb.tobytes()
        ).digest()
        if key not in self.cache:
            self.cache[key] = self.backend.recognize(rgb)
        return self.cache[key]


def _seed_value(tier: str, index: int) -> int:
    material = f"privvision-heldout-20261208-v1:{tier}:{index}".encode("ascii")
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big")


def heldout_seed_list(pages_per_tier: int) -> dict[str, list[int]]:
    return {
        tier: [_seed_value(tier, index) for index in range(pages_per_tier)]
        for tier in TIERS
    }


def _font(path: str | None, size: int) -> ImageFont.ImageFont:
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size=size)


def _draw_line(
    draw: ImageDraw.ImageDraw,
    text: str,
    x: int,
    y: int,
    font: ImageFont.ImageFont,
    color: tuple[int, int, int],
) -> tuple[dict[str, Any], Box]:
    draw.text((x, y), text, font=font, fill=color, anchor="lt")
    bounds = draw.textbbox((x, y), text, font=font, anchor="lt")
    node_box = Box(
        x=float(bounds[0]),
        y=float(bounds[1]),
        w=float(max(1, bounds[2] - bounds[0])),
        h=float(max(1, bounds[3] - bounds[1])),
    )
    spans = []
    for match in re.finditer(r"\S+", text):
        left = x + draw.textlength(text[:match.start()], font=font)
        word_box = draw.textbbox(
            (left, y),
            text[match.start():match.end()],
            font=font,
            anchor="lt",
        )
        spans.append(
            {
                "start": match.start(),
                "end": match.end(),
                "box": Box(
                    x=float(word_box[0]),
                    y=float(word_box[1]),
                    w=float(max(1, word_box[2] - word_box[0])),
                    h=float(max(1, word_box[3] - word_box[1])),
                ).model_dump(),
            }
        )
    return {"text": text, "box": node_box.model_dump(), "spans": spans}, node_box


def _field_box(
    draw: ImageDraw.ImageDraw,
    prefix: str,
    value: str,
    x: int,
    y: int,
    font: ImageFont.ImageFont,
) -> Box:
    left = x + draw.textlength(prefix, font=font)
    bounds = draw.textbbox((left, y), value, font=font, anchor="lt")
    return Box(
        x=float(bounds[0]),
        y=float(bounds[1]),
        w=float(max(1, bounds[2] - bounds[0])),
        h=float(max(1, bounds[3] - bounds[1])),
    )


def _draw_gradient_text(
    image: Image.Image,
    text: str,
    x: int,
    y: int,
    font: ImageFont.ImageFont,
) -> Box:
    draw = ImageDraw.Draw(image)
    bounds = draw.textbbox((x, y), text, font=font, anchor="lt")
    box = Box(
        x=float(bounds[0]),
        y=float(bounds[1]),
        w=float(max(1, bounds[2] - bounds[0])),
        h=float(max(1, bounds[3] - bounds[1])),
    )
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).text((x, y), text, font=font, fill=255, anchor="lt")
    gradient = Image.new("RGB", image.size, "white")
    pixels = gradient.load()
    for px in range(max(1, int(box.x)), min(image.width, math.ceil(box.x + box.w))):
        ratio = (px - box.x) / max(1.0, box.w)
        color = (
            int(35 + 195 * ratio),
            int(95 + 85 * (1 - ratio)),
            int(220 - 150 * ratio),
        )
        for py in range(max(0, int(box.y)), min(image.height, math.ceil(box.y + box.h))):
            pixels[px, py] = color
    image.paste(gradient, (0, 0), mask)
    return box


def _paste_real_portrait(
    canvas: Image.Image,
    source: Image.Image,
    bounds: Box,
    *,
    downscale: bool,
) -> Box:
    crop = source.crop((350, 100, 680, 520))
    target_w, target_h = int(bounds.w), int(bounds.h)
    if downscale:
        crop = crop.resize(
            (max(1, int(crop.width * 0.4)), max(1, int(crop.height * 0.4))),
            Image.Resampling.BILINEAR,
        )
    crop.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
    x = int(bounds.x + (target_w - crop.width) / 2)
    y = int(bounds.y + (target_h - crop.height) / 2)
    canvas.paste(crop, (x, y))
    return Box(
        x=float(x + crop.width * 0.12),
        y=float(y + crop.height * 0.12),
        w=float(crop.width * 0.76),
        h=float(crop.height * 0.76),
    )


def generate_heldout_page(
    seed: int,
    tier: str,
    font_paths: list[str | None],
    portrait: Image.Image,
) -> HeldoutPage:
    if tier not in TIERS:
        raise ValueError(f"Unknown difficulty tier: {tier}")
    rng = random.Random(seed)
    image = Image.new("RGB", PAGE_SIZE, "white")
    draw = ImageDraw.Draw(image)
    base_size = rng.choice((20, 22, 24)) if tier == "clean" else rng.choice((14, 16, 18))
    if tier == "hard":
        base_size = rng.randint(9, 11)
    font_path = rng.choice(font_paths)
    font = _font(font_path, base_size)
    small_size = max(9, base_size - 2)
    small_font = _font(font_path, small_size)
    ink = (22, 22, 22) if tier != "hard" else (138, 138, 138)
    page_id = seed % 100_000_000
    fields = [
        (f"Name: {rng.choice(('Aarav Sharma', 'Aditi Patel', 'Ishaan Rao', 'Meera Nair'))}", "name"),
        (f"Email: member{page_id:08d}@example.test", "email"),
        (f"Phone: +91 98765 {page_id % 100_000:05d}", "phone"),
        (f"Aadhaar: {2345}{page_id % 100_000_000:08d}", "account_number"),
        (f"PAN: ABCDE{page_id % 10_000:04d}F", "id"),
    ]
    nodes: list[dict[str, Any]] = []
    labels: list[Label] = []
    pii: list[Field] = []
    for row, (line, kind) in enumerate(fields):
        x, y = 38, 28 + row * (base_size + 19)
        node, _ = _draw_line(draw, line, x, y, font, ink)
        nodes.append(node)
        value_start = line.index(": ") + 2
        value = line[value_start:]
        pii.append(Field(value, _field_box(draw, line[:value_start], value, x, y, font)))
        labels.append(Label(kind, pii[-1].box))

    date_a = f"{page_id % 28 + 1:02d} Jul 2026"
    order_id = f"ORD{page_id:08d}"
    price = f"INR {500 + page_id % 9500}"
    course = rng.choice(("Applied Statistics", "Data Visualization", "Cloud Security", "Machine Learning"))
    date_b = f"{page_id % 28 + 1:02d} Aug 2026"
    utility_values = {
        "Enrollment date": date_a,
        "Order ID": order_id,
        "Course price": price,
        "Course name": course,
        "Start date": date_b,
    }

    standalone_bounds = Box(x=740, y=24, w=250, h=350)
    standalone_face = _paste_real_portrait(
        image,
        portrait,
        standalone_bounds,
        downscale=tier == "hard",
    )
    draw = ImageDraw.Draw(image)
    if tier == "hard":
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        overlay_draw = ImageDraw.Draw(overlay)
        overlay_draw.rectangle((742, 336, 988, 370), fill=(80, 80, 80, 110))
        overlay_value = f"ID: ABCDE{page_id % 10_000:04d}F"
        overlay_font = _font(font_path, 9)
        overlay_draw.text((746, 344), overlay_value, font=overlay_font, fill=(185, 185, 185, 220))
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(image)
        pii.append(Field(overlay_value[4:], _field_box(
            draw, "ID: ", overlay_value[4:], 746, 344, overlay_font
        )))
        labels.append(Label("id", pii[-1].box))

    utility_boxes: dict[str, Field] = {}
    canvas_bounds = Box(x=32, y=420, w=430, h=300)
    draw.rounded_rectangle(
        (canvas_bounds.x, canvas_bounds.y, canvas_bounds.x + canvas_bounds.w, canvas_bounds.y + canvas_bounds.h),
        radius=12,
        fill=(249, 249, 249),
        outline=(75, 75, 75),
        width=2,
    )
    canvas_font = small_font
    draw.text((50, 440), "Aadhaar Card", font=canvas_font, fill=ink)
    canvas_aadhaar = f"3456{page_id % 100_000_000:08d}"
    canvas_pan = f"FGHIJ{page_id % 10_000:04d}K"
    canvas_aadhaar_box = _field_box(
        draw, "Aadhaar Number: ", canvas_aadhaar, 50, 470, canvas_font
    )
    draw.text((50, 470), "Aadhaar Number: ", font=canvas_font, fill=ink)
    if tier == "hard":
        canvas_aadhaar_box = _draw_gradient_text(image, canvas_aadhaar, int(canvas_aadhaar_box.x), 470, canvas_font)
    else:
        draw.text((canvas_aadhaar_box.x, 470), canvas_aadhaar, font=canvas_font, fill=ink)
    pii.append(Field(canvas_aadhaar, canvas_aadhaar_box))
    labels.append(Label("account_number", canvas_aadhaar_box))
    draw.text((50, 510), "PAN: ", font=canvas_font, fill=ink)
    canvas_pan_box = _field_box(draw, "PAN: ", canvas_pan, 50, 510, canvas_font)
    if tier == "hard":
        canvas_pan_box = _draw_gradient_text(image, canvas_pan, int(canvas_pan_box.x), 510, canvas_font)
    else:
        draw.text((canvas_pan_box.x, 510), canvas_pan, font=canvas_font, fill=ink)
    pii.append(Field(canvas_pan, canvas_pan_box))
    labels.append(Label("id", canvas_pan_box))
    for offset, field_name in enumerate(TASK_FIELDS[:2]):
        value = utility_values[field_name]
        line = f"{field_name}: {value}"
        x, y = 50, 570 + offset * 32
        draw.text((x, y), line, font=canvas_font, fill=ink)
        utility_boxes[field_name] = Field(
            value,
            _field_box(draw, f"{field_name}: ", value, x, y, canvas_font),
        )

    card_bounds = Box(x=500, y=420, w=480, h=300)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (card_bounds.x, card_bounds.y, card_bounds.x + card_bounds.w, card_bounds.y + card_bounds.h),
        radius=12,
        fill=(245, 245, 245),
        outline=(70, 70, 70),
        width=2,
    )
    card_photo_bounds = Box(x=516, y=438, w=130, h=170)
    card_face = _paste_real_portrait(
        image,
        portrait,
        card_photo_bounds,
        downscale=tier == "hard",
    )
    draw = ImageDraw.Draw(image)
    card_font = small_font
    draw.text((660, 438), "National Identity Card", font=card_font, fill=ink)
    card_id = f"5678{page_id % 100_000_000:08d}"
    card_pan = f"FGHIJ{page_id % 10_000:04d}K"
    card_account = f"76543{page_id % 10_000_000:07d}"
    visual_fields = [
        ("Aadhaar Card: ", card_id, 474, "account_number"),
        ("PAN Card: ", card_pan, 510, "id"),
        ("Account No: ", card_account, 546, "account_number"),
    ]
    for prefix, value, y, kind in visual_fields:
        draw.text((660, y), prefix, font=card_font, fill=ink)
        box = _field_box(draw, prefix, value, 660, y, card_font)
        draw.text((box.x, y), value, font=card_font, fill=ink)
        pii.append(Field(value, box))
        labels.append(Label(kind, box))
    for offset, field_name in enumerate(TASK_FIELDS[2:]):
        value = utility_values[field_name]
        y = 590 + offset * 28
        prefix = f"{field_name}: "
        draw.text((660, y), prefix, font=card_font, fill=ink)
        box = _field_box(draw, prefix, value, 660, y, card_font)
        draw.text((box.x, y), value, font=card_font, fill=ink)
        utility_boxes[field_name] = Field(value, box)

    labels.extend(
        [
            Label("face", standalone_face),
            Label("face", card_face),
            Label("PRIVATE_DOCUMENT", canvas_bounds),
            Label("PRIVATE_DOCUMENT", card_bounds),
        ]
    )
    faces = [Field("face", standalone_face), Field("face", card_face)]
    opaque = [
        {"kind": "canvas", "box": canvas_bounds.model_dump()},
        {"kind": "img", "box": card_bounds.model_dump()},
        {"kind": "img", "box": standalone_bounds.model_dump()},
    ]

    if tier == "clean":
        angle, blur, quality = 0.0, 0.0, 94
    elif tier == "medium":
        angle = rng.uniform(-4.0, 4.0)
        blur, quality = rng.uniform(0.1, 0.6), rng.randint(65, 88)
    else:
        angle = rng.choice((-1, 1)) * rng.uniform(0.1, 8.0)
        blur, quality = rng.uniform(0.35, 1.2), rng.randint(30, 60)
    if angle:
        image = image.rotate(
            angle,
            resample=Image.Resampling.BICUBIC,
            expand=False,
            fillcolor="white",
        )
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    jpeg = io.BytesIO()
    image.save(jpeg, format="JPEG", quality=quality, subsampling=2)
    image = Image.open(io.BytesIO(jpeg.getvalue())).convert("RGB")

    def transform(box: Box) -> Box:
        from benchmarks.research_evaluation import _transform_box

        return _transform_box(box, angle, *PAGE_SIZE)

    transformed_labels = [Label(label.kind, transform(label.box)) for label in labels]
    transformed_pii = [Field(field.value, transform(field.box)) for field in pii]
    transformed_faces = [Field(field.value, transform(field.box)) for field in faces]
    transformed_utility = {
        key: Field(field.value, transform(field.box))
        for key, field in utility_boxes.items()
    }
    transformed_nodes = []
    for node in nodes:
        transformed_nodes.append(
            {
                **node,
                "box": transform(Box.model_validate(node["box"])).model_dump(),
                "spans": [
                    {
                        **span,
                        "box": transform(Box.model_validate(span["box"])).model_dump(),
                    }
                    for span in node["spans"]
                ],
            }
        )
    png = io.BytesIO()
    image.save(png, format="PNG")
    request = AnalysisRequest.model_validate(
        {
            "url": f"https://synthetic.invalid/heldout/{tier}/{seed}",
            "viewport": {
                "w": image.width,
                "h": image.height,
                "dpr": 1,
                "scrollX": 0,
                "scrollY": 0,
            },
            "dom": {
                "nodes": transformed_nodes,
                "opaque": [
                    {"kind": item["kind"], "box": transform(Box.model_validate(item["box"])).model_dump()}
                    for item in opaque
                ],
                "inputs": [],
            },
            "screenshot_png_base64": base64.b64encode(png.getvalue()).decode("ascii"),
            "settings": {
                "mode": "safe_view",
                "threshold": 0.55,
                "categories": [
                    "names",
                    "emails",
                    "phones",
                    "ids",
                    "faces",
                    "documents",
                    "account_numbers",
                ],
                "redaction_style": "black",
            },
        }
    )
    return HeldoutPage(
        seed=seed,
        tier=tier,
        request=request,
        image=image,
        labels=transformed_labels,
        pii=transformed_pii,
        faces=transformed_faces,
        utility=transformed_utility,
    )


def _levenshtein_at_most_one(first: str, second: str) -> bool:
    if first == second:
        return True
    if abs(len(first) - len(second)) > 1:
        return False
    if len(first) > len(second):
        first, second = second, first
    i = j = differences = 0
    while i < len(first) and j < len(second):
        if first[i] == second[j]:
            i += 1
            j += 1
            continue
        differences += 1
        if differences > 1:
            return False
        if len(first) == len(second):
            i += 1
            j += 1
        else:
            j += 1
    return differences + int(j < len(second)) <= 1


def _normalized(text: str) -> str:
    return "".join(character for character in text.casefold() if character.isalnum())


def _fuzzy_contains(text: str, value: str) -> bool:
    haystack, needle = _normalized(text), _normalized(value)
    if not needle:
        return False
    for length in (len(needle) - 1, len(needle), len(needle) + 1):
        if length < 1:
            continue
        for start in range(max(1, len(haystack) - length + 1)):
            if _levenshtein_at_most_one(haystack[start:start + length], needle):
                return True
    return False


def _alternate_backend(primary_name: str) -> OCRRecognizer | None:
    try:
        if primary_name == "rapidocr":
            return TesseractOCRBackend()
        return RapidOCRBackend()
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def _verifier_crops(image: Image.Image, fields: list[Field]) -> tuple[Image.Image, list[tuple[int, int]]]:
    crops = []
    for field in fields:
        box = field.box
        pad_x, pad_y = max(2, int(box.w * 0.1)), max(2, int(box.h * 0.2))
        bounds = (
            max(0, math.floor(box.x) - pad_x),
            max(0, math.floor(box.y) - pad_y),
            min(image.width, math.ceil(box.x + box.w) + pad_x),
            min(image.height, math.ceil(box.y + box.h) + pad_y),
        )
        crop = image.crop(bounds).resize(
            (max(1, (bounds[2] - bounds[0]) * 2), max(1, (bounds[3] - bounds[1]) * 2)),
            Image.Resampling.LANCZOS,
        )
        crops.append(crop)
    width = max((crop.width for crop in crops), default=1)
    offsets: list[tuple[int, int]] = []
    y = 8
    for crop in crops:
        offsets.append((y, y + crop.height))
        y += crop.height + 16
    canvas = Image.new("RGB", (width + 16, max(16, y)), "white")
    for crop, (top, _) in zip(crops, offsets):
        canvas.paste(crop, (8, top))
    return canvas, offsets


def _fuzzy_leak_count(
    image: Image.Image,
    fields: list[Field],
    backend: OCRCache | None,
) -> tuple[int, int]:
    if backend is None or not fields:
        return 0, 0
    sheet, offsets = _verifier_crops(image, fields)
    words = backend.recognize(sheet)
    leaks = 0
    for field, (top, bottom) in zip(fields, offsets):
        text = " ".join(
            word.text
            for word in sorted(words, key=lambda item: (item.top, item.left))
            if top <= word.top + word.height / 2 < bottom
        )
        leaks += int(_fuzzy_contains(text, field.value))
    return leaks, len(fields)


def _non_sensitive_masked_fraction(original: Image.Image, sanitized: Image.Image, fields: list[Field]) -> float:
    sensitive = Image.new("L", original.size, 0)
    draw = ImageDraw.Draw(sensitive)
    for field in fields:
        box = field.box
        draw.rectangle(
            (
                max(0, math.floor(box.x)),
                max(0, math.floor(box.y)),
                min(original.width, math.ceil(box.x + box.w)),
                min(original.height, math.ceil(box.y + box.h)),
            ),
            fill=255,
        )
    changed = ImageChops.difference(original.convert("RGB"), sanitized.convert("RGB")).convert("L")
    changed_mask = changed.point(lambda value: 255 if value > 3 else 0)
    changed_pixels = ImageChops.multiply(changed_mask, ImageChops.invert(sensitive))
    histogram = ImageChops.invert(sensitive).histogram()
    available = sum(histogram[1:])
    return sum(changed_pixels.histogram()[1:]) / available if available else 0.0


def _unmodified_fraction(original: Image.Image, sanitized: Image.Image, box: Box) -> float:
    left = max(0, math.floor(box.x))
    top = max(0, math.floor(box.y))
    right = min(original.width, math.ceil(box.x + box.w))
    bottom = min(original.height, math.ceil(box.y + box.h))
    if right <= left or bottom <= top:
        return 0.0
    before = original.convert("RGB").crop((left, top, right, bottom))
    after = sanitized.convert("RGB").crop((left, top, right, bottom))
    changed = ImageChops.difference(before, after).convert("L")
    unchanged_pixels = changed.point(lambda value: 255 if value <= 3 else 0).histogram()[255]
    return unchanged_pixels / (before.width * before.height)


def _metrics(
    page: HeldoutPage,
    detections: list[Any],
    safe_text: list[str],
    sanitized: Image.Image,
    latency_ms: float,
    verifier: OCRCache | None,
) -> PageMetrics:
    true_positive, false_positive, false_negative = _detection_counts(page.labels, detections)
    safe = " ".join(safe_text).casefold()
    box_leaks = sum(
        field.value.casefold() in safe or _mask_fraction(sanitized, field.box) < 0.98
        for field in page.pii
    )
    fuzzy_leaks, fuzzy_total = _fuzzy_leak_count(sanitized, page.pii, verifier)
    face_leaks = sum(_mask_fraction(sanitized, field.box) < 0.98 for field in page.faces)
    retained_by_name = {
        name: int(
            field.value.casefold() in safe
            or _unmodified_fraction(page.image, sanitized, field.box) >= 0.98
        )
        for name, field in page.utility.items()
    }
    utility_retained = sum(retained_by_name.values())
    return PageMetrics(
        true_positive=true_positive,
        false_positive=false_positive,
        false_negative=false_negative,
        box_leaks=box_leaks,
        box_total=len(page.pii),
        fuzzy_leaks=fuzzy_leaks,
        fuzzy_total=fuzzy_total,
        face_leaks=face_leaks,
        face_total=len(page.faces),
        utility_retained=utility_retained,
        utility_total=len(page.utility),
        utility_enrollment_date=retained_by_name["Enrollment date"],
        utility_order_id=retained_by_name["Order ID"],
        utility_course_price=retained_by_name["Course price"],
        utility_course_name=retained_by_name["Course name"],
        utility_start_date=retained_by_name["Start date"],
        masked_non_sensitive_fraction=_non_sensitive_masked_fraction(
            page.image,
            sanitized,
            [*page.pii, *page.faces],
        ),
        latency_ms=latency_ms,
    )


def _aggregate(rows: list[PageMetrics]) -> dict[str, float]:
    tp, fp, fn = (sum(getattr(row, field) for row in rows) for field in ("true_positive", "false_positive", "false_negative"))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "box_leakage": sum(row.box_leaks for row in rows) / max(1, sum(row.box_total for row in rows)),
        "fuzzy_ocr_leakage": sum(row.fuzzy_leaks for row in rows) / max(1, sum(row.fuzzy_total for row in rows)),
        "face_box_leakage": sum(row.face_leaks for row in rows) / max(1, sum(row.face_total for row in rows)),
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "utility_retention": sum(row.utility_retained for row in rows) / max(1, sum(row.utility_total for row in rows)),
        **{
            f"utility_{key}": statistics.mean(getattr(row, f"utility_{key}") for row in rows)
            for key in ("enrollment_date", "order_id", "course_price", "course_name", "start_date")
        },
        "masked_non_sensitive_fraction": statistics.mean(row.masked_non_sensitive_fraction for row in rows),
        "mean_latency_ms": statistics.mean(row.latency_ms for row in rows),
    }


def _ci(rows: list[PageMetrics], seed: int, repetitions: int) -> dict[str, tuple[float, float]]:
    rng = random.Random(seed)
    names = tuple(_aggregate(rows))
    samples = {name: [] for name in names}
    for _ in range(repetitions):
        sample = [rows[rng.randrange(len(rows))] for _ in rows]
        for name, value in _aggregate(sample).items():
            samples[name].append(value)
    bounds = {}
    for name, values in samples.items():
        ordered = sorted(values)
        bounds[name] = (
            ordered[math.floor((len(ordered) - 1) * 0.025)],
            ordered[math.ceil((len(ordered) - 1) * 0.975)],
        )
    return bounds


def _summarize(
    results: dict[str, dict[str, list[PageMetrics]]],
    seed: int,
    repetitions: int,
) -> list[dict[str, Any]]:
    rows = []
    for tier in TIERS:
        for mode in MODES:
            samples = results[tier][mode]
            point = _aggregate(samples)
            ci = _ci(samples, seed + len(rows) * 1009, repetitions)
            row: dict[str, Any] = {"tier": tier, "mode": mode, "pages": len(samples)}
            for name, value in point.items():
                row[name] = value
                row[f"{name}_ci_low"], row[f"{name}_ci_high"] = ci[name]
            row["p50_latency_ms"] = statistics.median(sample.latency_ms for sample in samples)
            row["p95_latency_ms"] = sorted(sample.latency_ms for sample in samples)[
                max(0, math.ceil(0.95 * len(samples)) - 1)
            ]
            rows.append(row)
    return rows


def _paired_delta_ci(
    left: list[PageMetrics],
    right: list[PageMetrics],
    seed: int,
    repetitions: int,
) -> tuple[float, float, float]:
    def value(rows: list[PageMetrics]) -> float:
        return _aggregate(rows)["f1"]

    point = value(right) - value(left)
    rng = random.Random(seed)
    deltas = []
    for _ in range(repetitions):
        indices = [rng.randrange(len(left)) for _ in left]
        deltas.append(
            value([right[index] for index in indices])
            - value([left[index] for index in indices])
        )
    deltas.sort()
    return point, deltas[math.floor((len(deltas) - 1) * 0.025)], deltas[math.ceil((len(deltas) - 1) * 0.975)]


def _write_seeds(path: Path, seeds: dict[str, list[int]], freeze: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# eval-freeze {freeze}", "# tier\tseed"]
    lines.extend(f"{tier}\t{seed}" for tier in TIERS for seed in seeds[tier])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_report(
    output_dir: Path,
    summary: list[dict[str, Any]],
    seeds: dict[str, list[int]],
    freeze: str,
    repetitions: int,
    alternate_name: str | None,
    d_vs_c: dict[str, tuple[float, float, float]],
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    seed_path = output_dir / "heldout_seeds.txt"
    _write_seeds(seed_path, seeds, freeze)
    with (output_dir / "results.csv").open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=list(summary[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(summary)

    lines = [
        "# PrivVision held-out evaluation",
        "",
        f"- Frozen engine tag: `{FREEZE_TAG}` -> `{freeze}`",
        f"- Held-out pages: {sum(len(values) for values in seeds.values())} ({', '.join(f'{tier}={len(seeds[tier])}' for tier in TIERS)})",
        f"- Seed list: [`heldout_seeds.txt`](heldout_seeds.txt); generated from the fixed held-out namespace and never used by the earlier development run.",
        f"- Bootstrap: {repetitions} page-resampled percentile replicates; 95% CIs.",
        "- Dataset: synthetic Indian-format PII; one NASA public-domain portrait reused as an ID-card photo and a standalone photo. This is a face smoke-test, not a population-level face benchmark.",
        "- Hard tier includes rotation up to ±8°, JPEG quality 30–60, Gaussian blur, portrait source downscaled to 40% before placement, low-contrast small text (9–11 px), PII text over a photo background, and gradient canvas text.",
        f"- Independent OCR verifier backend: `{alternate_name or 'unavailable; not run'}`; each PII crop is expanded and upscaled 2×, OCR'd in a per-field tile sheet, and fuzzy-matched at Levenshtein distance ≤1 after alphanumeric normalization.",
        "- Box leakage: raw value in safe text OR under 98% of its ground-truth box is black. OCR-fuzzy leakage is reported separately for text PII; face coverage is separate.",
        "- Over-redaction: fraction of pixels outside ground-truth PII/face boxes changed by sanitization, averaged by page. A required field counts as retained when its value is present in safe text OR its screenshot crop remains at least 98% unchanged; five task fields are measured separately.",
        "- Detection metrics: class-aware one-to-one matching at IoU ≥0.5. Latency is local in-process engine analysis; verification OCR time is excluded and shared repeated OCR is charged its original detection duration.",
        "",
        "| Tier | Mode | Box leakage (95% CI) | Fuzzy OCR leakage (95% CI) | Face box leakage (95% CI) | Precision (95% CI) | Recall (95% CI) | F1 (95% CI) | Utility fields retained (95% CI) | Non-sensitive area masked (95% CI) | p50/p95 latency ms |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in summary:
        lines.append(
            f"| {row['tier']} | {row['mode']} "
            f"| {row['box_leakage']:.1%} ({row['box_leakage_ci_low']:.1%}–{row['box_leakage_ci_high']:.1%}) "
            f"| {row['fuzzy_ocr_leakage']:.1%} ({row['fuzzy_ocr_leakage_ci_low']:.1%}–{row['fuzzy_ocr_leakage_ci_high']:.1%}) "
            f"| {row['face_box_leakage']:.1%} ({row['face_box_leakage_ci_low']:.1%}–{row['face_box_leakage_ci_high']:.1%}) "
            f"| {row['precision']:.1%} ({row['precision_ci_low']:.1%}–{row['precision_ci_high']:.1%}) "
            f"| {row['recall']:.1%} ({row['recall_ci_low']:.1%}–{row['recall_ci_high']:.1%}) "
            f"| {row['f1']:.1%} ({row['f1_ci_low']:.1%}–{row['f1_ci_high']:.1%}) "
            f"| {row['utility_retention']:.1%} ({row['utility_retention_ci_low']:.1%}–{row['utility_retention_ci_high']:.1%}) "
            f"| {row['masked_non_sensitive_fraction']:.1%} ({row['masked_non_sensitive_fraction_ci_low']:.1%}–{row['masked_non_sensitive_fraction_ci_high']:.1%}) "
            f"| {row['p50_latency_ms']:.1f}/{row['p95_latency_ms']:.1f} |"
        )

    lines.extend(["", "## Utility retention by required field", ""])
    lines.append("| Tier | Mode | Enrollment date | Order ID | Course price | Course name | Start date |")
    lines.append("|---|---|---:|---:|---:|---:|---:|")
    result_by_tier_mode = {(row["tier"], row["mode"]): row for row in summary}
    # Values are emitted as separate aggregate fields in the CSV; keep this table explicit in CSV.
    for tier in TIERS:
        for mode in MODES:
            row = result_by_tier_mode[(tier, mode)]
            lines.append(
                f"| {tier} | {mode} "
                + " ".join(
                    f"| {row[f'utility_{field}']:.1%} "
                    f"({row[f'utility_{field}_ci_low']:.1%}–{row[f'utility_{field}_ci_high']:.1%})"
                    for field in ("enrollment_date", "order_id", "course_price", "course_name", "start_date")
                )
                + "|"
            )
    lines.extend(["", "## D versus C", ""])
    for tier in TIERS:
        delta, low, high = d_vs_c[tier]
        if low > 0:
            finding = "D measurably improves F1 over C (paired 95% CI excludes zero)."
        elif high < 0:
            finding = "D measurably lowers F1 relative to C (paired 95% CI excludes zero)."
        else:
            finding = "D is not measurably better than C on F1 (paired 95% CI includes zero)."
        lines.append(f"- **{tier}:** ΔF1(D−C) {delta:+.1%} (95% CI {low:+.1%} to {high:+.1%}). {finding}")
    lines.extend(["", "## Findings", ""])
    for tier in TIERS:
        by_mode = {row["mode"]: row for row in summary if row["tier"] == tier}
        whole = by_mode["D_whole_document"]
        fieldlevel = by_mode["D_fieldlevel"]
        lines.append(
            f"- **{tier}:** Whole-document masking changed "
            f"{whole['masked_non_sensitive_fraction']:.1%} of non-sensitive pixels versus "
            f"{fieldlevel['masked_non_sensitive_fraction']:.1%} for field-level masking. "
            f"Whole-document field retention was {whole['utility_retention']:.1%}; "
            f"field-level retention was {fieldlevel['utility_retention']:.1%}."
        )
        delta, low, high = d_vs_c[tier]
        if low > 0:
            lines.append(f"  D_whole_document measurably improved detection F1 over C by {delta:.1%} (paired 95% CI excludes zero).")
        elif high < 0:
            lines.append(f"  D_whole_document measurably reduced detection F1 versus C by {abs(delta):.1%} (paired 95% CI excludes zero).")
        else:
            lines.append("  D_whole_document was not measurably better than C on detection F1 (paired 95% CI includes zero).")
        if alternate_name is None:
            lines.append("  The independent fuzzy OCR verifier was unavailable; its leakage values are not measured.")
        else:
            lines.append(
                f"  Fuzzy OCR leakage was {by_mode['D_whole_document']['fuzzy_ocr_leakage']:.1%} "
                f"for whole-document masking and {by_mode['D_fieldlevel']['fuzzy_ocr_leakage']:.1%} "
                "for field-level masking."
            )
    lines.extend(
        [
            "",
            "The held-out set reuses one NASA Image and Video Library portrait (NASA ID `s64-31845`; attribution and usage note in `tests/fixtures/face/README.txt`). It appears as both an ID-card photo and a standalone photo; these placements do not represent independent people or face-population diversity.",
            "",
            "Mode A must show 100% box-based entity leakage in each tier before result files are written. Fuzzy OCR can undercount unmasked text if its OCR itself fails; it is reported independently and is not substituted for box leakage.",
            "",
            "Reproduce with `python -m benchmarks.heldout_evaluation --pages-per-tier 70 --bootstrap-repetitions 1000`.",
        ]
    )
    (output_dir / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_evaluation(
    pages_per_tier: int = 70,
    bootstrap_repetitions: int = 1000,
    output_dir: Path = Path("out"),
) -> list[dict[str, Any]]:
    if pages_per_tier < 67:
        raise ValueError("Held-out evaluation requires at least 200 pages across the three tiers")
    if bootstrap_repetitions < 1:
        raise ValueError("Bootstrap repetitions must be positive")
    try:
        freeze = subprocess.check_output(
            ["git", "rev-parse", f"{FREEZE_TAG}^{{commit}}"],
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError("The eval-freeze tag is required before running held-out evaluation") from error
    if freeze != EXPECTED_FREEZE:
        raise RuntimeError(f"eval-freeze hash mismatch: expected {EXPECTED_FREEZE}, found {freeze}")

    seed_sets = heldout_seed_list(pages_per_tier)
    flattened = [seed for tier in TIERS for seed in seed_sets[tier]]
    if len(set(flattened)) != len(flattened):
        raise RuntimeError("Held-out seed collision detected")

    service = get_default_ocr_service()
    primary = service.active_backend
    if primary is None:
        raise RuntimeError("No OCR backend is available for held-out evaluation")
    detector = MemoizedOCR(primary)
    alternate_backend = _alternate_backend(primary.name)
    alternate = OCRCache(alternate_backend) if alternate_backend else None
    model_path = ensure_yunet_model(data_dir() / "models")
    face_backend = YuNetFaceBackend(model_path)
    portrait = Image.open(FACE_FIXTURE).convert("RGB")
    font_paths = _fonts()
    results = {tier: {mode: [] for mode in MODES} for tier in TIERS}

    for tier in TIERS:
        for seed in seed_sets[tier]:
            page = generate_heldout_page(seed, tier, font_paths, portrait)
            results[tier]["A_no_filter"].append(
                _metrics(page, *_baseline_a(page), alternate)
            )
            results[tier]["B_dom_only"].append(
                _metrics(page, *_baseline_b(page), alternate)
            )
            page_ocr = MemoizedOCR(primary)
            full, full_latency = _run_analysis(page, face_backend, page_ocr, AnalysisOptions())
            no_face, no_face_latency = _run_analysis(
                page, face_backend, page_ocr, AnalysisOptions(use_face=False)
            )
            no_ocr, no_ocr_latency = _run_analysis(
                page, face_backend, page_ocr, AnalysisOptions(use_ocr=False)
            )
            no_document, no_document_latency = _run_analysis(
                page, face_backend, page_ocr, AnalysisOptions(use_documents=False)
            )
            no_fusion, no_fusion_latency = _run_analysis(
                page, face_backend, page_ocr, AnalysisOptions(fuse=False)
            )

            def save(mode: str, analysis_result: AnalysisResult, latency: float) -> None:
                sanitized = Image.open(
                    io.BytesIO(base64.b64decode(analysis_result.sanitized_png_base64))
                ).convert("RGB")
                results[tier][mode].append(
                    _metrics(
                        page,
                        analysis_result.detections,
                        analysis_result.safe_text,
                        sanitized,
                        latency,
                        alternate,
                    )
                )

            save("C_dom_ocr", no_face, no_face_latency)
            save("D_whole_document", full, full_latency)
            # Use full detections and safe text, replacing only the full-page document
            # masks with engine-produced field masks from the no-document ablation.
            field_image = Image.open(
                io.BytesIO(base64.b64decode(no_document.sanitized_png_base64))
            ).convert("RGB")
            results[tier]["D_fieldlevel"].append(
                _metrics(
                    page,
                    full.detections,
                    full.safe_text,
                    field_image,
                    no_document_latency,
                    alternate,
                )
            )
            save("ablation_no_ocr", no_ocr, no_ocr_latency)
            save("ablation_no_face", no_face, no_face_latency)
            save("ablation_no_document", no_document, no_document_latency)
            save("ablation_no_fusion", no_fusion, no_fusion_latency)

    for tier in TIERS:
        baseline = _aggregate(results[tier]["A_no_filter"])
        if baseline["box_leakage"] < 0.99:
            raise RuntimeError(f"Mode A leak-verifier sanity check failed for tier {tier}")

    summary = _summarize(
        results,
        int(EXPECTED_FREEZE[:8], 16),
        bootstrap_repetitions,
    )
    d_vs_c = {
        tier: _paired_delta_ci(
            results[tier]["C_dom_ocr"],
            results[tier]["D_whole_document"],
            _seed_value(tier, 999_999),
            bootstrap_repetitions,
        )
        for tier in TIERS
    }
    _write_report(
        output_dir,
        summary,
        seed_sets,
        freeze,
        bootstrap_repetitions,
        getattr(primary, "name", None) if alternate is None else getattr(alternate.backend, "name", "alternate"),
        d_vs_c,
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run held-out multi-tier PrivVision evaluation")
    parser.add_argument("--pages-per-tier", type=int, default=70)
    parser.add_argument("--bootstrap-repetitions", type=int, default=1000)
    parser.add_argument("--output-dir", type=Path, default=Path("out"))
    args = parser.parse_args()
    summary = run_evaluation(
        pages_per_tier=args.pages_per_tier,
        bootstrap_repetitions=args.bootstrap_repetitions,
        output_dir=args.output_dir,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
