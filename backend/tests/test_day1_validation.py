import io
import zipfile
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import sanitize_filename, sanitize_mongo_value, sanitize_spreadsheet_cell
from app.models.collections import FileType
from app.services.file_validator import validate_bytes_stream, validate_magic_bytes


def test_sanitize_filename_prevents_path_traversal() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\secret\\invoice 1.pdf") == "invoice_1.pdf"
    assert sanitize_filename("") == "document"


def test_sanitize_mongo_value_blocks_dollar_operators() -> None:
    assert sanitize_mongo_value("Acme Corp") == "Acme Corp"
    with pytest.raises(AppError) as exc:
        sanitize_mongo_value("$ne")
    assert exc.value.code == "INVALID_QUERY_INPUT"


def test_sanitize_spreadsheet_cell_prevents_formula_injection() -> None:
    assert sanitize_spreadsheet_cell("=CMD|'/C calc'!A0") == "'=CMD|'/C calc'!A0"
    assert sanitize_spreadsheet_cell("+SUM(A1:A2)") == "'+SUM(A1:A2)"
    assert sanitize_spreadsheet_cell("Normal Vendor") == "Normal Vendor"


def test_validate_bytes_stream_accepts_pdf_and_images_and_csv() -> None:
    settings = Settings(MAX_FILE_SIZE_MB=5)

    ftype, size, sha = validate_bytes_stream(
        io.BytesIO(b"%PDF-1.4\n%test\n"),
        "invoice.pdf",
        "application/pdf",
        settings,
    )
    assert ftype == FileType.PDF
    assert size > 0
    assert len(sha) == 64

    ftype, _, _ = validate_bytes_stream(io.BytesIO(b"\xff\xd8\xff\xe0test"), "scan.jpg", "image/jpeg", settings)
    assert ftype == FileType.JPG

    ftype, _, _ = validate_bytes_stream(io.BytesIO(b"\x89PNG\r\n\x1a\nrest"), "scan.png", "image/png", settings)
    assert ftype == FileType.PNG

    ftype, _, _ = validate_bytes_stream(io.BytesIO(b"II*\x00rest"), "scan.tiff", "image/tiff", settings)
    assert ftype == FileType.TIFF

    ftype, _, _ = validate_bytes_stream(io.BytesIO(b"col1,col2\n1,2\n"), "sheet.csv", "text/csv", settings)
    assert ftype == FileType.CSV


def test_validate_bytes_stream_rejects_mismatched_magic_bytes() -> None:
    settings = Settings(MAX_FILE_SIZE_MB=5)
    with pytest.raises(AppError) as exc:
        validate_bytes_stream(io.BytesIO(b"NOT A PDF"), "fake.pdf", "application/pdf", settings)
    assert exc.value.code == "INVALID_MAGIC_BYTES"


def test_validate_bytes_stream_rejects_empty_and_oversized() -> None:
    settings = Settings(MAX_FILE_SIZE_MB=1)
    with pytest.raises(AppError) as empty_exc:
        validate_bytes_stream(io.BytesIO(b""), "empty.pdf", "application/pdf", settings)
    assert empty_exc.value.code == "EMPTY_FILE"

    oversized = b"%PDF-1.4\n" + (b"A" * (1024 * 1024 + 10))
    with pytest.raises(AppError) as size_exc:
        validate_bytes_stream(io.BytesIO(oversized), "big.pdf", "application/pdf", settings)
    assert size_exc.value.code == "FILE_TOO_LARGE"


def test_xlsx_zip_bomb_protection(tmp_path: Path) -> None:
    settings = Settings(MAX_ZIP_UNCOMPRESSED_RATIO=5)
    bomb_path = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(bomb_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("xl/sheet1.xml", "A" * 100000)

    with open(bomb_path, "rb") as fh:
        header = fh.read(64)
    with pytest.raises(AppError) as exc:
        validate_magic_bytes(FileType.XLSX, header, bomb_path, settings)
    assert exc.value.code == "ZIP_BOMB_DETECTED"
