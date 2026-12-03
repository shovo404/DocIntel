import gc
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import fitz  # PyMuPDF
from PIL import Image


class DocumentExtractionError(Exception):
    """Graceful structured failure during PDF/document extraction."""

    def __init__(self, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass
class ExtractedPage:
    page_no: int
    text: str
    ocr_used: bool
    ocr_confidence: Optional[float]
    needs_ocr: bool


BatchCallback = Callable[[list[ExtractedPage], int, int], None]


class DigitalPDFExtractor:
    """Memory-safe, page-batched hybrid PDF text + OCR extractor using PyMuPDF."""

    def __init__(
        self,
        text_threshold: int = 20,
        batch_size: int = 25,
        ocr_engine: Any = None,
        ocr_dpi: int = 200,
    ) -> None:
        self.text_threshold = text_threshold
        self.batch_size = max(1, batch_size)
        self.ocr_engine = ocr_engine
        self.ocr_dpi = ocr_dpi

    def extract(
        self,
        file_path: Path,
        on_batch: Optional[BatchCallback] = None,
    ) -> dict:
        """
        Extract text page-by-page in batches so ~1000-page PDFs stay memory-bounded.
        Returns summary metadata: total_pages, ocr_needed_pages, failed_pages.
        """
        if not file_path.exists():
            raise DocumentExtractionError(
                code="FILE_NOT_FOUND",
                message="PDF file does not exist on disk",
            )
        if file_path.stat().st_size == 0:
            raise DocumentExtractionError(
                code="EMPTY_FILE",
                message="PDF file is empty (0 bytes)",
            )

        try:
            doc = fitz.open(str(file_path))
        except Exception as exc:
            raise DocumentExtractionError(
                code="CORRUPTED_FILE",
                message=f"Unable to open PDF file: {exc}",
            ) from exc

        try:
            if doc.needs_pass:
                raise DocumentExtractionError(
                    code="PASSWORD_PROTECTED",
                    message="PDF is password-protected and cannot be processed",
                )

            total_pages = len(doc)
            if total_pages == 0:
                raise DocumentExtractionError(
                    code="EMPTY_FILE",
                    message="PDF contains zero pages",
                )

            ocr_needed_pages: list[int] = []
            ocr_processed_pages: list[int] = []
            failed_pages: list[dict] = []

            for start_idx in range(0, total_pages, self.batch_size):
                end_idx = min(start_idx + self.batch_size, total_pages)
                batch: list[ExtractedPage] = []

                for page_idx in range(start_idx, end_idx):
                    page_no = page_idx + 1
                    try:
                        page = doc.load_page(page_idx)
                        text = page.get_text("text") or ""
                        needs_ocr = len(text.strip()) < self.text_threshold
                        ocr_used = False
                        ocr_confidence: Optional[float] = None

                        if needs_ocr:
                            ocr_needed_pages.append(page_no)
                            if self.ocr_engine is not None:
                                pix = page.get_pixmap(dpi=self.ocr_dpi, alpha=False)
                                try:
                                    pil_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                                    ocr_result = self.ocr_engine.extract_pil_image(pil_img, page_no=page_no)
                                    if ocr_result.text:
                                        text = ocr_result.text
                                    ocr_used = True
                                    ocr_confidence = ocr_result.ocr_confidence
                                    needs_ocr = False
                                    ocr_processed_pages.append(page_no)
                                finally:
                                    del pix

                        batch.append(
                            ExtractedPage(
                                page_no=page_no,
                                text=text,
                                ocr_used=ocr_used,
                                ocr_confidence=ocr_confidence,
                                needs_ocr=needs_ocr,
                            )
                        )
                    except Exception as page_exc:
                        # Partial failure tolerance: keep processing remaining pages
                        failed_pages.append({"page_no": page_no, "error": str(page_exc)})
                        batch.append(
                            ExtractedPage(
                                page_no=page_no,
                                text="",
                                ocr_used=False,
                                ocr_confidence=None,
                                needs_ocr=True,
                            )
                        )

                if on_batch is not None:
                    on_batch(batch, end_idx, total_pages)

                # Release PyMuPDF page caches between batches for 1000-page stability
                batch.clear()
                gc.collect()

            if len(failed_pages) == total_pages:
                raise DocumentExtractionError(
                    code="CORRUPTED_FILE",
                    message="All PDF pages failed during extraction",
                    details={"failed_pages": failed_pages[:10]},
                )

            return {
                "total_pages": total_pages,
                "ocr_needed_pages": ocr_needed_pages,
                "ocr_processed_pages": ocr_processed_pages,
                "failed_pages": failed_pages,
            }
        finally:
            doc.close()
