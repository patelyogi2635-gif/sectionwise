from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pymongo.asynchronous.database import AsyncDatabase

from controllers.retrieval import read_section_on
from core.clients import get_db
from models.section import SectionResponse

router = APIRouter()


@router.get("/{act}/{number}")
async def get_section(
    db: Annotated[AsyncDatabase, Depends(get_db)],
    act: Annotated[str, Path(max_length=30, pattern=r"^[A-Za-z-]+$")],
    number: Annotated[str, Path(max_length=10, pattern=r"^[0-9]{1,4}-?[A-Za-z]{0,3}$")],
    on: Annotated[date | None, Query(description="The date, today in India if left out")] = None,
) -> SectionResponse:
    """Return the official text of a section that was in force on a date."""
    return await read_section_on(db, act, number, on)
