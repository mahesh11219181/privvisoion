from __future__ import annotations

import csv
import io
import logging
import shutil
import subprocess
import threading
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OCRWord:
    text: str
    left: int
    top: int
    width: int
    height: int
    confidence: float


class OCRRecognizer(Protocol):
    def recognize(self, image: Image.Image) -> list[OCRWord]: ...


class OCRBackend(OCRRecognizer, Protocol):
    name: str


class RapidOCRBackend:
    name = "rapidocr"

    def __init__(self):
        from rapidocr import RapidOCR

        self._engine = RapidOCR(
            params={
                "EngineConfig.onnxruntime.intra_op_num_threads": 4,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                "Det.limit_type": "max",
                "Det.limit_side_len": 1600,
                "Global.log_level": "error",
            }
        )
        self._lock = threading.Lock()

    def recognize(self, image: Image.Image) -> list[OCRWord]:
        with self._lock:
            result = self._engine(image.convert("RGB"))
        if result.txts is None or result.boxes is None or result.scores is None:
            return []
        words: list[OCRWord] = []
        for text, polygon, confidence in zip(result.txts, result.boxes, result.scores):
            if not text or len(polygon) < 4:
                continue
            left = min(float(point[0]) for point in polygon)
            top = min(float(point[1]) for point in polygon)
            right = max(float(point[0]) for point in polygon)
            bottom = max(float(point[1]) for point in polygon)
            if right <= left or bottom <= top:
                continue
            words.append(
                OCRWord(
                    text=str(text),
                    left=max(0, int(left)),
                    top=max(0, int(top)),
                    width=max(1, int(right - left)),
                    height=max(1, int(bottom - top)),
                    confidence=max(0.0, min(1.0, float(confidence))),
                )
            )
        return words


class TesseractOCRBackend:
    name = "tesseract"

    def __init__(self):
        self.executable = shutil.which("tesseract")
        if self.executable is None:
            raise RuntimeError("Tesseract is not installed")

    def recognize(self, image: Image.Image) -> list[OCRWord]:
        png = io.BytesIO()
        image.save(png, format="PNG")
        completed = subprocess.run(
            [self.executable, "stdin", "stdout", "-l", "eng", "tsv"],
            input=png.getvalue(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=20,
        )
        if completed.returncode != 0:
            raise RuntimeError("Tesseract could not analyze the screenshot")

        words: list[OCRWord] = []
        for row in csv.DictReader(
            io.StringIO(completed.stdout.decode("utf-8", errors="replace")),
            delimiter="\t",
        ):
            text = row.get("text", "").strip()
            try:
                confidence = float(row.get("conf", "-1"))
                left, top = int(row["left"]), int(row["top"])
                width, height = int(row["width"]), int(row["height"])
            except (ValueError, KeyError):
                continue
            if not text or confidence < 0 or width <= 0 or height <= 0:
                continue
            words.append(
                OCRWord(
                    text=text,
                    left=left,
                    top=top,
                    width=width,
                    height=height,
                    confidence=max(0.0, min(1.0, confidence / 100)),
                )
            )
        return words


class OCRService:
    def __init__(
        self,
        primary: OCRBackend | None,
        fallback: OCRBackend | None,
    ):
        self._primary = primary
        self._fallback = fallback
        self._active = primary or fallback
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self._active is not None

    @property
    def active_backend(self) -> OCRBackend | None:
        return self._active

    @property
    def fallback_backend(self) -> OCRBackend | None:
        return self._fallback if self._primary is not None else None

    def recognize(self, image: Image.Image) -> list[OCRWord]:
        with self._lock:
            if self._active is None:
                raise RuntimeError(
                    "No OCR backend is available; install RapidOCR or Tesseract"
                )
            try:
                return self._active.recognize(image)
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                if self._active is not self._primary or self._fallback is None:
                    raise
                logger.warning(
                    "OCR fallback activated: rapidocr failed with %s; switching to tesseract",
                    type(error).__name__,
                )
                self._active = self._fallback
                return self._fallback.recognize(image)


def create_ocr_service() -> OCRService:
    try:
        primary: OCRBackend | None = RapidOCRBackend()
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        logger.warning(
            "RapidOCR could not be initialized (%s)",
            type(error).__name__,
        )
        primary = None

    try:
        fallback: OCRBackend | None = TesseractOCRBackend()
    except RuntimeError:
        fallback = None

    return OCRService(primary, fallback)


_default_service: OCRService | None = None
_default_service_lock = threading.Lock()


def get_default_ocr_service() -> OCRService:
    global _default_service
    with _default_service_lock:
        if _default_service is None:
            _default_service = create_ocr_service()
        return _default_service
