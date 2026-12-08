from __future__ import annotations

import json
import math
import statistics
import time

from PIL import Image, ImageDraw, ImageFont

from privvision.engine.ocr import (
    RapidOCRBackend,
    TesseractOCRBackend,
)

EXPECTED = {
    "email": "jane.private@example.test",
    "phone": "+91 98765 43210",
    "id": "AB12345678",
}


def build_fixture() -> Image.Image:
    image = Image.new("RGB", (1200, 240), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=28)
    draw.text((20, 16), EXPECTED["email"], font=font, fill="black")
    draw.text((20, 82), EXPECTED["phone"], font=font, fill="black")
    draw.text((20, 148), EXPECTED["id"], font=font, fill="black")
    draw.text((520, 16), "Enrollment: July 2024", font=font, fill="black")
    return image


def percentile(values: list[float], percentile_value: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percentile_value * len(ordered)) - 1)]


def benchmark(backend, image: Image.Image, samples: int = 12) -> dict:
    backend.recognize(image)
    durations = []
    recognized_text = ""
    for _ in range(samples):
        started = time.perf_counter()
        words = backend.recognize(image)
        durations.append((time.perf_counter() - started) * 1000)
        recognized_text = " ".join(word.text for word in words).casefold()
    hits = {
        entity: value.casefold() in recognized_text
        for entity, value in EXPECTED.items()
    }
    return {
        "backend": backend.name,
        "samples": samples,
        "entity_hits": sum(hits.values()),
        "entity_total": len(EXPECTED),
        "entity_recall": round(sum(hits.values()) / len(EXPECTED), 3),
        "latency_ms": {
            "p50": round(statistics.median(durations), 3),
            "p95": round(percentile(durations, 0.95), 3),
        },
    }


def main() -> None:
    image = build_fixture()
    results = [benchmark(RapidOCRBackend(), image)]
    try:
        results.append(benchmark(TesseractOCRBackend(), image))
    except RuntimeError as error:
        results.append({"backend": "tesseract", "unavailable": str(error)})
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
