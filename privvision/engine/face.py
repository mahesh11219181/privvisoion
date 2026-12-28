from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.request import urlopen

from PIL import Image

from .schemas import Box

YUNET_MODEL_URL = (
    "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/"
    "models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
YUNET_MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
YUNET_MODEL_FILENAME = "face_detection_yunet_2023mar.onnx"
MAX_MODEL_BYTES = 2_000_000


@dataclass(frozen=True)
class FaceRegion:
    box: Box
    confidence: float


class FaceBackend(Protocol):
    name: str

    def detect(self, image: Image.Image) -> list[FaceRegion]: ...


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as model:
        for chunk in iter(lambda: model.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_yunet_model(model_dir: Path) -> Path:
    model_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    model_path = model_dir / YUNET_MODEL_FILENAME
    if model_path.exists():
        if _sha256(model_path) != YUNET_MODEL_SHA256:
            raise RuntimeError(f"YuNet model checksum mismatch: {model_path}")
        return model_path

    temporary_path: Path | None = None
    try:
        with urlopen(YUNET_MODEL_URL, timeout=30) as response:
            with tempfile.NamedTemporaryFile(dir=model_dir, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                total = 0
                while chunk := response.read(64 * 1024):
                    total += len(chunk)
                    if total > MAX_MODEL_BYTES:
                        raise RuntimeError("Downloaded YuNet model exceeds the size limit")
                    temporary.write(chunk)
        if _sha256(temporary_path) != YUNET_MODEL_SHA256:
            raise RuntimeError("Downloaded YuNet model failed SHA-256 verification")
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, model_path)
        return model_path
    except OSError as error:
        raise RuntimeError(f"Could not download YuNet model: {error}") from error
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


class YuNetFaceBackend:
    name = "yunet"

    def __init__(self, model_path: Path):
        import cv2
        import numpy

        if _sha256(model_path) != YUNET_MODEL_SHA256:
            raise RuntimeError(f"YuNet model checksum mismatch: {model_path}")
        self._cv2 = cv2
        self._numpy = numpy
        self._detector = cv2.FaceDetectorYN.create(
            str(model_path),
            "",
            (320, 320),
            0.6,
            0.3,
            5000,
        )
        self._lock = threading.Lock()
        try:
            self.detect(Image.new("RGB", (320, 320)))
        except cv2.error as error:
            raise RuntimeError("YuNet failed its CPU inference check") from error

    def detect(self, image: Image.Image) -> list[FaceRegion]:
        rgb = self._numpy.asarray(image.convert("RGB"))
        bgr = self._cv2.cvtColor(rgb, self._cv2.COLOR_RGB2BGR)
        with self._lock:
            self._detector.setInputSize((image.width, image.height))
            _, faces = self._detector.detect(bgr)
        if faces is None:
            return []

        regions: list[FaceRegion] = []
        for face in faces:
            left = max(0.0, float(face[0]))
            top = max(0.0, float(face[1]))
            right = min(float(image.width), float(face[0] + face[2]))
            bottom = min(float(image.height), float(face[1] + face[3]))
            if right <= left or bottom <= top:
                continue
            regions.append(
                FaceRegion(
                    box=Box(x=left, y=top, w=right - left, h=bottom - top),
                    confidence=max(0.0, min(1.0, float(face[14]))),
                )
            )
        return regions


def load_face_backend(model_dir: Path) -> FaceBackend | None:
    model_path = model_dir / YUNET_MODEL_FILENAME
    if not model_path.is_file():
        return None
    try:
        return YuNetFaceBackend(model_path)
    except ImportError:
        return None
