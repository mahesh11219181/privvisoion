from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Iterable

from PIL import Image, ImageFilter

from .schemas import AnalysisRequest, AnalysisSettings, Box, Detection

_PATTERNS: dict[str, re.Pattern[str]] = {
    "emails": re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
    "phones": re.compile(r"(?<!\w)(?:\+?\d[\d(). \-]{6,}\d)(?!\w)"),
    "ids": re.compile(r"\b(?:\d{3}[- ]?\d{2}[- ]?\d{4}|[A-Z]{1,3}\d{6,12})\b", re.I),
    "account_numbers": re.compile(r"(?<!\d)\d{8,20}(?!\d)"),
    "names": re.compile(
        r"(?i)(?:\bname\b|\bpatient\b|\baccount holder\b)\s*[:=]\s*"
        r"([A-Z][a-z]{1,30}(?:\s+[A-Z][a-z]{1,30}){1,2})"
    ),
}
_DOCUMENT_CUE = re.compile(
    r"\b(?:passport|driver(?:'s)? license|identity card|national id|"
    r"bank statement|account statement|credit card)\b",
    re.I,
)


@dataclass
class Candidate:
    kind: str
    box: Box
    confidence: float
    source: str
    text_hash: str
    region_type: str
    sources: list[str] = field(default_factory=list)


@dataclass
class AnalysisResult:
    detections: list[Detection]
    safe_text: list[str]
    sanitized_png_base64: str
    latency_ms: dict[str, float]
    cache_hit: bool = False


def digest_text(text: str, secret: bytes) -> str:
    normalized = " ".join(text.casefold().split()).encode("utf-8")
    return hmac.new(secret, normalized, hashlib.sha256).hexdigest()


def _kind_for_category(category: str) -> str:
    return {
        "emails": "email",
        "phones": "phone",
        "ids": "id",
        "account_numbers": "account_number",
        "names": "name",
    }[category]


def _redact_text(
    text: str,
    *,
    enabled_categories: set[str],
    secret: bytes,
    box: Box,
    source: str,
    region_type: str,
    confidence: float,
) -> tuple[str, list[Candidate]]:
    replacements: list[tuple[int, int, str]] = []
    candidates: list[Candidate] = []
    matches: list[tuple[int, int, str, str]] = []
    for category, pattern in _PATTERNS.items():
        if category not in enabled_categories:
            continue
        for match in pattern.finditer(text):
            raw_value = match.group(match.lastindex or 0)
            matches.append((match.start(match.lastindex or 0), match.end(match.lastindex or 0), category, raw_value))

    matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    occupied_until = -1
    for start, end, category, raw_value in matches:
        if start < occupied_until:
            continue
        occupied_until = end
        kind = _kind_for_category(category)
        replacements.append((start, end, f"[{kind.upper()}]"))
        candidates.append(
            Candidate(
                kind=kind,
                box=box,
                confidence=confidence,
                source=source,
                text_hash=digest_text(raw_value, secret),
                region_type=region_type,
            )
        )

    for start, end, value in reversed(replacements):
        text = f"{text[:start]}{value}{text[end:]}"
    return text, candidates


def _clip_box(box: Box, width: int, height: int) -> Box | None:
    x1, y1 = max(0, int(box.x)), max(0, int(box.y))
    x2, y2 = min(width, int(box.x + box.w)), min(height, int(box.y + box.h))
    if x2 <= x1 or y2 <= y1:
        return None
    return Box(x=float(x1), y=float(y1), w=float(x2 - x1), h=float(y2 - y1))


def _overlap_ratio(first: Box, second: Box) -> float:
    left = max(first.x, second.x)
    top = max(first.y, second.y)
    right = min(first.x + first.w, second.x + second.w)
    bottom = min(first.y + first.h, second.y + second.h)
    intersection = max(0, right - left) * max(0, bottom - top)
    smaller = min(first.w * first.h, second.w * second.h)
    return intersection / smaller if smaller else 0


def _fuse(candidates: list[Candidate]) -> list[Candidate]:
    fused: list[Candidate] = []
    for candidate in candidates:
        for prior in fused:
            if prior.kind == candidate.kind and _overlap_ratio(prior.box, candidate.box) >= 0.6:
                for source in candidate.sources or [candidate.source]:
                    if source not in prior.sources:
                        prior.sources.append(source)
                prior.box = Box(
                    x=min(prior.box.x, candidate.box.x),
                    y=min(prior.box.y, candidate.box.y),
                    w=max(prior.box.x + prior.box.w, candidate.box.x + candidate.box.w)
                    - min(prior.box.x, candidate.box.x),
                    h=max(prior.box.y + prior.box.h, candidate.box.y + candidate.box.h)
                    - min(prior.box.y, candidate.box.y),
                )
                if candidate.region_type == "document":
                    prior.region_type = "document"
                break
        else:
            candidate.sources = candidate.sources or [candidate.source]
            fused.append(candidate)
    return fused


def _opaque_region(box: Box, opaque: list, dpr: float) -> str:
    for element in opaque:
        scaled = Box(
            x=element.box.x * dpr,
            y=element.box.y * dpr,
            w=element.box.w * dpr,
            h=element.box.h * dpr,
        )
        if _overlap_ratio(box, scaled) > 0:
            return element.kind
    return "viewport"


def _ocr(png_bytes: bytes) -> list[dict[str, str]]:
    executable = shutil.which("tesseract")
    if executable is None:
        raise RuntimeError("Tesseract OCR is not installed")
    completed = subprocess.run(
        [executable, "stdin", "stdout", "-l", "eng", "tsv"],
        input=png_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=20,
    )
    if completed.returncode != 0:
        raise RuntimeError("Tesseract could not analyze the screenshot")
    return list(csv.DictReader(io.StringIO(completed.stdout.decode("utf-8", errors="replace")), delimiter="\t"))


def _redact_image(image: Image.Image, boxes: Iterable[Box], style: str) -> Image.Image:
    output = image.convert("RGB")
    for box in boxes:
        clipped = _clip_box(box, output.width, output.height)
        if clipped is None:
            continue
        bounds = (
            int(clipped.x),
            int(clipped.y),
            int(clipped.x + clipped.w),
            int(clipped.y + clipped.h),
        )
        if style == "black":
            output.paste((0, 0, 0), bounds)
        else:
            region = output.crop(bounds)
            if style == "blur":
                sanitized = region.filter(ImageFilter.GaussianBlur(radius=max(12, min(region.size) / 5)))
            else:
                small = region.resize(
                    (max(1, region.width // 12), max(1, region.height // 12)),
                    Image.Resampling.BILINEAR,
                )
                sanitized = small.resize(region.size, Image.Resampling.NEAREST)
            output.paste(sanitized, bounds)
    encoded = io.BytesIO()
    output.save(encoded, format="PNG")
    return output


def analyze(request: AnalysisRequest, secret: bytes) -> AnalysisResult:
    total_start = time.perf_counter()
    dom_start = time.perf_counter()
    settings = request.settings
    dpr = request.viewport.dpr
    enabled_categories = set(settings.categories)
    candidates: list[Candidate] = []
    safe_text: list[str] = []
    pixel_boxes: list[Box] = []

    for node in request.dom.nodes:
        pixel_box = Box(
            x=node.box.x * dpr,
            y=node.box.y * dpr,
            w=node.box.w * dpr,
            h=node.box.h * dpr,
        )
        clean_text, found = _redact_text(
            node.text,
            enabled_categories=enabled_categories,
            secret=secret,
            box=pixel_box,
            source="dom",
            region_type="text",
            confidence=0.99,
        )
        safe_text.append(clean_text)
        candidates.extend(found)

    for field in request.dom.inputs:
        input_type = field.input_type.casefold()
        pixel_box = Box(
            x=field.box.x * dpr,
            y=field.box.y * dpr,
            w=field.box.w * dpr,
            h=field.box.h * dpr,
        )
        if input_type == "password" and field.value:
            candidates.append(
                Candidate(
                    kind="credential",
                    box=pixel_box,
                    confidence=1.0,
                    source="dom",
                    text_hash=digest_text(field.value, secret),
                    region_type="input",
                )
            )
        else:
            _, found = _redact_text(
                field.value,
                enabled_categories=enabled_categories,
                secret=secret,
                box=pixel_box,
                source="dom",
                region_type="input",
                confidence=0.99,
            )
            candidates.extend(found)
    dom_latency = (time.perf_counter() - dom_start) * 1000

    image_start = time.perf_counter()
    try:
        png_bytes = base64.b64decode(request.screenshot_png_base64, validate=True)
    except (ValueError, base64.binascii.Error) as error:
        raise ValueError("screenshot_png_base64 must contain valid base64") from error
    try:
        image = Image.open(io.BytesIO(png_bytes))
        image.load()
    except (OSError, ValueError) as error:
        raise ValueError("screenshot_png_base64 must contain a valid PNG image") from error
    if image.format != "PNG":
        raise ValueError("screenshot_png_base64 must contain a PNG image")
    if image.width * image.height > 20_000_000:
        raise ValueError("Screenshot dimensions exceed the 20 megapixel limit")

    ocr_rows = _ocr(png_bytes)
    words: list[tuple[dict[str, str], Box]] = []
    text_for_document_test: list[str] = []
    for row in ocr_rows:
        text = row.get("text", "").strip()
        try:
            confidence = float(row.get("conf", "-1"))
            left, top = int(row["left"]), int(row["top"])
            width, height = int(row["width"]), int(row["height"])
        except (ValueError, KeyError):
            continue
        if not text or confidence < settings.threshold * 100 or width <= 0 or height <= 0:
            continue
        pixel_box = Box(x=float(left), y=float(top), w=float(width), h=float(height))
        words.append((row, pixel_box))
        text_for_document_test.append(text)
        safe_word, found = _redact_text(
            text,
            enabled_categories=enabled_categories,
            secret=secret,
            box=pixel_box,
            source="ocr",
            region_type=_opaque_region(pixel_box, request.dom.opaque, dpr),
            confidence=max(0, min(1, confidence / 100)),
        )
        safe_text.append(safe_word)
        candidates.extend(found)

    document_box: Box | None = None
    if "documents" in enabled_categories and _DOCUMENT_CUE.search(" ".join(text_for_document_test)):
        if request.dom.opaque:
            element = next(
                (item for item in request.dom.opaque if item.kind in {"img", "canvas", "embed", "object"}),
                request.dom.opaque[0],
            )
            document_box = Box(
                x=element.box.x * dpr,
                y=element.box.y * dpr,
                w=element.box.w * dpr,
                h=element.box.h * dpr,
            )
            region_type = "document"
        else:
            document_box = Box(x=0, y=0, w=float(image.width), h=float(image.height))
            region_type = "document"
        candidates.append(
            Candidate(
                kind="document",
                box=document_box,
                confidence=0.85,
                source="document",
                text_hash=digest_text("document", secret),
                region_type=region_type,
            )
        )

    fused = _fuse(candidates)
    active_candidates = [
        item
        for item in fused
        if item.confidence >= settings.threshold or item.kind in {"credential", "document"}
    ]
    redaction_boxes = [item.box for item in active_candidates]
    sanitized = _redact_image(image, redaction_boxes, settings.redaction_style)
    image_buffer = io.BytesIO()
    sanitized.save(image_buffer, format="PNG")
    image_latency = (time.perf_counter() - image_start) * 1000

    detections = [
        Detection(
            id=f"detection-{index + 1}",
            kind=item.kind,
            box=item.box,
            conf=item.confidence,
            sources=sorted(set(item.sources)),
            text_hash=item.text_hash,
            region_type=item.region_type,
        )
        for index, item in enumerate(active_candidates)
    ]
    total_latency = (time.perf_counter() - total_start) * 1000
    return AnalysisResult(
        detections=detections,
        safe_text=safe_text,
        sanitized_png_base64=base64.b64encode(image_buffer.getvalue()).decode("ascii"),
        latency_ms={
            "dom_ms": round(dom_latency, 3),
            "visual_ms": round(image_latency, 3),
            "total_ms": round(total_latency, 3),
        },
    )

