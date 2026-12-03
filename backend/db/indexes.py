from pymongo import ASCENDING, DESCENDING, TEXT
from pymongo.errors import OperationFailure
from pymongo.operations import SearchIndexModel

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.collections import CollectionName

logger = get_logger(__name__)


async def ensure_indexes(db, settings: Settings | None = None) -> None:
    """Create all MongoDB standard indexes and attempt Atlas Search / Vector Search indexes."""
    cfg = settings or get_settings()

    # documents
    await db[CollectionName.DOCUMENTS].create_index([("sha256", ASCENDING)], unique=True)
    await db[CollectionName.DOCUMENTS].create_index([("status", ASCENDING)])
    await db[CollectionName.DOCUMENTS].create_index([("created_at", DESCENDING)])

    # document_pages (page-wise text to avoid 16MB document limit)
    await db[CollectionName.DOCUMENT_PAGES].create_index(
        [("document_id", ASCENDING), ("page_no", ASCENDING)],
        unique=True,
    )
    await db[CollectionName.DOCUMENT_PAGES].create_index([("text", TEXT)])

    # extractions (versioned extractions + duplicate detection compound index)
    await db[CollectionName.EXTRACTIONS].create_index([("document_id", ASCENDING)])
    await db[CollectionName.EXTRACTIONS].create_index(
        [("supplier_name", ASCENDING), ("invoice_number", ASCENDING)],
        name="idx_supplier_invoice",
    )
    await db[CollectionName.EXTRACTIONS].create_index(
        [("document_id", ASCENDING), ("is_current", ASCENDING)],
        unique=True,
        partialFilterExpression={"is_current": True},
        name="idx_current_extraction",
    )

    # auxiliary collections
    await db[CollectionName.VALIDATION_ERRORS].create_index([("document_id", ASCENDING)])
    await db[CollectionName.VALIDATION_ERRORS].create_index([("extraction_id", ASCENDING)])
    await db[CollectionName.PROCESSING_HISTORY].create_index(
        [("document_id", ASCENDING), ("started_at", ASCENDING)]
    )
    await db[CollectionName.CORRECTIONS].create_index([("extraction_id", ASCENDING)])
    await db[CollectionName.CHUNKS].create_index([("document_id", ASCENDING)])
    await db[CollectionName.SPREADSHEET_ROWS].create_index([("document_id", ASCENDING)])
    await db[CollectionName.DEAD_LETTER_JOBS].create_index([("document_id", ASCENDING)])
    await db[CollectionName.USERS].create_index([("email", ASCENDING)], unique=True)

    # Atlas Search & Vector Search indexes (supported on mongodb/mongodb-atlas-local / Atlas)
    await _ensure_atlas_search_indexes(db, cfg.EMBEDDING_DIMENSIONS)


async def _ensure_atlas_search_indexes(db, embedding_dimensions: int) -> None:
    try:
        pages_coll = db[CollectionName.DOCUMENT_PAGES]
        existing_page_indexes = [
            idx.get("name") async for idx in pages_coll.list_search_indexes()
        ]
        if "pages_text_search" not in existing_page_indexes:
            search_model = SearchIndexModel(
                name="pages_text_search",
                definition={
                    "mappings": {
                        "dynamic": False,
                        "fields": {
                            "text": {"type": "string"},
                            "document_id": {"type": "string"},
                        },
                    }
                },
            )
            await pages_coll.create_search_index(model=search_model)

        chunks_coll = db[CollectionName.CHUNKS]
        existing_chunk_indexes = [
            idx.get("name") async for idx in chunks_coll.list_search_indexes()
        ]
        if "chunks_vector_index" not in existing_chunk_indexes:
            vector_model = SearchIndexModel(
                name="chunks_vector_index",
                type="vectorSearch",
                definition={
                    "fields": [
                        {
                            "type": "vector",
                            "path": "embedding",
                            "numDimensions": embedding_dimensions,
                            "similarity": "cosine",
                        },
                        {"type": "filter", "path": "document_id"},
                    ]
                },
            )
            await chunks_coll.create_search_index(model=vector_model)
    except OperationFailure as exc:
        logger.warning(
            "Atlas Search/Vector Search index setup skipped (fallback text/numpy mode will apply)",
            extra={"extra_data": {"error": str(exc)}},
        )
    except Exception as exc:
        logger.warning(
            "Search index check skipped",
            extra={"extra_data": {"error": str(exc)}},
        )
