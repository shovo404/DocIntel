from typing import Optional

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import MongoClient
from pymongo.database import Database

from app.core.config import Settings, get_settings

_motor_client: Optional[AsyncIOMotorClient] = None
_sync_client: Optional[MongoClient] = None


def get_motor_client(settings: Settings | None = None) -> AsyncIOMotorClient:
    global _motor_client
    if _motor_client is None:
        cfg = settings or get_settings()
        _motor_client = AsyncIOMotorClient(cfg.MONGODB_URI)
    return _motor_client


def get_async_db(settings: Settings | None = None) -> AsyncIOMotorDatabase:
    cfg = settings or get_settings()
    return get_motor_client(cfg)[cfg.MONGODB_DB]


async def close_motor_client() -> None:
    global _motor_client
    if _motor_client is not None:
        _motor_client.close()
        _motor_client = None


def get_sync_client(settings: Settings | None = None) -> MongoClient:
    global _sync_client
    if _sync_client is None:
        cfg = settings or get_settings()
        _sync_client = MongoClient(cfg.MONGODB_URI)
    return _sync_client


def get_sync_db(settings: Settings | None = None) -> Database:
    cfg = settings or get_settings()
    return get_sync_client(cfg)[cfg.MONGODB_DB]
