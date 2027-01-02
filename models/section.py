from datetime import date, datetime
from enum import StrEnum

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
