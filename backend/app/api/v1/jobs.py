from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.core.database import get_async_db
from app.core.security import get_current_user
from app.models.collections import CollectionName, DocumentStatus
from app.schemas.document import JobStatsResponse

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/stats", response_model=JobStatsResponse)
async def get_job_stats(
    _: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> JobStatsResponse:
    db = get_async_db(settings)
    pipeline = [{"$group": {"_id": "$status", "count": {"$sum": 1}}}]
    counts: dict[str, int] = {}
    async for row in db[CollectionName.DOCUMENTS].aggregate(pipeline):
        counts[row["_id"]] = row["count"]

    processing_states = (
        DocumentStatus.UPLOADED.value,
        DocumentStatus.EXTRACTING_TEXT.value,
        DocumentStatus.AI_EXTRACTING.value,
        DocumentStatus.VALIDATING.value,
    )
    processing = sum(counts.get(st, 0) for st in processing_states)
    queued = counts.get(DocumentStatus.QUEUED.value, 0)
    completed = counts.get(DocumentStatus.COMPLETED.value, 0)
    needs_review = counts.get(DocumentStatus.NEEDS_REVIEW.value, 0)
    failed = counts.get(DocumentStatus.FAILED.value, 0)
    total = sum(counts.values())

    return JobStatsResponse(
        total=total,
        queued=queued,
        processing=processing,
        completed=completed,
        needs_review=needs_review,
        failed=failed,
    )
