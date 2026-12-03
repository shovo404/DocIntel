import shutil
from abc import ABC, abstractmethod
from pathlib import Path

from fastapi import status

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.security import ensure_within_base_dir, sanitize_filename


class StorageBackend(ABC):
    """Abstract file storage interface (Local volume in dev, S3-compatible in prod)."""

    @abstractmethod
    def save_from_path(self, source_path: Path, document_id: str, filename: str) -> str:
        """Persist validated temp file and return storage_path identifier."""

    @abstractmethod
    def resolve_path(self, storage_path: str) -> Path:
        """Return a readable local Path for processing or download."""

    @abstractmethod
    def delete(self, storage_path: str) -> None:
        """Remove a stored file if present."""


class LocalStorageBackend(StorageBackend):
    """Stores original documents safely inside LOCAL_STORAGE_PATH."""

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def save_from_path(self, source_path: Path, document_id: str, filename: str) -> str:
        safe_doc_id = sanitize_filename(document_id)
        safe_name = sanitize_filename(filename)
        target_dir = ensure_within_base_dir(self.base_dir, self.base_dir / safe_doc_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = ensure_within_base_dir(self.base_dir, target_dir / safe_name)
        shutil.move(str(source_path), str(target_path))
        return str(target_path.relative_to(self.base_dir)).replace("\\", "/")

    def resolve_path(self, storage_path: str) -> Path:
        candidate = ensure_within_base_dir(self.base_dir, self.base_dir / storage_path)
        if not candidate.exists() or not candidate.is_file():
            raise AppError(
                code="FILE_NOT_FOUND",
                message="Stored document file could not be located",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return candidate

    def delete(self, storage_path: str) -> None:
        candidate = ensure_within_base_dir(self.base_dir, self.base_dir / storage_path)
        if candidate.exists():
            candidate.unlink()


def get_storage_backend(settings: Settings | None = None) -> StorageBackend:
    cfg = settings or get_settings()
    if cfg.STORAGE_BACKEND == "local":
        return LocalStorageBackend(cfg.LOCAL_STORAGE_PATH)
    raise AppError(
        code="UNSUPPORTED_STORAGE_BACKEND",
        message=f"Storage backend '{cfg.STORAGE_BACKEND}' is not configured yet",
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
