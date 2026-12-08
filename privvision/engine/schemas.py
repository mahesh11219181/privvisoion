from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Category = Literal[
    "names",
    "emails",
    "phones",
    "ids",
    "faces",
    "documents",
    "account_numbers",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Viewport(StrictModel):
    w: int = Field(gt=0, le=20000)
    h: int = Field(gt=0, le=20000)
    dpr: float = Field(gt=0, le=8)
    scrollX: float = Field(ge=0)
    scrollY: float = Field(ge=0)


class Box(StrictModel):
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    w: float = Field(gt=0)
    h: float = Field(gt=0)


class TextNode(StrictModel):
    text: str = Field(max_length=10000)
    box: Box
    spans: list[TextSpan] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def spans_fit_text(self):
        if any(span.end > len(self.text) for span in self.spans):
            raise ValueError("Text span exceeds its node text")
        return self


class TextSpan(StrictModel):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    box: Box

    @model_validator(mode="after")
    def end_after_start(self):
        if self.end <= self.start:
            raise ValueError("Text span end must be after its start")
        return self


class OpaqueElement(StrictModel):
    kind: Literal["canvas", "img", "embed", "object", "iframe", "video"]
    box: Box


class InputValue(StrictModel):
    value: str = Field(max_length=10000)
    input_type: str = Field(max_length=40)
    box: Box


class AnalysisSettings(StrictModel):
    mode: Literal["off", "mask", "safe_view"] = "mask"
    threshold: float = Field(default=0.55, ge=0, le=1)
    categories: list[Category] = Field(
        default_factory=lambda: [
            "names",
            "emails",
            "phones",
            "ids",
            "faces",
            "documents",
            "account_numbers",
        ],
        min_length=1,
        max_length=7,
    )
    redaction_style: Literal["black", "blur", "pixelate"] = "black"


class DOMSnapshot(StrictModel):
    nodes: list[TextNode] = Field(default_factory=list, max_length=8000)
    opaque: list[OpaqueElement] = Field(default_factory=list, max_length=1000)
    inputs: list[InputValue] = Field(default_factory=list, max_length=1000)


class AnalysisRequest(StrictModel):
    url: str = Field(max_length=4096)
    viewport: Viewport
    dom: DOMSnapshot
    screenshot_png_base64: str = Field(min_length=8, max_length=12_000_000)
    settings: AnalysisSettings


class DOMAnalysisRequest(StrictModel):
    url: str = Field(max_length=4096)
    viewport: Viewport
    dom: DOMSnapshot
    settings: AnalysisSettings


class Detection(StrictModel):
    id: str
    kind: str
    box: Box
    conf: float = Field(ge=0, le=1)
    sources: list[Literal["dom", "ocr", "face", "document"]]
    text_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    region_type: str


class AnalysisStats(StrictModel):
    latency_ms: dict[str, float]
    n_detections: int = Field(ge=0)
    privacy_score: float = Field(ge=0, le=100)
    cache_hit: bool = False


class AnalysisResponse(StrictModel):
    detections: list[Detection]
    safe_text: list[str]
    sanitized_png_base64: str
    stats: AnalysisStats


class SafeObservation(StrictModel):
    safe_text: list[str]
    sanitized_png_base64: str
    stats: AnalysisStats


class DOMAnalysisResponse(StrictModel):
    detections: list[Detection]
    safe_text: list[str]
    stats: AnalysisStats
