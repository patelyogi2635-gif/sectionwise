from typing import Annotated

from fastapi import APIRouter, Depends
from pymongo.asynchronous.database import AsyncDatabase

from config import Settings, get_settings
from controllers.retrieval import preview_search
from core.clients import Embed, get_db, get_embed, require_admin
from models.section import SearchPreview, SearchRequest

router = APIRouter(dependencies=[Depends(require_admin)])


@router.post(
    "/search-preview",
    response_model_exclude={"context": {"__all__": {"provisions"}}},
)
async def search_preview(
    request: SearchRequest,
    db: Annotated[AsyncDatabase, Depends(get_db)],
    embed: Annotated[Embed | None, Depends(get_embed)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SearchPreview:
    """Show the chosen law, the best sections and the linked provisions, with no model answer."""
    return await preview_search(db, embed, settings, request)
