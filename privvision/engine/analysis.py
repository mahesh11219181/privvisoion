from __future__ import annotations

import base64
import hashlib
import hmac
import io
import math
import re
import time
from dataclasses import dataclass, field
from typing import Iterable

from PIL import Image, ImageFilter

from .face import FaceBackend
from .ocr import OCRRecognizer, OCRService, get_default_ocr_service
from .schemas import AnalysisRequest, Box, DOMAnalysisRequest, Detection, TextSpan

_PATTERNS: dict[str, re.Pattern[str]] = {
    "emails": re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
    "ids": re.compile(
        r"\b(?:[A-Z]{5}\d{4}[A-Z]|\d{3}[- ]?\d{2}[- ]?\d{4}|[A-Z]{1,3}\d{6,12})\b",
        re.I,
    ),
    "account_numbers": re.compile(r"(?<!\d)\d{8,20}(?!\d)"),
    "phones": re.compile(r"(?<!\w)(?:\+?\d[\d(). \-]{6,}\d)(?!\w)"),
    "names": re.compile(
        r"(?i)(?:\bname\b|\bpatient\b|\baccount holder\b)\s*[:=]\s*"
        r"([A-Z][a-z]{1,30}(?:\s+[A-Z][a-z]{1,30}){1,2})"
    ),
}
_SENSITIVE_CATEGORIES = set(_PATTERNS)
_DOCUMENT_CUE = re.compile(
    r"\b(?:passport|driver(?:'s)? license|identity card|national id|aadhaar card|pan card|"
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


@dataclass
class DOMAnalysisResult:
    detections: list[Detection]
    safe_text: list[str]
    latency_ms: dict[str, float]
    cache_hit: bool = False


@dataclass(frozen=True)
class AnalysisOptions:
    use_ocr: bool = True
    use_face: bool = True
    use_documents: bool = True
    fuse: bool = True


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
    spans: list[TextSpan] | None = None,
    dpr: float = 1.0,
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
                box=_match_box(start, end, box, spans, dpr),
                confidence=confidence,
                source=source,
                text_hash=digest_text(raw_value, secret),
                region_type=region_type,
            )
        )

    for start, end, value in reversed(replacements):
        text = f"{text[:start]}{value}{text[end:]}"
    return text, candidates


def _match_box(
    start: int,
    end: int,
    fallback: Box,
    spans: list[TextSpan] | None,
    dpr: float,
) -> Box:
    matching = [
        span.box
        for span in spans or ()
        if span.start < end and span.end > start
    ]
    if not matching:
        return fallback
    left = min(span.x for span in matching) * dpr
    top = min(span.y for span in matching) * dpr
    right = max(span.x + span.w for span in matching) * dpr
    bottom = max(span.y + span.h for span in matching) * dpr
    return Box(x=left, y=top, w=right - left, h=bottom - top)


def _overlap_ratio(first: Box, second: Box) -> float:
    left = max(first.x, second.x)
    top = max(first.y, second.y)
    right = min(first.x + first.w, second.x + second.w)
    bottom = min(first.y + first.h, second.y + second.h)
    intersection = max(0, right - left) * max(0, bottom - top)
    smaller = min(first.w * first.h, second.w * second.h)
    return intersection / smaller if smaller else 0


def _fuse(
    candidates: list[Candidate],
    *,
    preserve_tight_box: bool = True,
) -> list[Candidate]:
    fused: list[Candidate] = []
    for candidate in candidates:
        for prior in fused:
            if prior.kind == candidate.kind and _overlap_ratio(prior.box, candidate.box) >= 0.6:
                _merge_evidence(prior, candidate)
                prior.box = (
                    _fused_box(prior.box, candidate.box)
                    if preserve_tight_box
                    else _union_box(prior.box, candidate.box)
                )
                if candidate.region_type == "document":
                    prior.region_type = "document"
                break
        else:
            candidate.sources = candidate.sources or [candidate.source]
            fused.append(candidate)
    return fused


def _fused_box(first: Box, second: Box) -> Box:
    first_contains_second = (
        first.x <= second.x
        and first.y <= second.y
        and first.x + first.w >= second.x + second.w
        and first.y + first.h >= second.y + second.h
    )
    second_contains_first = (
        second.x <= first.x
        and second.y <= first.y
        and second.x + second.w >= first.x + first.w
        and second.y + second.h >= first.y + first.h
    )
    if first_contains_second:
        return second
    if second_contains_first:
        return first
    return _union_box(first, second)


def _union_box(first: Box, second: Box) -> Box:
    left = min(first.x, second.x)
    top = min(first.y, second.y)
    right = max(first.x + first.w, second.x + second.w)
    bottom = max(first.y + first.h, second.y + second.h)
    return Box(x=left, y=top, w=right - left, h=bottom - top)


def _merge_evidence(prior: Candidate, candidate: Candidate) -> None:
    prior_sources = prior.sources or [prior.source]
    candidate_sources = candidate.sources or [candidate.source]
    if any(source not in prior_sources for source in candidate_sources):
        prior.confidence = 1 - (1 - prior.confidence) * (1 - candidate.confidence)
    else:
        prior.confidence = max(prior.confidence, candidate.confidence)
    for source in candidate_sources:
        if source not in prior_sources:
            prior_sources.append(source)
    prior.sources = prior_sources


def _absorb_private_documents(candidates: list[Candidate]) -> list[Candidate]:
    documents = [candidate for candidate in candidates if candidate.kind == "PRIVATE_DOCUMENT"]
    absorbed: set[int] = set()
    for document in documents:
        for candidate in candidates:
            if candidate is document or candidate.kind == "PRIVATE_DOCUMENT":
                continue
            if _overlap_ratio(candidate.box, document.box) >= 0.6:
                _merge_evidence(document, candidate)
                absorbed.add(id(candidate))
    return [candidate for candidate in candidates if id(candidate) not in absorbed]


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


def _ocr(
    png_bytes: bytes,
    backend: OCRRecognizer | None = None,
) -> list[dict[str, str]]:
    try:
        image = Image.open(io.BytesIO(png_bytes))
        image.load()
    except (OSError, ValueError) as error:
        raise ValueError("OCR input must be a valid image") from error
    service = backend or get_default_ocr_service()
    return [
        {
            "text": word.text,
            "left": str(word.left),
            "top": str(word.top),
            "width": str(word.width),
            "height": str(word.height),
            "conf": str(word.confidence * 100),
        }
        for word in service.recognize(image)
    ]


def _redact_image(image: Image.Image, boxes: Iterable[Box], style: str) -> Image.Image:
    output = image.convert("RGB")
    for box in boxes:
        bounds = (
            max(0, math.floor(box.x) - 1),
            max(0, math.floor(box.y) - 1),
            min(output.width, math.ceil(box.x + box.w) + 1),
            min(output.height, math.ceil(box.y + box.h) + 1),
        )
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            continue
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


def _process_dom(
    request: DOMAnalysisRequest | AnalysisRequest, secret: bytes
) -> tuple[list[Candidate], list[Candidate], list[str], float]:
    dom_start = time.perf_counter()
    dpr = request.viewport.dpr
    enabled_categories = set(request.settings.categories)
    candidates: list[Candidate] = []
    redaction_candidates: list[Candidate] = []
    safe_text: list[str] = []

    for node in request.dom.nodes:
        pixel_box = Box(
            x=node.box.x * dpr,
            y=node.box.y * dpr,
            w=node.box.w * dpr,
            h=node.box.h * dpr,
        )
        clean_text, redactions = _redact_text(
            node.text,
            enabled_categories=_SENSITIVE_CATEGORIES,
            secret=secret,
            box=pixel_box,
            source="dom",
            region_type="text",
            confidence=0.99,
            spans=node.spans,
            dpr=dpr,
        )
        safe_text.append(clean_text)
        redaction_candidates.extend(redactions)
        _, found = _redact_text(
            node.text,
            enabled_categories=enabled_categories,
            secret=secret,
            box=pixel_box,
            source="dom",
            region_type="text",
            confidence=0.99,
            spans=node.spans,
            dpr=dpr,
        )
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
            credential = Candidate(
                kind="credential",
                box=pixel_box,
                confidence=1.0,
                source="dom",
                text_hash=digest_text(field.value, secret),
                region_type="input",
            )
            candidates.append(credential)
            redaction_candidates.append(credential)
        else:
            _, redactions = _redact_text(
                field.value,
                enabled_categories=_SENSITIVE_CATEGORIES,
                secret=secret,
                box=pixel_box,
                source="dom",
                region_type="input",
                confidence=0.99,
            )
            redaction_candidates.extend(redactions)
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
    return (
        candidates,
        redaction_candidates,
        safe_text,
        round((time.perf_counter() - dom_start) * 1000, 3),
    )


def _active(
    candidates: list[Candidate],
    threshold: float,
    *,
    fuse: bool = True,
) -> list[Candidate]:
    if not fuse:
        for item in candidates:
            item.sources = item.sources or [item.source]
        return [
            item
            for item in candidates
            if item.confidence >= threshold or item.kind in {"credential", "PRIVATE_DOCUMENT"}
        ]
    return [
        item
        for item in _fuse(_absorb_private_documents(candidates))
        if item.confidence >= threshold or item.kind in {"credential", "PRIVATE_DOCUMENT"}
    ]


def _detections(candidates: list[Candidate]) -> list[Detection]:
    return [
        Detection(
            id=f"detection-{index + 1}",
            kind=item.kind,
            box=item.box,
            conf=item.confidence,
            sources=sorted(set(item.sources)),
            text_hash=item.text_hash,
            region_type=item.region_type,
        )
        for index, item in enumerate(candidates)
    ]


def analyze_dom(request: DOMAnalysisRequest, secret: bytes) -> DOMAnalysisResult:
    total_start = time.perf_counter()
    candidates, _, safe_text, dom_latency = _process_dom(request, secret)
    active_candidates = _active(candidates, request.settings.threshold)
    total_latency = (time.perf_counter() - total_start) * 1000
    return DOMAnalysisResult(
        detections=_detections(active_candidates),
        safe_text=safe_text,
        latency_ms={"dom_ms": dom_latency, "total_ms": round(total_latency, 3)},
    )


def analyze(
    request: AnalysisRequest,
    secret: bytes,
    face_backend: FaceBackend | None = None,
    ocr_backend: OCRRecognizer | None = None,
    options: AnalysisOptions | None = None,
) -> AnalysisResult:
    total_start = time.perf_counter()
    options = options or AnalysisOptions()
    settings = request.settings
    enabled_categories = set(settings.categories)
    dpr = request.viewport.dpr
    candidates, redaction_candidates, safe_text, dom_latency = _process_dom(request, secret)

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

    ocr_rows = _ocr(png_bytes, ocr_backend) if options.use_ocr else []
    text_for_document_test: list[str] = []
    opaque_text: dict[int, list[str]] = {index: [] for index in range(len(request.dom.opaque))}
    opaque_pii_candidates: dict[int, list[Candidate]] = {
        index: [
            candidate
            for candidate in redaction_candidates
            if _overlap_ratio(
                candidate.box,
                Box(
                    x=element.box.x * dpr,
                    y=element.box.y * dpr,
                    w=element.box.w * dpr,
                    h=element.box.h * dpr,
                ),
            ) > 0
        ]
        for index, element in enumerate(request.dom.opaque)
    }
    for row in ocr_rows:
        text = row.get("text", "").strip()
        try:
            confidence = float(row.get("conf", "-1"))
            left, top = int(row["left"]), int(row["top"])
            width, height = int(row["width"]), int(row["height"])
        except (ValueError, KeyError):
            continue
        if not text or confidence < 0 or width <= 0 or height <= 0:
            continue
        pixel_box = Box(x=float(left), y=float(top), w=float(width), h=float(height))
        text_for_document_test.append(text)
        overlapping_regions = []
        for index, element in enumerate(request.dom.opaque):
            opaque_box = Box(
                x=element.box.x * dpr,
                y=element.box.y * dpr,
                w=element.box.w * dpr,
                h=element.box.h * dpr,
            )
            if _overlap_ratio(pixel_box, opaque_box) > 0:
                opaque_text[index].append(text)
                overlapping_regions.append(index)
        safe_word, redactions = _redact_text(
            text,
            enabled_categories=_SENSITIVE_CATEGORIES,
            secret=secret,
            box=pixel_box,
            source="ocr",
            region_type=_opaque_region(pixel_box, request.dom.opaque, dpr),
            confidence=max(0, min(1, confidence / 100)),
        )
        safe_text.append(safe_word)
        redaction_candidates.extend(redactions)
        for index in overlapping_regions:
            opaque_pii_candidates[index].extend(redactions)
        _, found = _redact_text(
            text,
            enabled_categories=enabled_categories,
            secret=secret,
            box=pixel_box,
            source="ocr",
            region_type=_opaque_region(pixel_box, request.dom.opaque, dpr),
            confidence=max(0, min(1, confidence / 100)),
        )
        candidates.extend(found)

    if options.use_documents:
        for index, element in enumerate(request.dom.opaque):
            hits: list[Candidate] = []
            for candidate in opaque_pii_candidates[index]:
                if not any(
                    prior.kind == candidate.kind and _overlap_ratio(prior.box, candidate.box) >= 0.6
                    for prior in hits
                ):
                    hits.append(candidate)
            has_document_cue = bool(_DOCUMENT_CUE.search(" ".join(opaque_text[index])))
            if has_document_cue or len(hits) >= 2:
                document = Candidate(
                    kind="PRIVATE_DOCUMENT",
                    box=Box(
                        x=element.box.x * dpr,
                        y=element.box.y * dpr,
                        w=element.box.w * dpr,
                        h=element.box.h * dpr,
                    ),
                    confidence=0.85,
                    source="document",
                    text_hash=digest_text("PRIVATE_DOCUMENT", secret),
                    region_type="document",
                )
                redaction_candidates.append(document)
                if "documents" in enabled_categories:
                    candidates.append(document)
        if not request.dom.opaque and _DOCUMENT_CUE.search(" ".join(text_for_document_test)):
            document = Candidate(
                kind="PRIVATE_DOCUMENT",
                box=Box(x=0, y=0, w=float(image.width), h=float(image.height)),
                confidence=0.85,
                source="document",
                text_hash=digest_text("PRIVATE_DOCUMENT", secret),
                region_type="document",
            )
            redaction_candidates.append(document)
            if "documents" in enabled_categories:
                candidates.append(document)

    if face_backend is not None and options.use_face:
        for face in face_backend.detect(image):
            candidate = Candidate(
                kind="face",
                box=face.box,
                confidence=face.confidence,
                source="face",
                text_hash=digest_text("face", secret),
                region_type="face",
            )
            redaction_candidates.append(candidate)
            if "faces" in enabled_categories:
                candidates.append(candidate)

    active_candidates = _active(candidates, settings.threshold, fuse=options.fuse)
    redaction_candidates = (
        _fuse(redaction_candidates, preserve_tight_box=False)
        if options.fuse
        else redaction_candidates
    )
    redaction_boxes = [item.box for item in redaction_candidates]
    sanitized = _redact_image(image, redaction_boxes, settings.redaction_style)
    image_buffer = io.BytesIO()
    sanitized.save(image_buffer, format="PNG")
    image_latency = (time.perf_counter() - image_start) * 1000

    detections = _detections(active_candidates)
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

