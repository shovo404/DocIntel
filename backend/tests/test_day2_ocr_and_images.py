from pathlib import Path
from unittest.mock import patch

import cv2
import fitz
import numpy as np
import pytesseract
from PIL import Image
import pytest

from workers.extractors.image_extractor import ImageAndTiffExtractor
from workers.extractors.pdf_extractor import DigitalPDFExtractor, DocumentExtractionError
from workers.ocr.ocr_engine import OCRPageResult, TesseractOCREngine
from workers.ocr.preprocessor import preprocess_image


def test_preprocess_image_grayscale_upscale_deskew_and_threshold() -> None:
    # Low-res color image with dark angled rectangle representing text block
    img = np.full((150, 250, 3), 255, dtype=np.uint8)
    cv2.putText(img, "INV 100", (30, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
    rot_mat = cv2.getRotationMatrix2D((125, 75), 5.0, 1.0)
    tilted = cv2.warpAffine(img, rot_mat, (250, 150), borderValue=(255, 255, 255))

    processed = preprocess_image(tilted, min_long_side=1200)
    assert processed.ndim == 2
    assert max(processed.shape[:2]) >= 1200
    unique_vals = set(np.unique(processed).tolist())
    assert unique_vals.issubset({0, 255})


def test_tesseract_engine_reconstructs_lines_and_confidence() -> None:
    sample_data = {
        "text": ["", "Invoice", "#101", "Total", "500.00"],
        "conf": ["-1", "92", "88", "95", "85"],
        "block_num": [0, 1, 1, 1, 1],
        "par_num": [0, 1, 1, 1, 1],
        "line_num": [0, 1, 1, 2, 2],
    }
    engine = TesseractOCREngine()
    img = np.full((100, 300, 3), 255, dtype=np.uint8)

    with patch("workers.ocr.ocr_engine.pytesseract.image_to_data", return_value=sample_data):
        result = engine.extract_numpy(img, page_no=1)

    assert result.text == "Invoice #101\nTotal 500.00"
    assert result.ocr_used is True
    assert result.ocr_confidence == 90.0


def test_tesseract_missing_binary_raises_structured_error() -> None:
    engine = TesseractOCREngine()
    img = np.full((100, 100, 3), 255, dtype=np.uint8)
    with patch(
        "workers.ocr.ocr_engine.pytesseract.image_to_data",
        side_effect=pytesseract.TesseractNotFoundError(),
    ):
        with pytest.raises(DocumentExtractionError) as exc:
            engine.extract_numpy(img, page_no=1)
    assert exc.value.code == "OCR_ENGINE_UNAVAILABLE"


def test_multiframe_tiff_extractor_processes_all_frames(tmp_path: Path) -> None:
    tiff_path = tmp_path / "multipage.tiff"
    frames = [Image.new("RGB", (200, 100), color=(255, 255, 255)) for _ in range(3)]
    frames[0].save(tiff_path, save_all=True, append_images=frames[1:])

    class _FakeOCR:
        def extract_pil_image(self, image: Image.Image, page_no: int = 1) -> OCRPageResult:
            return OCRPageResult(
                page_no=page_no,
                text=f"OCR text frame {page_no}",
                ocr_used=True,
                ocr_confidence=85.0 + page_no,
            )

    batches = []
    extractor = ImageAndTiffExtractor(ocr_engine=_FakeOCR(), batch_size=2)  # type: ignore[arg-type]
    summary = extractor.extract(
        tiff_path,
        on_batch=lambda batch, done, total: batches.append((list(batch), done, total)),
    )

    assert summary["total_pages"] == 3
    assert summary["failed_pages"] == []
    assert summary["avg_ocr_confidence"] == 87.0
    assert len(batches) == 2
    assert batches[0][0][0].text == "OCR text frame 1"
    assert batches[1][0][0].page_no == 3


def test_corrupted_image_raises_corrupted_file(tmp_path: Path) -> None:
    bad_png = tmp_path / "broken.png"
    bad_png.write_bytes(b"\x89PNG\r\n\x1a\nbad-image-data")

    extractor = ImageAndTiffExtractor()
    with pytest.raises(DocumentExtractionError) as exc:
        extractor.extract(bad_png)
    assert exc.value.code == "CORRUPTED_FILE"


def test_hybrid_pdf_runs_ocr_only_on_low_text_pages(tmp_path: Path) -> None:
    pdf_path = tmp_path / "hybrid.pdf"
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Digital Invoice #INV-2026 Total 1200.00 USD")
    doc.new_page()  # blank / scanned-like page with < 20 chars
    doc.save(str(pdf_path))
    doc.close()

    class _FakeOCR:
        def extract_pil_image(self, image: Image.Image, page_no: int = 1) -> OCRPageResult:
            return OCRPageResult(
                page_no=page_no,
                text="Scanned Page 2 Total 300.00",
                ocr_used=True,
                ocr_confidence=82.5,
            )

    pages_out = []
    extractor = DigitalPDFExtractor(
        text_threshold=20,
        batch_size=10,
        ocr_engine=_FakeOCR(),
    )
    summary = extractor.extract(
        pdf_path,
        on_batch=lambda batch, done, total: pages_out.extend(batch),
    )

    assert summary["total_pages"] == 2
    assert summary["ocr_needed_pages"] == [2]
    assert summary["ocr_processed_pages"] == [2]
    assert pages_out[0].ocr_used is False
    assert pages_out[1].ocr_used is True
    assert pages_out[1].ocr_confidence == 82.5
    assert "Scanned Page 2" in pages_out[1].text
