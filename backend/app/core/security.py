import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import Settings, get_settings
from app.core.errors import AppError

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer_scheme = HTTPBearer(auto_error=False)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    return pwd_context.verify(plain_password, password_hash)


def create_access_token(
    subject: str,
    role: str,
    settings: Settings | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    cfg = settings or get_settings()
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=cfg.JWT_EXPIRE_MINUTES)
    )
    payload = {
        "sub": subject,
        "role": role,
        "exp": expire,
    }
    return jwt.encode(payload, cfg.JWT_SECRET_KEY, algorithm=cfg.JWT_ALGORITHM)


def decode_access_token(token: str, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    try:
        return jwt.decode(token, cfg.JWT_SECRET_KEY, algorithms=[cfg.JWT_ALGORITHM])
    except JWTError as exc:
        raise AppError(
            code="INVALID_TOKEN",
            message="Invalid or expired authentication token",
            status_code=status.HTTP_401_UNAUTHORIZED,
        ) from exc


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Resolve authenticated user from Bearer JWT (or explicit dev bypass)."""
    if settings.AUTH_DISABLED:
        return {"email": "dev@docintel.local", "role": "admin"}

    if credentials is None or not credentials.credentials:
        raise AppError(
            code="UNAUTHORIZED",
            message="Authentication credentials were not provided",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    payload = decode_access_token(credentials.credentials, settings)
    email = payload.get("sub")
    role = payload.get("role", "reviewer")
    if not email:
        raise AppError(
            code="INVALID_TOKEN",
            message="Token payload missing subject",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    return {"email": email, "role": role}


def require_roles(*allowed_roles: str) -> Callable[..., Any]:
    """Dependency enforcing that the authenticated user holds an allowed role."""

    async def role_checker(
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        if current_user.get("role") not in allowed_roles:
            raise AppError(
                code="FORBIDDEN",
                message="Insufficient permissions for this operation",
                status_code=status.HTTP_403_FORBIDDEN,
                details={"required_roles": list(allowed_roles)},
            )
        return current_user

    return role_checker


def sanitize_filename(filename: str | None) -> str:
    """Strip path components and unsafe characters to prevent path traversal."""
    if not filename:
        return "document"
    basename = os.path.basename(filename.replace("\\", "/"))
    cleaned = _SAFE_FILENAME_RE.sub("_", basename).strip("._")
    if not cleaned:
        return "document"
    return cleaned[:200]


def ensure_within_base_dir(base_dir: Path, target_path: Path) -> Path:
    """Verify target_path stays strictly inside base_dir (prevents path traversal)."""
    resolved_base = base_dir.resolve()
    resolved_target = target_path.resolve()
    try:
        resolved_target.relative_to(resolved_base)
    except ValueError as exc:
        raise AppError(
            code="INVALID_PATH",
            message="Resolved path escapes allowed storage directory",
            status_code=status.HTTP_400_BAD_REQUEST,
        ) from exc
    return resolved_target


def sanitize_mongo_value(value: Any) -> str:
    """Sanitize user-supplied scalar filter strings to prevent NoSQL operator injection."""
    if not isinstance(value, str):
        value = str(value)
    stripped = value.strip()
    if stripped.startswith("$"):
        raise AppError(
            code="INVALID_QUERY_INPUT",
            message="Query parameters cannot start with '$'",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return stripped


def sanitize_spreadsheet_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula injection (=, +, -, @) when exporting/storing strings."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return f"'{value}"
    return value
