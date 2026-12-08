from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

from privvision.engine.ocr import OCRService, OCRWord, RapidOCRBackend


def fixture_image():
    image = Image.new("RGB", (1100, 170), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=26)
    draw.text((16, 16), "Contact: jane.private@example.test", font=font, fill="black")
    draw.text((16, 82), "Enrollment: July 2024", font=font, fill="black")
    return image


def test_rapidocr_recognizes_sensitive_and_ordinary_fixture_text():
    recognized = RapidOCRBackend().recognize(fixture_image())
    text = " ".join(word.text for word in recognized).casefold()

    assert "jane.private@example.test" in text
    assert "enrollment" in text
    assert all(word.width > 0 and word.height > 0 for word in recognized)
    assert all(0 <= word.confidence <= 1 for word in recognized)


def test_ocr_service_falls_back_and_reports_active_backend():
    class FailedRapid:
        name = "rapidocr"

        def recognize(self, image):
            raise RuntimeError("model inference failure")

    class TesseractStub:
        name = "tesseract"

        def recognize(self, image):
            return [OCRWord("fallback", 1, 2, 30, 10, 0.9)]

    fallback = TesseractStub()
    service = OCRService(FailedRapid(), fallback)

    result = service.recognize(fixture_image())

    assert [word.text for word in result] == ["fallback"]
    assert service.active_backend is fallback
