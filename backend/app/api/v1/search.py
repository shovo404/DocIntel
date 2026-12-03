from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query

from app.core.config import Settings, get_settings
from app.core.database import get_async_db
from app.core.security import get_current_user
from app.schemas.document import SearchResponse
from app.services.search_service import execute_search

router = APIRouter(tags=["search"])


@router.get("/search", response_model=SearchResponse)
async def search_documents(
    q: str = Query(..., min_length=1, max_length=500),
    mode: Literal["keyword", "semantic", "hybrid"] = Query(default="hybrid"),
    supplier: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    amount_min: Optional[float] = Query(default=None),
    amount_max: Optional[float] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    currency: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> SearchResponse:
    db = get_async_db(settings)
    result = await execute_search(
        db=db,
        query=q,
        mode=mode,
        supplier=supplier,
        date_from=date_from,
        date_to=date_to,
        amount_min=amount_min,
        amount_max=amount_max,
        status=status_filter,
        currency=currency,
        page=page,
        page_size=page_size,
        settings=settings,
    )
    return SearchResponse(**result)
