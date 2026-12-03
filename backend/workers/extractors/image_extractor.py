import gc
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageSequence, UnidentifiedImageError

from workers.extractors.pdf_extractor import BatchCallback, DocumentExtractionError, ExtractedPage
from workers.ocr.ocr_engine import TesseractOCREngine


class ImageAndTiffExtractor:
    """
    Extractor for JPG, PNG, and multi-frame TIFF images.
    Processes all TIFF frames in batches and tracks per-page OCR confidence.
    """

    def __init__(
        self,
        ocr_engine: Optional[TesseractOCREngine] = None,
        batch_size: int = 10,
    ) -> None:
        self.ocr_engine = ocr_engine or TesseractOCREngine()
        self.batch_size = max(1, batch_size)

    def extract(
        self,
        file_path: Path,
        on_batch: Optional[BatchCallback] = None,
    ) -> dict[str, Any]:
        if not file_path.exists():
            raise DocumentExtractionError(
                code="FILE_NOT_FOUND",
                message="Image file does not exist on disk",
            )

        if file_path.stat().st_size == 0:
            raise DocumentExtractionError(
                code="EMPTY_FILE",
                message="Image file is empty (0 bytes)",
            )

        try:
            img = Image.open(file_path)
            img.load()
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
            raise DocumentExtractionError(
                code="CORRUPTED_FILE",
                message=f"Unable to decode image file: {exc}",
            ) from exc

        try:
            total_frames = max(1, int(getattr(img, "n_frames", 1)))
            failed_pages: list[dict[str, Any]] = []
            confidences: list[float] = []
            batch: list[ExtractedPage] = []

            for idx, frame in enumerate(ImageSequence.Iterator(img), start=1):
                try:
                    frame_copy = frame.copy()
                    ocr_res = self.ocr_engine.extract_pil_image(frame_copy, page_no=idx)
                    confidences.append(ocr_res.ocr_confidence)
                    batch.append(
                        ExtractedPage(
                            page_no=idx,
                            text=ocr_res.text,
                            ocr_used=True,
                            ocr_confidence=ocr_res.ocr_confidence,
                            needs_ocr=False,
                        )
                    )
                except DocumentExtractionError as exc:
                    if exc.code == "OCR_ENGINE_UNAVAILABLE":
                        raise
                    failed_pages.append({"page_no": idx, "error": exc.message})
                    batch.append(
                        ExtractedPage(
                            page_no=idx,
                            text="",
                            ocr_used=True,
                            ocr_confidence=0.0,
                            needs_ocr=True,
                        )
                    )
                except Exception as exc:
                    failed_pages.append({"page_no": idx, "error": str(exc)})
                    batch.append(
                        ExtractedPage(
                            page_no=idx,
                            text="",
                            ocr_used=True,
                            ocr_confidence=0.0,
                            needs_ocr=True,
                        )
                    )

                if len(batch) >= self.batch_size or idx == total_frames:
                    if on_batch is not None:
                        on_batch(batch, idx, total_frames)
                    batch.clear()
                    gc.collect()

            if len(failed_pages) == total_frames:
                raise DocumentExtractionError(
                    code="CORRUPTED_FILE",
                    message="All image frames failed OCR decoding",
                    details={"failed_pages": failed_pages},
                )

            avg_conf = round(sum(confidences) / len(confidences), 2) if confidences else 0.0
            return {
                "total_pages": total_frames,
                "avg_ocr_confidence": avg_conf,
                "failed_pages": failed_pages,
            }
        finally:
            img.close()
