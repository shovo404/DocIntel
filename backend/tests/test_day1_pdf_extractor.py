from pathlib import Path

import fitz
import pytest

from workers.extractors.pdf_extractor import DigitalPDFExtractor, DocumentExtractionError, ExtractedPage


def _create_sample_pdf(path: Path, pages_text: list[str]) -> None:
    doc = fitz.open()
    for content in pages_text:
        page = doc.new_page()
        if content:
            page.insert_text((72, 72), content)
    doc.save(str(path))
    doc.close()


def test_digital_pdf_batch_extraction_and_hybrid_flag(tmp_path: Path) -> None:
    pdf_path = tmp_path / "multi.pdf"
    pages = [
        "Invoice #INV-1001\nSupplier: Acme Supplies\nTotal: 250.00",
        "Hi",  # below 20 chars threshold -> needs_ocr=True
        "Line item 1: Consulting Services Amount 250.00 USD",
    ]
    _create_sample_pdf(pdf_path, pages)

    captured_batches: list[tuple[list[ExtractedPage], int, int]] = []
    extractor = DigitalPDFExtractor(text_threshold=20, batch_size=2)
    summary = extractor.extract(
        pdf_path,
        on_batch=lambda batch, done, total: captured_batches.append((list(batch), done, total)),
    )

    assert summary["total_pages"] == 3
    assert summary["ocr_needed_pages"] == [2]
    assert summary["failed_pages"] == []
    assert len(captured_batches) == 2
    assert captured_batches[0][1] == 2
    assert captured_batches[1][1] == 3
    assert "INV-1001" in captured_batches[0][0][0].text
    assert captured_batches[0][0][1].needs_ocr is True


def test_corrupted_pdf_raises_structured_error(tmp_path: Path) -> None:
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4\nthis is corrupted garbage bytes")

    extractor = DigitalPDFExtractor()
    with pytest.raises(DocumentExtractionError) as exc:
        extractor.extract(bad_pdf)
    assert exc.value.code == "CORRUPTED_FILE"
