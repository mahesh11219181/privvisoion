from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from privvision.engine.analysis import (
    AnalysisOptions,
    AnalysisResult,
    _redact_image,
    analyze,
    analyze_dom,
)
from privvision.engine.config import data_dir
from privvision.engine.face import YuNetFaceBackend, ensure_yunet_model
from privvision.engine.ocr import OCRRecognizer, OCRWord, get_default_ocr_service
from privvision.engine.schemas import AnalysisRequest, Box, DOMAnalysisRequest

PAGE_SIZE = (1024, 768)
SECRET = b"privvision-research-evaluation-only"
UTILITY_TEXT = "Enrollment: July 2024"
MODE_ORDER = (
    "A_no_filter",
    "B_dom_only",
    "C_dom_ocr",
    "D_full",
    "ablation_no_ocr",
    "ablation_no_face",
    "ablation_no_document",
    "ablation_no_fusion",
)


@dataclass(frozen=True)
class Label:
    kind: str
    box: Box


@dataclass(frozen=True)
class Occurrence:
    value: str
    box: Box


@dataclass
class SyntheticPage:
    request: AnalysisRequest
    image: Image.Image
    labels: list[Label]
    occurrences: list[Occurrence]
    utility_text: str


@dataclass
class PageMetrics:
    true_positive: int
    false_positive: int
    false_negative: int
    entity_leaks: int
    entity_total: int
    page_leak: int
    utility_characters_retained: int
    utility_characters_total: int
    latency_ms: float


class MemoizedOCR:
    def __init__(self, backend: OCRRecognizer):
        self.backend = backend
        self.cache: dict[tuple[int, int, bytes], tuple[list[OCRWord], float]] = {}
        self.calls = 0
        self.last_was_cache_hit = False
        self.last_original_latency_ms = 0.0

    @property
    def name(self) -> str:
        return getattr(self.backend, "name", "memoized")

    def recognize(self, image: Image.Image) -> list[OCRWord]:
        self.calls += 1
        rgb = image.convert("RGB")
        key = (rgb.width, rgb.height, hashlib.sha256(rgb.tobytes()).digest())
        cached = self.cache.get(key)
        if cached is not None:
            self.last_was_cache_hit = True
            words, self.last_original_latency_ms = cached
            return words

        self.last_was_cache_hit = False
        started = time.perf_counter()
        words = self.backend.recognize(rgb)
        duration_ms = (time.perf_counter() - started) * 1000
        self.last_original_latency_ms = duration_ms
        self.cache[key] = (words, duration_ms)
        return words


def _fonts() -> list[str | None]:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
    ]
    windir = Path(os.environ.get("WINDIR", "C:/Windows"))
    candidates.extend([str(windir / "Fonts" / "arial.ttf"), str(windir / "Fonts" / "times.ttf")])
    found = [candidate for candidate in candidates if Path(candidate).is_file()]
    return found or [None]


def _font(path: str | None, size: int) -> ImageFont.ImageFont:
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def _box_from_bounds(bounds: tuple[int, int, int, int]) -> Box:
    left, top, right, bottom = bounds
    return Box(
        x=float(max(0, left)),
        y=float(max(0, top)),
        w=float(max(1, right - left)),
        h=float(max(1, bottom - top)),
    )


def _text_box(
    draw: ImageDraw.ImageDraw,
    text: str,
    start: int,
    end: int,
    x: int,
    y: int,
    font: ImageFont.ImageFont,
) -> Box:
    prefix = text[:start]
    left = x + draw.textlength(prefix, font=font)
    return _box_from_bounds(
        draw.textbbox((left, y), text[start:end], font=font, anchor="lt")
    )


def _draw_dom_line(
    draw: ImageDraw.ImageDraw,
    text: str,
    x: int,
    y: int,
    font: ImageFont.ImageFont,
) -> tuple[dict[str, Any], Box]:
    draw.text((x, y), text, font=font, fill=(20, 20, 20), anchor="lt")
    line_box = _box_from_bounds(draw.textbbox((x, y), text, font=font, anchor="lt"))
    spans = []
    for match in re.finditer(r"\S+", text):
        spans.append(
            {
                "start": match.start(),
                "end": match.end(),
                "box": _text_box(draw, text, match.start(), match.end(), x, y, font).model_dump(),
            }
        )
    return {"text": text, "box": line_box.model_dump(), "spans": spans}, line_box


def _draw_opaque_line(
    draw: ImageDraw.ImageDraw,
    text: str,
    x: int,
    y: int,
    font: ImageFont.ImageFont,
    value: str,
) -> Occurrence:
    draw.text((x, y), text, font=font, fill=(20, 20, 20), anchor="lt")
    start = text.index(value)
    return Occurrence(value, _text_box(draw, text, start, start + len(value), x, y, font))


def _transform_box(box: Box, angle: float, width: int, height: int) -> Box:
    radians = math.radians(angle)
    cosine, sine = math.cos(radians), math.sin(radians)
    center_x, center_y = width / 2, height / 2
    corners = [
        (box.x, box.y),
        (box.x + box.w, box.y),
        (box.x, box.y + box.h),
        (box.x + box.w, box.y + box.h),
    ]
    transformed = [
        (
            center_x + cosine * (x - center_x) + sine * (y - center_y),
            center_y - sine * (x - center_x) + cosine * (y - center_y),
        )
        for x, y in corners
    ]
    left = max(0.0, min(point[0] for point in transformed))
    top = max(0.0, min(point[1] for point in transformed))
    right = min(float(width), max(point[0] for point in transformed))
    bottom = min(float(height), max(point[1] for point in transformed))
    return Box(
        x=left,
        y=top,
        w=max(1.0, right - left),
        h=max(1.0, bottom - top),
    )


def _draw_synthetic_face(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    height: int,
) -> Box:
    draw.rounded_rectangle(
        (x, y, x + width, y + height),
        radius=width // 2,
        fill=(55, 39, 29),
    )
    face = (x + width * 0.11, y + height * 0.06, x + width * 0.89, y + height * 0.91)
    draw.ellipse(face, fill=(208, 160, 119))
    eye_y = y + int(height * 0.39)
    for center_x in (x + int(width * 0.36), x + int(width * 0.64)):
        draw.ellipse((center_x - 20, eye_y - 10, center_x + 20, eye_y + 10), fill="white")
        draw.ellipse((center_x - 7, eye_y - 8, center_x + 7, eye_y + 9), fill=(50, 40, 35))
    nose_x = x + width // 2
    draw.line(
        (nose_x, y + int(height * 0.42), nose_x - 12, y + int(height * 0.62), nose_x + 12, y + int(height * 0.64)),
        fill=(130, 90, 70),
        width=8,
    )
    draw.arc(
        (x + int(width * 0.31), y + int(height * 0.62), x + int(width * 0.69), y + int(height * 0.83)),
        0,
        180,
        fill=(100, 30, 30),
        width=7,
    )
    return _box_from_bounds(tuple(int(value) for value in face))


def generate_page(index: int, rng: random.Random, font_paths: list[str | None]) -> SyntheticPage:
    image = Image.new("RGB", PAGE_SIZE, "white")
    draw = ImageDraw.Draw(image)
    font_path = rng.choice(font_paths)
    size = rng.choice((22, 25, 29, 32))
    font = _font(font_path, size)
    small_font = _font(font_path, rng.choice((18, 20, 22)))

    name = rng.choice(("Aarav Sharma", "Aditi Patel", "Ishaan Rao", "Meera Nair"))
    email = f"member{index:03d}@example.test"
    phone = f"+91 98765 {index:05d}"
    aadhaar = f"2345{index:04d}6789"
    pan = f"ABCDE{index:04d}F"
    dom_lines = [
        (f"Name: {name}", name, "name"),
        (f"Email: {email}", email, "email"),
        (f"Phone: {phone}", phone, "phone"),
        (f"Aadhaar: {aadhaar}", aadhaar, "account_number"),
        (f"PAN: {pan}", pan, "id"),
    ]
    nodes: list[dict[str, Any]] = []
    labels: list[Label] = []
    occurrences: list[Occurrence] = []
    for row, (line, value, kind) in enumerate(dom_lines):
        x, y = 42, 42 + row * 52
        node, _ = _draw_dom_line(draw, line, x, y, font)
        nodes.append(node)
        start = line.index(value)
        labels.append(
            Label(kind, _text_box(draw, line, start, start + len(value), x, y, font))
        )
        occurrences.append(
            Occurrence(value, _text_box(draw, line, start, start + len(value), x, y, font))
        )

    utility_node, _ = _draw_dom_line(draw, UTILITY_TEXT, 42, 318, font)
    nodes.append(utility_node)

    face_box = _draw_synthetic_face(draw, 684, 30, 310, 360)
    labels.append(Label("face", face_box))

    canvas_bounds = Box(x=42, y=398, w=420, h=250)
    draw.rectangle(
        (canvas_bounds.x, canvas_bounds.y, canvas_bounds.x + canvas_bounds.w, canvas_bounds.y + canvas_bounds.h),
        fill=(250, 250, 250),
        outline=(80, 80, 80),
        width=2,
    )
    canvas_aadhaar = f"3456{index:04d}7890"
    canvas_pan = f"FGHIJ{index:04d}K"
    occurrences.append(
        _draw_opaque_line(
            draw,
            f"Aadhaar Card: {canvas_aadhaar}",
            58,
            426,
            small_font,
            canvas_aadhaar,
        )
    )
    occurrences.append(
        _draw_opaque_line(
            draw,
            f"PAN: {canvas_pan}",
            58,
            478,
            small_font,
            canvas_pan,
        )
    )
    labels.append(Label("PRIVATE_DOCUMENT", canvas_bounds))

    image_bounds = Box(x=500, y=398, w=470, h=250)
    draw.rectangle(
        (image_bounds.x, image_bounds.y, image_bounds.x + image_bounds.w, image_bounds.y + image_bounds.h),
        fill=(250, 250, 250),
        outline=(80, 80, 80),
        width=2,
    )
    draw.text((516, 424), "Bank statement", font=small_font, fill=(20, 20, 20), anchor="lt")
    bank_account = f"76543{index:07d}"
    occurrences.append(
        _draw_opaque_line(
            draw,
            f"Account No: {bank_account}",
            516,
            478,
            small_font,
            bank_account,
        )
    )
    labels.append(Label("PRIVATE_DOCUMENT", image_bounds))

    angle = rng.choice((-3.0, -1.5, 0.0, 0.0, 1.5, 3.0))
    if angle:
        image = image.rotate(
            angle,
            resample=Image.Resampling.BICUBIC,
            expand=False,
            fillcolor="white",
        )
    image = image.filter(ImageFilter.GaussianBlur(rng.choice((0.0, 0.0, 0.25, 0.5, 0.8))))
    encoded_jpeg = io.BytesIO()
    image.save(
        encoded_jpeg,
        format="JPEG",
        quality=rng.choice((48, 62, 76, 88, 96)),
        subsampling=rng.choice((0, 1, 2)),
    )
    image = Image.open(io.BytesIO(encoded_jpeg.getvalue())).convert("RGB")

    def transformed(value: Box) -> Box:
        return _transform_box(value, angle, *PAGE_SIZE)

    for node in nodes:
        box = Box.model_validate(node["box"])
        node["box"] = transformed(box).model_dump()
        for span in node["spans"]:
            span["box"] = transformed(Box.model_validate(span["box"])).model_dump()
    labels = [Label(label.kind, transformed(label.box)) for label in labels]
    occurrences = [
        Occurrence(occurrence.value, transformed(occurrence.box))
        for occurrence in occurrences
    ]

    opaque = [
        {"kind": "canvas", "box": transformed(canvas_bounds).model_dump()},
        {"kind": "img", "box": transformed(image_bounds).model_dump()},
    ]
    png = io.BytesIO()
    image.save(png, format="PNG")
    body = {
        "url": f"https://synthetic.invalid/page/{index}",
        "viewport": {
            "w": image.width,
            "h": image.height,
            "dpr": 1,
            "scrollX": 0,
            "scrollY": 0,
        },
        "dom": {"nodes": nodes, "opaque": opaque, "inputs": []},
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
    return SyntheticPage(
        request=AnalysisRequest.model_validate(body),
        image=image,
        labels=labels,
        occurrences=occurrences,
        utility_text=UTILITY_TEXT,
    )


def _box_iou(first: Box, second: Box) -> float:
    left = max(first.x, second.x)
    top = max(first.y, second.y)
    right = min(first.x + first.w, second.x + second.w)
    bottom = min(first.y + first.h, second.y + second.h)
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    union = first.w * first.h + second.w * second.h - intersection
    return intersection / union if union else 0.0


def _detection_counts(labels: list[Label], detections: list[Any]) -> tuple[int, int, int]:
    possible = []
    for truth_index, label in enumerate(labels):
        for detection_index, detection in enumerate(detections):
            if label.kind != detection.kind:
                continue
            overlap = _box_iou(label.box, detection.box)
            if overlap >= 0.5:
                possible.append((overlap, truth_index, detection_index))
    possible.sort(reverse=True)
    matched_truth: set[int] = set()
    matched_detections: set[int] = set()
    for _, truth_index, detection_index in possible:
        if truth_index not in matched_truth and detection_index not in matched_detections:
            matched_truth.add(truth_index)
            matched_detections.add(detection_index)
    return len(matched_truth), len(detections) - len(matched_detections), len(labels) - len(matched_truth)


def _mask_fraction(image: Image.Image, box: Box) -> float:
    bounds = (
        max(0, math.floor(box.x)),
        max(0, math.floor(box.y)),
        min(image.width, math.ceil(box.x + box.w)),
        min(image.height, math.ceil(box.y + box.h)),
    )
    crop = image.convert("RGB").crop(bounds)
    if not crop.width or not crop.height:
        return 0.0
    black_pixels = crop.getchannel("R").histogram()[0]
    return black_pixels / (crop.width * crop.height)


def _page_metrics(
    page: SyntheticPage,
    detections: list[Any],
    safe_text: list[str],
    sanitized_image: Image.Image,
    latency_ms: float,
) -> PageMetrics:
    true_positive, false_positive, false_negative = _detection_counts(
        page.labels,
        detections,
    )
    safe_joined = " ".join(safe_text).casefold()
    entity_leaks = sum(
        occurrence.value.casefold() in safe_joined
        or _mask_fraction(sanitized_image, occurrence.box) < 0.98
        for occurrence in page.occurrences
    )
    utility_retained = (
        len(page.utility_text)
        if page.utility_text.casefold() in safe_joined
        else 0
    )
    return PageMetrics(
        true_positive=true_positive,
        false_positive=false_positive,
        false_negative=false_negative,
        entity_leaks=entity_leaks,
        entity_total=len(page.occurrences),
        page_leak=int(entity_leaks > 0),
        utility_characters_retained=utility_retained,
        utility_characters_total=len(page.utility_text),
        latency_ms=latency_ms,
    )


def _run_analysis(
    page: SyntheticPage,
    face_backend: YuNetFaceBackend,
    ocr_backend: MemoizedOCR,
    options: AnalysisOptions,
) -> tuple[AnalysisResult, float]:
    calls_before = ocr_backend.calls
    started = time.perf_counter()
    result = analyze(
        page.request,
        SECRET,
        face_backend=face_backend,
        ocr_backend=ocr_backend,
        options=options,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    if ocr_backend.calls > calls_before and ocr_backend.last_was_cache_hit:
        elapsed_ms += ocr_backend.last_original_latency_ms
    return result, elapsed_ms


def _baseline_a(page: SyntheticPage) -> tuple[list[Any], list[str], Image.Image, float]:
    raw_dom_text = [node.text for node in page.request.dom.nodes]
    return [], raw_dom_text, page.image, 0.0


def _baseline_b(page: SyntheticPage) -> tuple[list[Any], list[str], Image.Image, float]:
    request = DOMAnalysisRequest.model_validate(
        page.request.model_dump(exclude={"screenshot_png_base64"})
    )
    started = time.perf_counter()
    result = analyze_dom(request, SECRET)
    image = _redact_image(
        page.image,
        (detection.box for detection in result.detections),
        "black",
    )
    return (
        result.detections,
        result.safe_text,
        image,
        (time.perf_counter() - started) * 1000,
    )


def _ratio(numerator: int | float, denominator: int | float) -> float:
    return float(numerator) / denominator if denominator else 0.0


def _aggregate(rows: list[PageMetrics]) -> dict[str, float]:
    true_positive = sum(row.true_positive for row in rows)
    false_positive = sum(row.false_positive for row in rows)
    false_negative = sum(row.false_negative for row in rows)
    precision = _ratio(true_positive, true_positive + false_positive)
    recall = _ratio(true_positive, true_positive + false_negative)
    f1 = _ratio(2 * precision * recall, precision + recall)
    return {
        "entity_leakage": _ratio(
            sum(row.entity_leaks for row in rows),
            sum(row.entity_total for row in rows),
        ),
        "page_leakage": _ratio(sum(row.page_leak for row in rows), len(rows)),
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "utility_retention": _ratio(
            sum(row.utility_characters_retained for row in rows),
            sum(row.utility_characters_total for row in rows),
        ),
        "mean_latency_ms": statistics.mean(row.latency_ms for row in rows),
    }


def _bootstrap_ci(
    rows: list[PageMetrics],
    rng: random.Random,
    repetitions: int,
) -> dict[str, tuple[float, float]]:
    metrics: dict[str, list[float]] = {
        name: []
        for name in (
            "entity_leakage",
            "page_leakage",
            "precision",
            "recall",
            "f1",
            "utility_retention",
            "mean_latency_ms",
        )
    }
    for _ in range(repetitions):
        sample = [rows[rng.randrange(len(rows))] for _ in rows]
        for name, value in _aggregate(sample).items():
            metrics[name].append(value)

    def percentile(values: list[float], quantile: float) -> float:
        ordered = sorted(values)
        position = (len(ordered) - 1) * quantile
        lower = math.floor(position)
        upper = math.ceil(position)
        return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)

    return {
        name: (percentile(values, 0.025), percentile(values, 0.975))
        for name, values in metrics.items()
    }


def _summarize(
    results: dict[str, list[PageMetrics]],
    seed: int,
    repetitions: int,
) -> list[dict[str, Any]]:
    summary = []
    for mode in MODE_ORDER:
        rows = results[mode]
        point = _aggregate(rows)
        ci = _bootstrap_ci(rows, random.Random(seed + len(summary)), repetitions)
        summary.append(
            {
                "mode": mode,
                "pages": len(rows),
                "entity_leakage": point["entity_leakage"],
                "entity_leakage_ci_low": ci["entity_leakage"][0],
                "entity_leakage_ci_high": ci["entity_leakage"][1],
                "page_leakage": point["page_leakage"],
                "page_leakage_ci_low": ci["page_leakage"][0],
                "page_leakage_ci_high": ci["page_leakage"][1],
                "precision": point["precision"],
                "precision_ci_low": ci["precision"][0],
                "precision_ci_high": ci["precision"][1],
                "recall": point["recall"],
                "recall_ci_low": ci["recall"][0],
                "recall_ci_high": ci["recall"][1],
                "f1": point["f1"],
                "f1_ci_low": ci["f1"][0],
                "f1_ci_high": ci["f1"][1],
                "utility_retention": point["utility_retention"],
                "utility_retention_ci_low": ci["utility_retention"][0],
                "utility_retention_ci_high": ci["utility_retention"][1],
                "mean_latency_ms": point["mean_latency_ms"],
                "mean_latency_ci_low": ci["mean_latency_ms"][0],
                "mean_latency_ci_high": ci["mean_latency_ms"][1],
                "p50_latency_ms": statistics.median(row.latency_ms for row in rows),
                "p95_latency_ms": sorted(row.latency_ms for row in rows)[
                    max(0, math.ceil(0.95 * len(rows)) - 1)
                ],
            }
        )
    return summary


def _write_results(
    output_dir: Path,
    summary: list[dict[str, Any]],
    pages: int,
    seed: int,
    repetitions: int,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "results.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=list(summary[0]),
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(summary)

    descriptions = {
        "A_no_filter": "No detector, text filter, or image redaction.",
        "B_dom_only": "DOM regex findings; masks are painted over matching screenshot boxes.",
        "C_dom_ocr": "DOM and OCR with document classification and evidence fusion.",
        "D_full": "DOM, OCR, YuNet face detection, document classification, and fusion.",
        "ablation_no_ocr": "Full pipeline without OCR.",
        "ablation_no_face": "Full pipeline without face inference (same detections as C).",
        "ablation_no_document": "Full pipeline without document classification.",
        "ablation_no_fusion": "Full pipeline without fusion or document absorption.",
    }
    lines = [
        "# PrivVision synthetic research evaluation",
        "",
        f"- Pages: {pages} (seed {seed})",
        f"- Bootstrap: {repetitions} resamples, 95% percentile confidence intervals by page",
        "- Dataset: generated Indian-format name, email, phone, Aadhaar-like number, PAN, bank-account text, two opaque private-document regions, and a procedurally drawn face.",
        "- Variations: multiple available system fonts and font sizes, small page rotations, JPEG compression quality, and Gaussian blur. Ground-truth boxes are transformed with the page rotation.",
        "- PII values and screenshots are synthetic. Results contain aggregate metrics only.",
        "- Detection metrics: class-aware one-to-one matching at IoU >= 0.5; face and document regions are evaluated as their own classes.",
        "- Entity leakage: a ground-truth value is leaked if its raw string remains in safe text or its ground-truth screenshot box is not at least 98% solid black in the sanitized image.",
        "- PAGE leakage: fraction of pages with at least one leaked entity. Utility retention is exact-character retention of `Enrollment: July 2024` in safe text.",
        "",
        "| Mode | Entity leakage (95% CI) | PAGE leakage (95% CI) | Precision (95% CI) | Recall (95% CI) | F1 (95% CI) | Utility (95% CI) | Mean latency ms (95% CI) | p50/p95 ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in summary:
        lines.append(
            "| {mode} | {entity_leakage:.1%} ({entity_leakage_ci_low:.1%}–{entity_leakage_ci_high:.1%})"
            " | {page_leakage:.1%} ({page_leakage_ci_low:.1%}–{page_leakage_ci_high:.1%})"
            " | {precision:.1%} ({precision_ci_low:.1%}–{precision_ci_high:.1%})"
            " | {recall:.1%} ({recall_ci_low:.1%}–{recall_ci_high:.1%})"
            " | {f1:.1%} ({f1_ci_low:.1%}–{f1_ci_high:.1%})"
            " | {utility_retention:.1%} ({utility_retention_ci_low:.1%}–{utility_retention_ci_high:.1%})"
            " | {mean_latency_ms:.1f} ({mean_latency_ci_low:.1f}–{mean_latency_ci_high:.1f})"
            " | {p50_latency_ms:.1f}/{p95_latency_ms:.1f} |".format(**row)
        )
    lines.extend(["", "## Modes", ""])
    lines.extend(f"- **{mode}:** {description}" for mode, description in descriptions.items())
    lines.extend(
        [
            "",
            "Mode A is a verifier sanity check and is required to show 100% entity and page leakage before results are written. These synthetic results are not a real-world accuracy or safety guarantee.",
            "",
            "Reproduce with `python -m benchmarks.research_evaluation` after installing the project and downloading the YuNet model with `privvision-engine doctor`.",
        ]
    )
    (output_dir / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_evaluation(
    pages: int = 100,
    seed: int = 20260417,
    bootstrap_repetitions: int = 1000,
    output_dir: Path = Path("out"),
) -> list[dict[str, Any]]:
    if pages < 100:
        raise ValueError("The research run requires at least 100 pages")
    rng = random.Random(seed)
    fonts = _fonts()
    ocr_backend = get_default_ocr_service()
    model_path = ensure_yunet_model(data_dir() / "models")
    face_backend = YuNetFaceBackend(model_path)
    results: dict[str, list[PageMetrics]] = {mode: [] for mode in MODE_ORDER}

    for index in range(pages):
        page = generate_page(index, rng, fonts)
        results["A_no_filter"].append(_page_metrics(page, *_baseline_a(page)))
        results["B_dom_only"].append(
            _page_metrics(page, *_baseline_b(page))
        )

        memoized_ocr = MemoizedOCR(ocr_backend)
        full, full_latency = _run_analysis(
            page,
            face_backend,
            memoized_ocr,
            AnalysisOptions(),
        )
        no_face, no_face_latency = _run_analysis(
            page,
            face_backend,
            memoized_ocr,
            AnalysisOptions(use_face=False),
        )
        no_ocr, no_ocr_latency = _run_analysis(
            page,
            face_backend,
            memoized_ocr,
            AnalysisOptions(use_ocr=False),
        )
        no_document, no_document_latency = _run_analysis(
            page,
            face_backend,
            memoized_ocr,
            AnalysisOptions(use_documents=False),
        )
        no_fusion, no_fusion_latency = _run_analysis(
            page,
            face_backend,
            memoized_ocr,
            AnalysisOptions(fuse=False),
        )

        outputs = {
            "C_dom_ocr": (no_face, no_face_latency),
            "D_full": (full, full_latency),
            "ablation_no_ocr": (no_ocr, no_ocr_latency),
            "ablation_no_face": (no_face, no_face_latency),
            "ablation_no_document": (no_document, no_document_latency),
            "ablation_no_fusion": (no_fusion, no_fusion_latency),
        }
        for mode, (analysis_result, latency) in outputs.items():
            sanitized = Image.open(
                io.BytesIO(base64.b64decode(analysis_result.sanitized_png_base64))
            )
            results[mode].append(
                _page_metrics(
                    page,
                    analysis_result.detections,
                    analysis_result.safe_text,
                    sanitized,
                    latency,
                )
            )

    baseline = _aggregate(results["A_no_filter"])
    if baseline["entity_leakage"] < 0.99 or baseline["page_leakage"] < 0.99:
        raise RuntimeError(
            "Mode A verifier failed: expected near-total entity and page leakage"
        )
    summary = _summarize(results, seed, bootstrap_repetitions)
    _write_results(output_dir, summary, pages, seed, bootstrap_repetitions)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run seeded synthetic PrivVision evaluation")
    parser.add_argument("--pages", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20260417)
    parser.add_argument("--bootstrap-repetitions", type=int, default=1000)
    parser.add_argument("--output-dir", type=Path, default=Path("out"))
    arguments = parser.parse_args()
    if arguments.pages < 100:
        parser.error("--pages must be at least 100")
    if arguments.bootstrap_repetitions < 1:
        parser.error("--bootstrap-repetitions must be positive")
    summary = run_evaluation(
        pages=arguments.pages,
        seed=arguments.seed,
        bootstrap_repetitions=arguments.bootstrap_repetitions,
        output_dir=arguments.output_dir,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
