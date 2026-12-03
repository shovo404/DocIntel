from dataclasses import dataclass
from typing import Any

import numpy as np
import pytesseract
from PIL import Image, ImageOps

from workers.extractors.pdf_extractor import DocumentExtractionError
from workers.ocr.preprocessor import preprocess_image


@dataclass
class OCRPageResult:
    page_no: int
    text: str
    ocr_used: bool
    ocr_confidence: float


def _reconstruct_text_from_tesseract_data(data: dict[str, list[Any]]) -> tuple[str, float]:
    """Reconstruct line-ordered text and compute average word confidence from Tesseract data."""
    n = len(data.get("text", []))
    lines: dict[tuple[int, int, int], list[str]] = {}
    confidences: list[float] = []

    for idx in range(n):
        raw_word = (data["text"][idx] or "").strip()
        if not raw_word:
            continue

        raw_conf = data["conf"][idx]
        try:
            conf_val = float(raw_conf)
        except (TypeError, ValueError):
            conf_val = -1.0

        if conf_val >= 0.0:
            confidences.append(conf_val)

        key = (
            int(data["block_num"][idx]),
            int(data["par_num"][idx]),
            int(data["line_num"][idx]),
        )
        lines.setdefault(key, []).append(raw_word)

    ordered_lines = [" ".join(lines[key]) for key in sorted(lines.keys())]
    text = "\n".join(ordered_lines).strip()
    avg_conf = round(sum(confidences) / len(confidences), 2) if confidences else 0.0
    return text, avg_conf


class TesseractOCREngine:
    """Tesseract OCR wrapper paired with OpenCV image preprocessing."""

    def __init__(self, lang: str = "eng", tesseract_config: str = "--oem 3 --psm 6") -> None:
        self.lang = lang
        self.tesseract_config = tesseract_config

    def extract_numpy(self, image_array: np.ndarray, page_no: int = 1) -> OCRPageResult:
        processed = preprocess_image(image_array)
        try:
            data = pytesseract.image_to_data(
                processed,
                lang=self.lang,
                config=self.tesseract_config,
                output_type=pytesseract.Output.DICT,
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise DocumentExtractionError(
                code="OCR_ENGINE_UNAVAILABLE",
                message="Tesseract OCR binary is not installed or not on PATH",
            ) from exc
        except Exception as exc:
            raise DocumentExtractionError(
                code="OCR_FAILED",
                message=f"Tesseract OCR failed on page {page_no}: {exc}",
            ) from exc

        text, confidence = _reconstruct_text_from_tesseract_data(data)
        return OCRPageResult(
            page_no=page_no,
            text=text,
            ocr_used=True,
            ocr_confidence=confidence,
        )

    def extract_pil_image(self, image: Image.Image, page_no: int = 1) -> OCRPageResult:
        normalized = ImageOps.exif_transpose(image)
        if normalized.mode not in ("RGB", "L"):
            normalized = normalized.convert("RGB")
        np_img = np.array(normalized)
        # Pillow produces RGB; convert to BGR if 3-channel for OpenCV consistency
        if np_img.ndim == 3 and np_img.shape[2] == 3:
            np_img = np_img[:, :, ::-1].copy()
        return self.extract_numpy(np_img, page_no=page_no)
