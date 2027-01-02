from datetime import date, datetime, timedelta, timezone

from pymongo.asynchronous.database import AsyncDatabase

from controllers import store
from core.errors import ErrorCode, app_error
from models.section import Act, Section, SectionResponse, SectionStatus

INDIA = timezone(timedelta(hours=5, minutes=30))


def today_in_india() -> date:
    """Return the present date in India."""
    return datetime.now(INDIA).date()


async def read_section_on(
    db: AsyncDatabase, act_id: str, number: str, on: date | None
) -> SectionResponse:
    """Read the exact text of a section that was in force on a date.

    A provision that waits for a check is left out, and a warning says so.

    Args:
        db: The application database.
        act_id: The act, such as bns.
        number: The section number, such as 41A or 105-I.
        on: The date, or None for today in India.

    Returns:
        The section with its provisions, source and warnings.

    Raises:
        HTTPException: ACT_NOT_FOUND, SECTION_NOT_FOUND or SECTION_NOT_IN_FORCE.
    """
    day = on or today_in_india()
    act_id = act_id.lower()
    number = number.replace("-", "").upper()
    act = await store.get_act(db, act_id)
    if act is None:
        raise app_error(ErrorCode.ACT_NOT_FOUND)
    section = await store.get_section(db, act_id, number, day)
    if section is None:
        exists = await store.section_exists(db, act_id, number)
        code = ErrorCode.SECTION_NOT_IN_FORCE if exists else ErrorCode.SECTION_NOT_FOUND
        raise app_error(code)
    checked = [p for p in section.provisions if p.status is not SectionStatus.PENDING_CHECK]
    fields = set(SectionResponse.model_fields) & set(Section.model_fields)
    return SectionResponse(
        **section.model_dump(include=fields - {"provisions"}),
        provisions=checked,
        act_title=act.title,
        on=day,
        text_as_of=act.text_as_of,
        warnings=section_warnings(act, section, day),
    )


def section_warnings(act: Act, section: Section, on: date) -> list[str]:
    """List what a reader must know before relying on a section.

    Args:
        act: The act.
        section: The section version.
        on: The date that was asked for.

    Returns:
        Plain sentences, or an empty list.
    """
    warnings = []
    if section.effective_to is not None:
        warnings.append(f"This law was in force only until {section.effective_to.isoformat()}.")
    if act.text_as_of is None:
        warnings.append(
            "The date up to which this text includes changes is not confirmed. The wording may "
            "have been different on the date you chose."
        )
    elif on < act.text_as_of:
        warnings.append(
            f"This text includes changes up to {act.text_as_of.isoformat()}. The wording may "
            "have been different on the date you chose."
        )
    waiting = [p for p in section.provisions if p.status is SectionStatus.NOT_IN_FORCE]
    ids = {provision.provision_id for provision in waiting}
    labels = [p.label or p.provision_id for p in waiting if p.parent_id not in ids]
    if labels:
        warnings.append(f"Not in force: {', '.join(labels)}. Do not rely on this part.")
    if any(p.status is SectionStatus.PENDING_CHECK for p in section.provisions):
        warnings.append(
            "The official file prints a Gujarat amendment to this section. It is not shown, "
            "because its start date is not confirmed."
        )
    return warnings
