from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.security import hash_password
from app.models.collections import CollectionName, utc_now

logger = get_logger(__name__)


async def seed_default_users(db, settings: Settings | None = None) -> None:
    """Create default admin and reviewer accounts if they do not exist."""
    cfg = settings or get_settings()
    defaults = [
        {
            "email": cfg.SEED_ADMIN_EMAIL,
            "password": cfg.SEED_ADMIN_PASSWORD,
            "role": "admin",
        },
        {
            "email": cfg.SEED_REVIEWER_EMAIL,
            "password": cfg.SEED_REVIEWER_PASSWORD,
            "role": "reviewer",
        },
    ]

    for user in defaults:
        existing = await db[CollectionName.USERS].find_one({"email": user["email"]})
        if existing is None:
            await db[CollectionName.USERS].insert_one(
                {
                    "email": user["email"],
                    "password_hash": hash_password(user["password"]),
                    "role": user["role"],
                    "created_at": utc_now(),
                }
            )
            logger.info(
                "Seeded default user",
                extra={"extra_data": {"email": user["email"], "role": user["role"]}},
            )
