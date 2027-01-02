import re
from calendar import monthrange
from collections.abc import Sequence
from datetime import date, timedelta

from core.errors import ErrorCode, app_error
from models.section import (
    Act,
    DatePrecision,
    DateSpan,
    DateWindow,
    Deadline,
    DeadlineRule,
    LawChoice,
    RuleDecision,
    SearchFilter,
    SearchMode,
    Section,
    SectionStatus,
)

NEW_LAWS_BEGAN = date(2024, 7, 1)
LAST_OLD_DAY = NEW_LAWS_BEGAN - timedelta(days=1)
PROPERTY_ACTS = ("tpa", "registration", "limitation")
CRIMINAL_MODES = frozenset({SearchMode.CRIME_INFO, SearchMode.MY_SITUATION})
CRIMINAL_LAW_MODES = CRIMINAL_MODES | {SearchMode.PROPERTY_DISPUTE}
STATES = ("IN", "GJ")
CITABLE = (SectionStatus.IN_FORCE, SectionStatus.REPEALED)
AGRICULTURAL_LAND_PROVISION = "gj-tenancy-63"
DATE_TEXT = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", re.ASCII)
REVIEW_WARNING = (
    "The rule that chooses between the old and the new criminal laws has not been reviewed by an "
    "advocate yet."
)


def _bad_date(message: str) -> Exception:
    """Build the error for a date that cannot be used."""
    return app_error(ErrorCode.INVALID_REQUEST, message)


def _read_one(text: str) -> DateSpan:
    """Read a day, a month or a year as the days it covers."""
    found = DATE_TEXT.fullmatch(text)
    if not found:
        raise _bad_date("Write a date as YYYY-MM-DD, YYYY-MM or YYYY.")
    year, month, day = (int(part) if part else None for part in found.groups())
    try:
        if day:
            start = end = date(year, month, day)
            return DateSpan(start=start, end=end, precision=DatePrecision.DAY)
        start = date(year, month or 1, 1)
        last = month or 12
        end = date(year, last, monthrange(year, last)[1])
    except ValueError:
        raise _bad_date("This date does not exist.") from None
    precision = DatePrecision.MONTH if month else DatePrecision.YEAR
    return DateSpan(start=start, end=end, precision=precision)


def read_date(text: str | None, today: date) -> DateSpan | None:
    """Turn a written date into the days it covers.

    Args:
        text: YYYY-MM-DD, YYYY-MM, YYYY, or a start and an end joined by a slash. None or an
            empty text means that the date is not known.
        today: The present date. The present month or year is cut off at this day.

    Returns:
        The first and last possible day with the precision, or None.

    Raises:
        HTTPException: INVALID_REQUEST for a wrong format, a future date, a range that runs
            backwards, or a range with only a year at one end.
    """
    if not text or not text.strip():
        return None
    parts = [_read_one(part.strip()) for part in text.split("/")]
    if len(parts) > 2:
        raise _bad_date("A range has one start and one end.")
    if len(parts) == 2 and any(part.precision is DatePrecision.YEAR for part in parts):
        raise _bad_date("A range needs a month or a day at both ends.")
    first, last = parts[0], parts[-1]
    if first.start > today or last.start > today:
        raise _bad_date("The date is in the future.")
    if first.start > last.start or first.end > last.end:
        raise _bad_date("The range ends before it starts.")
    precision = first.precision if len(parts) == 1 else DatePrecision.RANGE
    return DateSpan(start=first.start, end=min(last.end, today), precision=precision)


def choose_penal(offence: DateSpan | None) -> tuple[LawChoice, str]:
    """Choose the penal law from the date of the offence.

    Args:
        offence: The days in which the offence happened, or None.

    Returns:
        The law and the reason in one sentence.
    """
    if offence is None:
        return LawChoice.UNKNOWN, "The date of the offence is not known."
    if offence.end < NEW_LAWS_BEGAN:
        return LawChoice.IPC, "The offence ended before 1 July 2024."
    if offence.start >= NEW_LAWS_BEGAN:
        return LawChoice.BNS, "The offence began on or after 1 July 2024."
    if offence.precision is DatePrecision.RANGE:
        return LawChoice.BOTH, "The offence ran across 1 July 2024, when the law changed."
    return LawChoice.UNKNOWN, "The date is not exact enough. The law changed on 1 July 2024."


def choose_procedure(
    proceedings: DateSpan | None, offence: DateSpan | None
) -> tuple[LawChoice, str]:
    """Choose the procedure law from the date on which proceedings began.

    Args:
        proceedings: The days in which the proceedings may have begun, or None.
        offence: The days in which the offence happened, or None.

    Returns:
        The law and the reason in one sentence.
    """
    if proceedings is None:
        if offence is not None and offence.start >= NEW_LAWS_BEGAN:
            reason = "The offence, and so any proceedings, began on or after 1 July 2024."
            return LawChoice.BNSS, reason
        reason = "It is not known whether proceedings began before 1 July 2024."
        return LawChoice.UNKNOWN, reason
    if proceedings.end < NEW_LAWS_BEGAN:
        return LawChoice.CRPC, "The proceedings began before 1 July 2024."
    if proceedings.start >= NEW_LAWS_BEGAN:
        return LawChoice.BNSS, "The proceedings began on or after 1 July 2024."
    return LawChoice.UNKNOWN, "The date is not exact enough. The law changed on 1 July 2024."


def _windows(span: DateSpan | None, old: str, new: str, today: date) -> dict[str, DateWindow]:
    """Give the old and the new law the days on which each one must have been in force."""
    if span is None:
        return {
            old: DateWindow(start=LAST_OLD_DAY, end=LAST_OLD_DAY),
            new: DateWindow(start=today, end=today),
        }
    if span.start < NEW_LAWS_BEGAN <= span.end:
        return {
            old: DateWindow(start=span.start, end=LAST_OLD_DAY),
            new: DateWindow(start=NEW_LAWS_BEGAN, end=span.end),
        }
    return {name: DateWindow(start=span.start, end=span.end) for name in (old, new)}


def decide(
    mode: SearchMode,
    offence: DateSpan | None,
    proceedings: DateSpan | None,
    today: date,
    *,
    transaction: DateSpan | None = None,
    agricultural_land: bool = False,
) -> RuleDecision:
    """Apply every date rule to one question.

    Args:
        mode: What the user asks about.
        offence: The days in which the offence happened, or None.
        proceedings: The days in which the proceedings may have begun, or None.
        today: The present date in India.
        transaction: The days of a property transaction, or None for today.
        agricultural_land: True when the question is about agricultural land.

    Returns:
        The chosen laws with reasons, the days on which each act must have been in force, and
        the provisions that must be in the results.

    Raises:
        HTTPException: INVALID_REQUEST when the proceedings ended before the offence began.
    """
    if offence and proceedings and proceedings.end < offence.start:
        raise _bad_date("The proceedings cannot begin before the offence.")
    present = transaction or DateWindow(start=today, end=today)
    other_acts = DateWindow(start=present.start, end=present.end)
    penal, penal_reason = choose_penal(offence)
    procedure, procedure_reason = choose_procedure(proceedings, offence)
    windows = _windows(offence, "ipc", "bns", today)
    if proceedings is None and procedure is LawChoice.BNSS:
        now = DateWindow(start=today, end=today)
        windows |= {"crpc": now, "bnss": now}
    else:
        windows |= _windows(proceedings, "crpc", "bnss", today)
    if mode not in CRIMINAL_LAW_MODES:
        penal = procedure = LawChoice.NOT_USED
        penal_reason = procedure_reason = "This question is searched in the property acts only."
        windows = {}
    return RuleDecision(
        penal=penal,
        penal_reason=penal_reason,
        procedure=procedure,
        procedure_reason=procedure_reason,
        offence=offence,
        proceedings=proceedings,
        needs_advocate=penal is LawChoice.BOTH,
        forced=[AGRICULTURAL_LAND_PROVISION] if agricultural_land else [],
        windows=windows,
        other_acts=other_acts,
    )


def window_of(decision: RuleDecision, act_id: str) -> DateWindow:
    """Return the days on which an act must have been in force."""
    return decision.windows.get(act_id, decision.other_acts)


def _criminal_lanes(decision: RuleDecision) -> list[list[str]]:
    """Group the criminal acts into one lane, or two when both penal laws are searched."""
    both = (LawChoice.BOTH, LawChoice.UNKNOWN)
    procedure = ["bnss", "crpc"] if decision.procedure in both else [decision.procedure.value]
    if decision.penal not in both:
        return [[decision.penal.value, *procedure]]
    new = ["bns", *(act for act in procedure if act == "bnss")]
    old = ["ipc", *(act for act in procedure if act == "crpc")]
    return [new, old]


def build_filter(mode: SearchMode, decision: RuleDecision, wide: bool = False) -> SearchFilter:
    """Build the filter that every search of one question must use.

    Each lane is searched alone, so that one law cannot push the other out of the results.

    Args:
        mode: What the user asks about.
        decision: The result of the date rules.
        wide: True for the second try, which adds the property acts to a crime search and the
            criminal acts to a dispute. Buy and sell searches never change.

    Returns:
        The acts of each lane with their dates, the states and the allowed statuses.
    """
    lanes = [[]]
    if mode in CRIMINAL_MODES or (wide and mode in CRIMINAL_LAW_MODES):
        lanes = _criminal_lanes(decision)
    if mode not in CRIMINAL_MODES or wide:
        lanes[0] = [*lanes[0], *PROPERTY_ACTS]
    return SearchFilter(
        lanes=[{act: window_of(decision, act) for act in lane} for lane in lanes],
        states=list(STATES),
        statuses=list(CITABLE),
    )


def applies_in(
    status: SectionStatus, start: date | None, end: date | None, window: DateWindow
) -> bool:
    """Tell whether a law text may be cited for these days.

    Args:
        status: The stored status.
        start: The first day in force, or None when it is not known.
        end: The last day in force, or None when it is still in force.
        window: The days that matter.

    Returns:
        True when the text was in force on at least one of the days.
    """
    if status not in CITABLE or start is None:
        return False
    return start <= window.end and (end is None or end >= window.start)


def section_applies(section: Section, decision: RuleDecision) -> bool:
    """Tell whether a section version may be cited under the decision."""
    window = window_of(decision, section.act_id)
    return applies_in(section.status, section.effective_from, section.effective_to, window)


def old_text_warning(act: Act, on: date) -> str | None:
    """Warn when the wording may have been different on a date.

    Args:
        act: The act, with the date up to which its text includes changes.
        on: The earliest date that matters.

    Returns:
        One or two plain sentences, or None.
    """
    if act.text_as_of is None:
        return (
            "The date up to which this text includes changes is not confirmed. The wording may "
            "have been different on the date you chose."
        )
    if on < act.text_as_of:
        return (
            f"This text includes changes up to {act.text_as_of.isoformat()}. The wording may "
            "have been different on the date you chose."
        )
    return None


def decision_warnings(
    decision: RuleDecision, acts: Sequence[Act], reviewed_by: str | None
) -> list[str]:
    """List what a reader must know about the law that was chosen.

    Args:
        decision: The result of the date rules.
        acts: The acts that appear in the results.
        reviewed_by: The advocate who reviewed the change-over rules, or None.

    Returns:
        Plain sentences. Each one about an act starts with its short name.
    """
    warnings = []
    if decision.penal is not LawChoice.NOT_USED and not reviewed_by:
        warnings.append(REVIEW_WARNING)
    for act in acts:
        text = old_text_warning(act, window_of(decision, act.act_id).start)
        if text:
            warnings.append(f"{act.short}: {text}")
    return warnings


def _add_months(start: date, months: int) -> date:
    """Move a date by calendar months, and stop at the last day of a shorter month."""
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    return date(year, month + 1, min(start.day, monthrange(year, month + 1)[1]))


def calculate_deadline(rule: DeadlineRule | None, start: date | None) -> Deadline:
    """Calculate a deadline, but only from a reviewed rule and a known start date.

    Args:
        rule: The rule for the situation, or None when none is loaded.
        start: The day from which the period runs, or None.

    Returns:
        The last day, or no day with the reason why it is unknown.
    """
    if rule is None:
        return Deadline(due=None, reason="No deadline rule is loaded for this situation.")
    if not rule.reviewed_by:
        return Deadline(due=None, reason="The deadline rule has not been reviewed.")
    if not (rule.years or rule.months or rule.days):
        return Deadline(due=None, reason="The deadline rule has no period.")
    if start is None:
        return Deadline(due=None, reason="The date on which the period starts is not known.")
    due = _add_months(start, rule.years * 12 + rule.months) + timedelta(days=rule.days)
    return Deadline(due=due, reason=f"Counted from: {rule.starts_from}.")
