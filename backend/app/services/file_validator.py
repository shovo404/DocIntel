import hashlib
import os
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from fastapi import UploadFile, status

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.security import sanitize_filename
from app.models.collections import FileType

EXTENSION_MAP: dict[str, FileType] = {
    ".pdf": FileType.PDF,
    ".jpg": FileType.JPG,
    ".jpeg": FileType.JPG,
    ".png": FileType.PNG,
    ".tif": FileType.TIFF,
    ".tiff": FileType.TIFF,
    ".xlsx": FileType.XLSX,
    ".xls": FileType.XLS,
    ".csv": FileType.CSV,
}

ALLOWED_MIME_BY_TYPE: dict[FileType, set[str]] = {
    FileType.PDF: {"application/pdf", "application/x-pdf", "application/octet-stream"},
    FileType.JPG: {"image/jpeg", "image/jpg", "application/octet-stream"},
    FileType.PNG: {"image/png", "application/octet-stream"},
    FileType.TIFF: {"image/tiff", "image/x-tiff", "application/octet-stream"},
    FileType.XLSX: {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/zip",
        "application/octet-stream",
    },
    FileType.XLS: {
        "application/vnd.ms-excel",
        "application/msexcel",
        "application/octet-stream",
    },
    FileType.CSV: {
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    },
}

_READ_CHUNK_SIZE = 1024 * 1024  # 1 MB


@dataclass
class ValidatedFile:
    original_filename: str
    sanitized_filename: str
    file_type: FileType
    content_type: str
    size_bytes: int
    sha256: str
    temp_path: Path


def validate_magic_bytes(file_type: FileType, header: bytes, file_path: Path, settings: Settings) -> None:
    """Verify file magic bytes and structural safety (including zip-bomb protection)."""
    if file_type == FileType.PDF:
        stripped = header.lstrip(b"\xef\xbb\xbf \t\r\n")
        if not stripped.startswith(b"%PDF-"):
            raise AppError(
                code="INVALID_MAGIC_BYTES",
                message="File content does not match PDF signature",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
    elif file_type == FileType.JPG:
        if not header.startswith(b"\xff\xd8\xff"):
            raise AppError(
                code="INVALID_MAGIC_BYTES",
                message="File content does not match JPEG signature",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
    elif file_type == FileType.PNG:
        if not header.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AppError(
                code="INVALID_MAGIC_BYTES",
                message="File content does not match PNG signature",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
    elif file_type == FileType.TIFF:
        if not (header.startswith(b"II*\x00") or header.startswith(b"MM\x00*")):
            raise AppError(
                code="INVALID_MAGIC_BYTES",
                message="File content does not match TIFF signature",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
    elif file_type == FileType.XLS:
        if not header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise AppError(
                code="INVALID_MAGIC_BYTES",
                message="File content does not match XLS (OLE2) signature",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
    elif file_type == FileType.XLSX:
        if not header.startswith(b"PK\x03\x04"):
            raise AppError(
                code="INVALID_MAGIC_BYTES",
                message="File content does not match XLSX (ZIP) signature",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        _validate_xlsx_zip_safety(file_path, settings)
    elif file_type == FileType.CSV:
        if b"\x00" in header:
            raise AppError(
                code="INVALID_MAGIC_BYTES",
                message="CSV file appears to contain binary data",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        try:
            header.decode("utf-8")
        except UnicodeDecodeError:
            # Allow common single-byte encodings like cp1252/latin-1 if printable
            try:
                header.decode("latin-1")
            except UnicodeDecodeError as exc:
                raise AppError(
                    code="INVALID_MAGIC_BYTES",
                    message="CSV file is not valid text",
                    status_code=status.HTTP_400_BAD_REQUEST,
                ) from exc


def _validate_xlsx_zip_safety(file_path: Path, settings: Settings) -> None:
    """Validate XLSX ZIP structure and guard against zip bombs."""
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            infos = zf.infolist()
            names = {info.filename for info in infos}
            if "[Content_Types].xml" not in names and not any(
                n.startswith("xl/") for n in names
            ):
                raise AppError(
                    code="INVALID_MAGIC_BYTES",
                    message="ZIP archive is not a valid XLSX spreadsheet",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            total_uncompressed = sum(info.file_size for info in infos)
            total_compressed = max(1, sum(info.compress_size for info in infos))
            if total_uncompressed > settings.MAX_ZIP_UNCOMPRESSED_BYTES:
                raise AppError(
                    code="ZIP_BOMB_DETECTED",
                    message="XLSX uncompressed size exceeds safety threshold",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            if (total_uncompressed / total_compressed) > settings.MAX_ZIP_UNCOMPRESSED_RATIO:
                raise AppError(
                    code="ZIP_BOMB_DETECTED",
                    message="XLSX compression ratio exceeds safety threshold",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
    except zipfile.BadZipFile as exc:
        raise AppError(
            code="CORRUPTED_FILE",
            message="Corrupted XLSX archive",
            status_code=status.HTTP_400_BAD_REQUEST,
        ) from exc


async def validate_upload_file(
    upload: UploadFile,
    settings: Settings | None = None,
) -> ValidatedFile:
    """Stream UploadFile to temp storage while enforcing extension, size, MIME, magic bytes, and SHA-256."""
    cfg = settings or get_settings()
    raw_name = upload.filename or ""
    clean_name = sanitize_filename(raw_name)
    ext = Path(clean_name).suffix.lower()

    if ext not in EXTENSION_MAP:
        raise AppError(
            code="UNSUPPORTED_FILE_TYPE",
            message=f"Unsupported file extension '{ext or 'none'}'",
            status_code=status.HTTP_400_BAD_REQUEST,
            details={"allowed_extensions": sorted(EXTENSION_MAP.keys())},
        )

    file_type = EXTENSION_MAP[ext]
    content_type = (upload.content_type or "application/octet-stream").split(";")[0].strip().lower()
    if content_type and content_type not in ALLOWED_MIME_BY_TYPE[file_type]:
        raise AppError(
            code="INVALID_MIME_TYPE",
            message=f"MIME type '{content_type}' is not valid for '{file_type.value}'",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    hasher = hashlib.sha256()
    size_bytes = 0
    header = bytearray()

    fd, tmp_name = tempfile.mkstemp(prefix="docintel_upload_", suffix=ext)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            while True:
                chunk = await upload.read(_READ_CHUNK_SIZE)
                if not chunk:
                    break
                size_bytes += len(chunk)
                if size_bytes > cfg.max_file_size_bytes:
                    raise AppError(
                        code="FILE_TOO_LARGE",
                        message=f"File exceeds maximum allowed size of {cfg.MAX_FILE_SIZE_MB} MB",
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        details={"max_size_mb": cfg.MAX_FILE_SIZE_MB},
                    )
                if len(header) < 4096:
                    needed = 4096 - len(header)
                    header.extend(chunk[:needed])
                hasher.update(chunk)
                tmp_file.write(chunk)

        if size_bytes == 0:
            raise AppError(
                code="EMPTY_FILE",
                message="Uploaded file is empty (0 bytes)",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        validate_magic_bytes(file_type, bytes(header), tmp_path, cfg)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return ValidatedFile(
        original_filename=raw_name,
        sanitized_filename=clean_name,
        file_type=file_type,
        content_type=content_type,
        size_bytes=size_bytes,
        sha256=hasher.hexdigest(),
        temp_path=tmp_path,
    )


def validate_bytes_stream(
    stream: BinaryIO,
    filename: str,
    content_type: str = "application/octet-stream",
    settings: Settings | None = None,
) -> tuple[FileType, int, str]:
    """Synchronous validator helper for local files/tests."""
    cfg = settings or get_settings()
    clean_name = sanitize_filename(filename)
    ext = Path(clean_name).suffix.lower()
    if ext not in EXTENSION_MAP:
        raise AppError(
            code="UNSUPPORTED_FILE_TYPE",
            message=f"Unsupported file extension '{ext or 'none'}'",
        )
    file_type = EXTENSION_MAP[ext]
    if content_type not in ALLOWED_MIME_BY_TYPE[file_type]:
        raise AppError(code="INVALID_MIME_TYPE", message=f"Invalid MIME type '{content_type}'")

    hasher = hashlib.sha256()
    size_bytes = 0
    header = bytearray()
    fd, tmp_name = tempfile.mkstemp(prefix="docintel_sync_", suffix=ext)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            while True:
                chunk = stream.read(_READ_CHUNK_SIZE)
                if not chunk:
                    break
                size_bytes += len(chunk)
                if size_bytes > cfg.max_file_size_bytes:
                    raise AppError(code="FILE_TOO_LARGE", message="File exceeds size limit", status_code=413)
                if len(header) < 4096:
                    header.extend(chunk[: 4096 - len(header)])
                hasher.update(chunk)
                tmp_file.write(chunk)
        if size_bytes == 0:
            raise AppError(code="EMPTY_FILE", message="Uploaded file is empty")
        validate_magic_bytes(file_type, bytes(header), tmp_path, cfg)
    finally:
        tmp_path.unlink(missing_ok=True)
    return file_type, size_bytes, hasher.hexdigest()
