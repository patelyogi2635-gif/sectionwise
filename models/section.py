from datetime import date, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class SectionStatus(StrEnum):
    IN_FORCE = "in_force"
    REPEALED = "repealed"
    OMITTED = "omitted"
    NOT_IN_FORCE = "not_in_force"
    PROPOSED = "proposed"
    PENDING_CHECK = "pending_check"


class ProvisionKind(StrEnum):
    MAIN = "main"
    SUBSECTION = "subsection"
    CLAUSE = "clause"
    PROVISO = "proviso"
    EXCEPTION = "exception"
    EXPLANATION = "explanation"
    ILLUSTRATION = "illustration"
    DEFINITION = "definition"
    AMENDMENT = "amendment"


class LinkType(StrEnum):
    DEFINITION = "definition"
    EXCEPTION = "exception"
    PROVISO = "proviso"
    PUNISHMENT = "punishment"
    REPLACED_BY = "replaced_by"


class LinkSource(StrEnum):
    MAPPING = "mapping"
    TEXT = "text"


class SearchMode(StrEnum):
    PROPERTY_BUY = "property_buy"
    PROPERTY_SELL = "property_sell"
    PROPERTY_DISPUTE = "property_dispute"
    CRIME_INFO = "crime_info"
    MY_SITUATION = "my_situation"


class LawChoice(StrEnum):
    IPC = "ipc"
    BNS = "bns"
    CRPC = "crpc"
    BNSS = "bnss"
    BOTH = "both"
    UNKNOWN = "unknown"
    NOT_USED = "not_used"


class DatePrecision(StrEnum):
    DAY = "day"
    MONTH = "month"
    YEAR = "year"
    RANGE = "range"


class PrintedLine(BaseModel):
    text: str
    page: int
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    bold: bool
    centred: bool = False
    full: bool = False
    marks: list[str] = Field(default_factory=list)


class Paragraph(BaseModel):
    text: str
    page: int
    page_end: int
    size: float
    bold: bool
    centred: bool


class ContentsEntry(BaseModel):
    number: str
    title: str


class SectionBlock(BaseModel):
    number: str
    contents_title: str
    chapter: str
    lines: list[PrintedLine]
    state_lines: list[PrintedLine]


class ActReport(BaseModel):
    act_id: str
    contents_count: int
    section_count: int
    missing: list[str] = Field(default_factory=list)
    repeated: list[str] = Field(default_factory=list)
    very_short: list[str] = Field(default_factory=list)
    very_long: list[str] = Field(default_factory=list)
    unmatched_brackets: list[str] = Field(default_factory=list)
    title_differences: list[str] = Field(default_factory=list)
    suspected_typos: list[str] = Field(default_factory=list)
    omitted_sections: list[str] = Field(default_factory=list)
    state_provisions: list[str] = Field(default_factory=list)
    skipped_states: dict[str, int] = Field(default_factory=dict)
    schedule_rows: int = 0
    unparsed_schedule_rows: list[str] = Field(default_factory=list)
    relinked_schedule_rows: list[str] = Field(default_factory=list)
    overrides_applied: list[str] = Field(default_factory=list)
    overrides_unmatched: list[str] = Field(default_factory=list)


class Act(BaseModel):
    act_id: str
    title: str
    short: str
    group: str
    state: str
    raw_file: str
    effective_from: date | None
    effective_to: date | None
    last_section: int | None
    source_url: str | None
    downloaded_on: date | None
    text_as_of: date | None
    sha256: str | None


class Provision(BaseModel):
    provision_id: str
    label: str
    kind: ProvisionKind
    parent_id: str | None
    text: str
    status: SectionStatus
    state: str = "IN"


class Section(BaseModel):
    section_id: str
    act_id: str
    number: str
    sort_key: str
    title: str
    chapter: str
    text: str
    provisions: list[Provision]
    amendment_notes: list[str] = Field(default_factory=list)
    state: str = "IN"
    version: int = 1
    effective_from: date | None
    effective_to: date | None
    status: SectionStatus
    source_url: str | None
    page_start: int
    page_end: int
    content_hash: str
    verified_at: datetime | None = None


class SectionLink(BaseModel):
    from_id: str
    to_id: str
    type: LinkType
    subject: str
    verified: bool = False
    source: LinkSource = LinkSource.MAPPING


class ScheduleRow(BaseModel):
    row_id: str
    act_id: str
    part: str
    provision: str
    provision_id: str | None
    offence: str
    punishment: str
    cognizable: str
    bailable: str
    court: str
    status: SectionStatus
    page: int


class Chunk(BaseModel):
    chunk_id: str
    section_id: str
    provision_id: str
    act_id: str
    kind: ProvisionKind
    state: str
    status: SectionStatus
    effective_from: date
    effective_to: date
    prefix: str
    text: str
    content_hash: str


class SectionResponse(BaseModel):
    act_id: str
    act_title: str
    section_id: str
    number: str
    title: str
    chapter: str
    on: date
    status: SectionStatus
    version: int
    effective_from: date | None
    effective_to: date | None
    text: str
    provisions: list[Provision]
    amendment_notes: list[str]
    source_url: str | None
    text_as_of: date | None
    warnings: list[str]


class DateWindow(BaseModel):
    start: date
    end: date


class DateSpan(DateWindow):
    precision: DatePrecision


class RuleDecision(BaseModel):
    penal: LawChoice
    penal_reason: str
    procedure: LawChoice
    procedure_reason: str
    offence: DateSpan | None
    proceedings: DateSpan | None
    needs_advocate: bool
    forced: list[str]
    windows: dict[str, DateWindow]
    other_acts: DateWindow


class SearchFilter(BaseModel):
    lanes: list[dict[str, DateWindow]]
    states: list[str]
    statuses: list[SectionStatus]


class DeadlineRule(BaseModel):
    situation: str
    provision_id: str
    years: int = Field(default=0, ge=0)
    months: int = Field(default=0, ge=0)
    days: int = Field(default=0, ge=0)
    starts_from: str
    reviewed_by: str | None = None


class Deadline(BaseModel):
    due: date | None
    reason: str


class SearchMethod(StrEnum):
    HYBRID = "hybrid"
    TEXT = "text"
    VECTOR = "vector"


class LookupOutcome(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    ACT_NOT_LOADED = "act_not_loaded"


class Citation(BaseModel):
    label: str
    number: str
    parts: list[str] = Field(default_factory=list)
    act_id: str | None = None
    other_act: bool = False


class ExactMatch(BaseModel):
    act_id: str
    law: str
    section_id: str
    provision_id: str
    number: str
    title: str
    version: int
    status: SectionStatus
    in_force_from: date | None
    in_force_to: date | None
    applies: bool


class ExactLookup(BaseModel):
    citation: str
    outcome: LookupOutcome
    ask_which_act: bool
    matches: list[ExactMatch]


class SearchHit(BaseModel):
    rank: int = 0
    act_id: str
    law: str
    section_id: str
    number: str
    title: str
    version: int
    status: SectionStatus
    in_force_from: date | None
    in_force_to: date | None
    provision_ids: list[str]
    exact: bool = False
    score: float | None = None
    vector_score: float | None = None
    vector_rank: int | None = None
    text_score: float | None = None
    text_rank: int | None = None


class LinkedProvision(BaseModel):
    group: str
    type: LinkType
    from_id: str
    to_id: str
    printed_as: str
    act_id: str
    law: str
    section_id: str
    number: str
    title: str
    version: int
    in_force_from: date | None
    in_force_to: date | None


class ContextProvision(BaseModel):
    provision_id: str
    label: str
    text: str


class ContextSection(BaseModel):
    section_id: str
    version: int
    whole: bool
    tokens: int
    provisions: list[ContextProvision]


class SearchResult(BaseModel):
    filter: SearchFilter
    exact: list[ExactLookup]
    ask_which_act: bool
    results: list[SearchHit]
    linked: list[LinkedProvision]
    context: list[ContextSection]
    left_out: int
    text_only: bool
    weak: bool
    retried: bool
    strength: float | None
    fusion: str | None
    rejected_queries: list[list[str]]
    warnings: list[str]
    timings_ms: dict[str, int]


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    mode: SearchMode
    offence_date: str | None = Field(default=None, max_length=21, examples=["2024-08-10"])
    proceedings_date: str | None = Field(default=None, max_length=21, examples=[None])
    state: Literal["GJ"] = "GJ"


class SearchPreview(SearchResult):
    decision: RuleDecision
