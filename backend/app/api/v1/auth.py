from fastapi import APIRouter, Depends, status

from app.core.config import Settings, get_settings
from app.core.database import get_async_db
from app.core.errors import AppError
from app.core.security import create_access_token, get_current_user, verify_password
from app.models.collections import CollectionName
from app.schemas.auth import AdminPasswordLoginRequest, LoginRequest, TokenResponse, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, settings: Settings = Depends(get_settings)) -> TokenResponse:
    db = get_async_db(settings)
    user = await db[CollectionName.USERS].find_one({"email": payload.email.strip().lower()})
    if user is None or not verify_password(payload.password, user["password_hash"]):
        raise AppError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    token = create_access_token(
        subject=user["email"],
        role=user.get("role", "reviewer"),
        settings=settings,
    )
    return TokenResponse(
        access_token=token,
        role=user.get("role", "reviewer"),
        email=user["email"],
    )


@router.post("/admin-login", response_model=TokenResponse)
async def admin_password_login(
    payload: AdminPasswordLoginRequest,
    settings: Settings = Depends(get_settings),
) -> TokenResponse:
    db = get_async_db(settings)
    admin_email = settings.SEED_ADMIN_EMAIL.strip().lower()
    user = await db[CollectionName.USERS].find_one({"email": admin_email})
    if (
        user is None
        or user.get("role") != "admin"
        or not verify_password(payload.password, user["password_hash"])
    ):
        raise AppError(
            code="INVALID_ADMIN_CREDENTIALS",
            message="Invalid administrator password",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    token = create_access_token(subject=user["email"], role="admin", settings=settings)
    return TokenResponse(access_token=token, role="admin", email=user["email"])


@router.get("/me", response_model=UserOut)
async def me(current_user: dict = Depends(get_current_user)) -> UserOut:
    return UserOut(email=current_user["email"], role=current_user["role"])
