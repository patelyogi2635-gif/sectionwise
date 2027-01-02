import asyncio
import re
import time
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from itertools import chain, zip_longest

import structlog
from fastapi import HTTPException
from pymongo.asynchronous.database import AsyncDatabase

from config import Settings
from controllers import rules, store
from controllers.llm import estimate_tokens
from controllers.rules import old_text_warning
from core.clients import Embed
from core.errors import ErrorCode, app_error
from models.section import (
    Act,
    Citation,
    ContextProvision,
    ContextSection,
    ExactLookup,
    ExactMatch,
    LawChoice,
    LinkedProvision,
    LinkType,
    LookupOutcome,
    Provision,
    ProvisionKind,
    RuleDecision,
    SearchFilter,
    SearchHit,
    SearchMethod,
    SearchMode,
    SearchPreview,
    SearchRequest,
    SearchResult,
    Section,
    SectionLink,
    SectionResponse,
    SectionStatus,
)

log = structlog.get_logger()

INDIA = timezone(timedelta(hours=5, minutes=30))
DIGITS = str.maketrans("०१२३४५६७८९૦૧૨૩૪૫૬૭૮૯", "01234567890123456789")
ACT_NAMES = {
    "bnss": r"bnss|b\.n\.s\.s\.?|bharatiya\s+nagarik\s+suraksha\s+sanhita|बीएनएसएस"
    r"|भारतीय\s+नागरिक\s+सुरक्षा\s+संहिता|બીએનએસએસ|ભારતીય\s+નાગરિક\s+સુરક્ષા\s+સંહિતા",
    "bns": r"bns|b\.n\.s\.?|bharatiya\s+nyaya\s+sanhita|बीएनएस|भारतीय\s+न्याय\s+संहिता"
    r"|બીએનએસ|ભારતીય\s+ન્યાય\s+સંહિતા",
    "ipc": r"ipc|i\.p\.c\.?|indian\s+penal\s+code|आईपीसी|भारतीय\s+दंड\s+संहिता|આઈપીસી"
    r"|ભારતીય\s+દંડ\s+સંહિતા",
    "crpc": r"cr\.?\s?p\.?\s?c\.?|code\s+of\s+criminal\s+procedure|criminal\s+procedure\s+code"
    r"|सीआरपीसी|दंड\s+प्रक्रिया\s+संहिता|સીઆરપીસી",
    "tpa": r"tpa|transfer\s+of\s+property\s+act",
    "registration": r"(?:indian\s+)?registration\s+act",
    "limitation": r"(?:indian\s+)?limitation\s+act",
}
ANY_ACT = (
    r"(?<![a-z0-9])(?:the\s+)?(?:"
    + "|".join(f"(?P<{name}_@>{names})" for name, names in ACT_NAMES.items())
    + r")(?![a-z0-9])(?:,?\s*(?:18|19|20)\d\d(?!\d))?"
)
OTHER_ACT = (
    r"(?:of|under)\s+(?:the\s+)?(?!this\b)(?:[\w().&'-]+\s+){1,10}?"
    r"(?:act|code|sanhita|adhiniyam|rules)\b(?:,?\s*(?:18|19|20)\d\d(?!\d))?"
)
SECTION_WORD = (
    r"(?:(?<![a-z0-9'’-])(?:sections?|secs?\.?|ss?\.|u/s\.?|dhara|kalam)(?![a-z])"
    r"|§+|धाराओं|धारा|કલમો|કલમ|ધારા)\s*"
)
INNER_PARTS = r"(?:(?<![a-z0-9])(?:sub-?\s?section|clause)\s*\(\s*\w{1,5}\s*\)\s*of\s+)*+"
NUMBER = (
    r"(?!(?:18|19|20)\d\d)\d{1,4}(?:-?(?!(?:st|nd|rd|th)\b)[a-z]{1,2})?(?![a-z0-9])"
    r"(?:\s*\(\s*\w{1,5}\s*\))*"
)
ITEM = rf"(?>[\[\s]{{0,4}}{INNER_PARTS}(?:{SECTION_WORD}\[*)?{NUMBER})"
SEPARATOR = (
    r"[\s\]]{0,4}(?:,\s*(?:and\b|or\b)?|&|/|(?:and|or|to|read\s+with|r/w|aur|ane)\b"
    r"|और|तथा|या|અને|અથવા)\s*"
)
NEXT_WORD = (
    r"(?!\s+(?!(?:and|or|of|under|to|read|in|is|are|aur|ane|ki|ka|ke|ni|no|na|ma|"
    r"ipc|bns|bnss|crpc|tpa)\b)[a-z])"
)
MORE = f"(?>{SEPARATOR}{ITEM}{NEXT_WORD})"
NUMBERS = f"{ITEM}{MORE}*+"
BARE_NUMBERS = f"{ITEM}{MORE}{{0,4}}+"
JOIN = r"(?:\s|'s|(?:of|the|under|ki|ka|ke|ni|no|na)\b|की|का|के|ની|નો|ના)*+"
INCLUSIVE = r"\]{0,4}(?:\s*\(both\s+inclusive[^()]{0,60}\))?(?:\s*,\s*as\s+the\s+case\s+may\s+be)?"
TAIL = INCLUSIVE + r"(?:\s*,)?(?:\s*\bin\b)?" + JOIN
OTHER_TAIL = INCLUSIVE + r"(?:\s*,)?\s*"
CITATION = re.compile(
    f"{ANY_ACT.replace('@', 'a')}{JOIN}(?P<after>{NUMBERS})"
    f"|(?P<before>{INNER_PARTS}{SECTION_WORD}\\[*{NUMBERS})"
    f"(?:{TAIL}{ANY_ACT.replace('@', 'b')}|{OTHER_TAIL}(?P<other>{OTHER_ACT}))?"
    f"|(?<![\\w.,-])(?P<bare>{BARE_NUMBERS}){JOIN}{ANY_ACT.replace('@', 'c')}",
    re.IGNORECASE,
)
ACT_ALONE = re.compile(ANY_ACT.replace("@", "d"), re.IGNORECASE)
ONE_ITEM = re.compile(
    f"(?P<inner>{INNER_PARTS})(?:{SECTION_WORD})?(?P<number>{NUMBER})", re.IGNORECASE
)
LONGEST_RANGE = 20
COMMON_WORDS = frozenset(
    "a about am an and are as at be by can case does do for from i in is it its law may me mean "
    "means my of on or say says section sections shall should tell that the this to under what "
    "when which will with है हैं क्या की का के को में से છે શું ની નો ના માં".split()
)
MONTHS = (
    "january february march april may june july august september october november december "
    "jan feb mar apr jun jul aug sep sept oct nov dec"
).split()
DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
NOT_NAMES = frozenset(
    "act bharatiya bns bnss code collector constitution court criminal crpc fir government "
    "gujarat high hindu i india indian ipc limitation magistrate nagarik noc nyaya parliament "
    "penal police procedure property registrar registration rera sanhita session sessions state "
    "suraksha supreme tpa transfer".split()
)
UNCLEAR_MONTHS = ("may", "march", "mar", "dec", "sep")
LOWER_MONTHS = "|".join(name for name in MONTHS if name not in UNCLEAR_MONTHS)
DATE_WORD = re.compile(
    rf"\b(?:{LOWER_MONTHS}|{'|'.join(DAYS)})\b|\b(?-i:May|March)\b(?=\s*(?:\d|$|[.,]))",
    re.IGNORECASE,
)
AMOUNT = re.compile(
    r"₹|\b(?:rs\b\.?|inr\b|rupees?\b|lakhs?\b|lacs?\b|crores?\b|paise\b|dollars?\b)"
    r"|रुपये|रुपए|लाख|करोड़|રૂપિયા|લાખ|કરોડ",
    re.IGNORECASE,
)
REDACTION_MARK = re.compile(r"[\[\]<>{}]|\bredacted\b|\*{2,}|\bx{3,}\b", re.IGNORECASE)
NAME_PHRASE = re.compile(
    r"\b(?:my name is|named|mera naam|maru naam|mr\b\.?|mrs\b\.?|ms\b\.?|dr\b\.?|shri|smt\b\.?)"
    r"\s*[\w.'-]*|मेरा\s+नाम\s*\S*|મારું\s+નામ\s*\S*|श्री\s+\S+|શ્રી\s+\S+",
    re.IGNORECASE,
)
CAPITAL = re.compile(r"(?<![\w'’-])[A-Z][\w'’]*")
LINK_GROUPS = ("definition", "punishment", "exception", "procedure")
GROUP_OF = {
    LinkType.DEFINITION: "definition",
    LinkType.PUNISHMENT: "punishment",
    LinkType.EXCEPTION: "exception",
    LinkType.PROVISO: "exception",
}
PROCEDURE_ACTS = frozenset({LawChoice.BNSS.value, LawChoice.CRPC.value})
RULE_KINDS = frozenset(
    {ProvisionKind.SUBSECTION, ProvisionKind.DEFINITION, ProvisionKind.AMENDMENT}
)
SIDE_KINDS = frozenset({ProvisionKind.PROVISO, ProvisionKind.EXCEPTION, ProvisionKind.EXPLANATION})
AGREEMENT_SIZE = 3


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
    text_warning = old_text_warning(act, on)
    if text_warning:
        warnings.append(text_warning)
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


def _parts(text: str) -> list[str]:
    """Read the labels in brackets, such as 4 and a in (4)(a)."""
    return [part.lower() for part in re.findall(r"\(\s*(\w{1,5})\s*\)", text)]


def _read_numbers(text: str, act_id: str | None, other_act: bool) -> list[Citation]:
    """Read every number of a list such as sections 406, 420 and 441 to 447."""
    found = list(ONE_ITEM.finditer(text))
    citations: list[Citation] = []
    for index, item in enumerate(found):
        number = re.match(r"\d+-?[a-z]{0,2}", item["number"], re.IGNORECASE)[0]
        number = number.replace("-", "").upper()
        parts = _parts(item["inner"])[::-1] + _parts(item["number"])
        between = text[found[index - 1].end() : item.start()] if index else ""
        last = citations[-1].number if citations else ""
        if re.fullmatch(r"[\s\[\]]*to[\s\[]*", between, re.IGNORECASE) and last.isdigit():
            between_numbers = range(int(last) + 1, int(number) if number.isdigit() else 0)
            for middle in between_numbers if len(between_numbers) <= LONGEST_RANGE else ():
                citations.append(
                    Citation(
                        label=str(middle), number=str(middle), act_id=act_id, other_act=other_act
                    )
                )
        citations.append(
            Citation(
                label=number + "".join(f"({part})" for part in parts),
                number=number,
                parts=parts,
                act_id=act_id,
                other_act=other_act,
            )
        )
    return citations


def find_citations(text: str) -> Iterator[tuple[int, int, list[Citation]]]:
    """Find every place where a text names sections by number.

    Args:
        text: A question, or the text of a provision.

    Yields:
        The start, the end and the sections named there. act_id is None when no act is named.
        other_act is True when the text names an act that this app does not know.
    """
    for match in CITATION.finditer(text.translate(DIGITS)):
        named = [name for name, value in match.groupdict().items() if value and name[-2] == "_"]
        act_id = named[0][:-2] if named else None
        numbers = match["after"] or match["before"] or match["bare"]
        yield match.start(), match.end(), _read_numbers(numbers, act_id, bool(match["other"]))


def split_question(text: str) -> tuple[list[Citation], str]:
    """Take the named sections out of a question.

    A section without an act gets the act that the rest of the question names, if it names
    exactly one.

    Args:
        text: The question.

    Returns:
        The sections for exact lookup, and the words that are left for search. The words are
        empty when too few are left to describe anything.
    """
    text = " ".join(text.split())
    citations: list[Citation] = []
    rest, position = [], 0
    for start, end, found in find_citations(text):
        rest.append(text[position:start])
        position = end
        citations += [item for item in found if item not in citations]
    left = " ".join(" ".join([*rest, text[position:]]).split())
    acts = {match.lastgroup[:-2] for match in ACT_ALONE.finditer(left)}
    if len(acts) == 1:
        act_id = acts.pop()
        citations = [
            item if item.act_id or item.other_act else item.model_copy(update={"act_id": act_id})
            for item in citations
        ]
    plain = ACT_ALONE.sub(" ", left)
    words = [
        word
        for word in re.findall(r"[^\W\d][\w\u0900-\u0aff]*", plain.lower())
        if word not in COMMON_WORDS
    ]
    return citations, left if len(words) >= (2 if citations else 1) else ""


def query_problems(query: str) -> list[str]:
    """List what makes a query unsafe to send to the embedding service.

    Names are found by capital letters and by phrases such as "my name is". A name written in
    small letters cannot be found.

    Args:
        query: The search query.

    Returns:
        Any of number, date, amount, redaction mark and name, or an empty list.
    """
    problems = {
        "number": re.search(r"\d", query),
        "date": DATE_WORD.search(query),
        "amount": AMOUNT.search(query),
        "redaction mark": REDACTION_MARK.search(query),
        "name": NAME_PHRASE.search(query) or next(_capital_names(query), None),
    }
    return [name for name, found in problems.items() if found]


def _capital_names(text: str) -> Iterator[re.Match]:
    """Find words with a capital letter that do not start a sentence and are not legal words."""
    for match in CAPITAL.finditer(text):
        before = text[: match.start()].rstrip()
        if before and before[-1] not in ".?!:" and match[0].lower() not in NOT_NAMES:
            yield match


def remove_details(text: str) -> str:
    """Take names, dates, amounts and numbers out of an invented evaluation question.

    Only scripts/evaluate.py may use this, for evals/scenarios.jsonl.

    Args:
        text: The question without its section numbers.

    Returns:
        The remaining words. They pass query_problems.
    """
    for match in reversed(list(_capital_names(text))):
        text = f"{text[: match.start()]} {text[match.end() :]}"
    for pattern in (NAME_PHRASE, DATE_WORD, AMOUNT, REDACTION_MARK):
        text = pattern.sub(" ", text)
    text = re.sub(r"[^\s.,?!]*\d[^\s.,?!]*(?:[.,][^\s.,?!]+)*", " ", text)
    return " ".join(re.sub(r"\s+([.,?!])", r"\1", text).split())


async def look_up(
    db: AsyncDatabase, acts: dict[str, Act], citation: Citation, decision: RuleDecision
) -> ExactLookup:
    """Find exactly the section that was named, and never a near one.

    Args:
        db: The application database.
        acts: The loaded acts by ID.
        citation: The section that the question names.
        decision: The result of the date rules.

    Returns:
        One match for each act that has this section, with a mark that tells whether it applies
        on the relevant date. There is no match when the number or the sub-section does not exist.
    """
    asked = " ".join(part for part in (acts_short(acts, citation.act_id), citation.label) if part)
    if citation.other_act or (citation.act_id and citation.act_id not in acts):
        outcome = LookupOutcome.ACT_NOT_LOADED
        return ExactLookup(citation=asked, outcome=outcome, ask_which_act=False, matches=[])
    by_act: dict[str, ExactMatch] = {}
    for section in await store.find_sections(db, citation.number, citation.act_id):
        wanted = "-".join([section.section_id, *citation.parts])
        provision = next((p for p in section.provisions if p.provision_id == wanted), None)
        if citation.parts and provision is None:
            continue
        status = provision.status if citation.parts else section.status
        applies = status in rules.CITABLE and rules.section_applies(section, decision)
        known = by_act.get(section.act_id)
        if known and known.applies and not applies:
            continue
        by_act[section.act_id] = ExactMatch(
            act_id=section.act_id,
            law=acts_short(acts, section.act_id),
            section_id=section.section_id,
            provision_id=wanted,
            number=section.number,
            title=section.title,
            version=section.version,
            status=status,
            in_force_from=section.effective_from,
            in_force_to=section.effective_to,
            applies=applies,
        )
    return ExactLookup(
        citation=asked,
        outcome=LookupOutcome.FOUND if by_act else LookupOutcome.NOT_FOUND,
        ask_which_act=citation.act_id is None and bool(by_act),
        matches=list(by_act.values()),
    )


def acts_short(acts: dict[str, Act], act_id: str | None) -> str:
    """Return the short name of an act, or its ID when it is not loaded."""
    if act_id is None:
        return ""
    return acts[act_id].short if act_id in acts else act_id.upper()


async def embed_queries(
    embed: Embed | None, queries: Sequence[str], seconds: float
) -> list[list[float]] | None:
    """Turn all queries into vectors in one request, inside a short time limit.

    The limit covers the wait for the rate limiter, the request and its retries.

    Args:
        embed: Sends texts to the embedding service, or None when it is switched off.
        queries: Queries that passed query_problems.
        seconds: The most seconds to spend.

    Returns:
        One vector for each query, or None when the service did not answer in time.
    """
    if embed is None or not queries:
        return None
    try:
        async with asyncio.timeout(seconds):
            return await embed(queries, "query")
    except (TimeoutError, HTTPException) as error:
        log.warning("query_embedding_failed", error_type=type(error).__name__)
        return None


def group_chunks(chunks: Sequence[dict]) -> list[dict]:
    """Join the chunks of one section version and keep the best score of each kind.

    Args:
        chunks: The chunks from the store, best first.

    Returns:
        One entry for each section version, best first. Equal scores are sorted by ID.
    """
    groups: dict[tuple[str, int], dict] = {}
    for chunk in chunks:
        version = int(chunk["chunk_id"].rpartition("@")[2])
        key = (chunk["section_id"], version)
        group = groups.setdefault(
            key, {"key": key, "score": chunk["score"], "provisions": [], "found": []}
        )
        group["provisions"].append(chunk["provision_id"])
        group["found"] += [
            (name.partition("_")[0], *found) for name, found in chunk["found_by"].items()
        ]
    for group in groups.values():
        for kind in ("vector", "text"):
            own = [(rank, score) for name, rank, score in group["found"] if name == kind]
            scores = [score for _, score in own if score is not None]
            group[f"{kind}_rank"] = min((rank for rank, _ in own), default=None)
            group[f"{kind}_score"] = max(scores, default=None)
    return sorted(groups.values(), key=lambda group: (-group["score"], *group["key"]))


def _citable(section: Section) -> list[Provision]:
    """Return the provisions that may be cited, without those below one that may not."""
    closed: set[str] = set()
    kept = []
    for provision in section.provisions:
        if provision.status not in rules.CITABLE or provision.parent_id in closed:
            closed.add(provision.provision_id)
        else:
            kept.append(provision)
    return kept


def _make_hit(group: dict, section: Section, acts: dict[str, Act], provisions: list[str]) -> dict:
    """Describe a section that search found."""
    names = ("score", "vector_score", "vector_rank", "text_score", "text_rank")
    return SearchHit(
        **_section_fields(section, acts),
        status=section.status,
        provision_ids=provisions,
        **{name: group[name] for name in names},
    )


def _section_fields(section: Section, acts: dict[str, Act]) -> dict:
    """Return the fields that name a section, its law and the dates it covers."""
    return {
        "act_id": section.act_id,
        "law": acts_short(acts, section.act_id),
        "section_id": section.section_id,
        "number": section.number,
        "title": section.title,
        "version": section.version,
        "in_force_from": section.effective_from,
        "in_force_to": section.effective_to,
    }


async def _search_lane(
    db: AsyncDatabase,
    settings: Settings,
    pipelines: dict[str, list[dict]],
    acts: dict[str, Act],
    decision: RuleDecision,
) -> tuple[list[SearchHit], str]:
    """Search one lane and check every result again against the date rules."""
    chunks, fusion = await store.run_search(db, pipelines, settings.mongodb_timeout_ms)
    groups = group_chunks(chunks)[: settings.search_top * 2]
    sections = await store.read_sections(db, [group["key"][0] for group in groups])
    stored = {(section.section_id, section.version): section for section in sections}
    hits = []
    for group in groups:
        section = stored.get(group["key"])
        if section is None or not rules.section_applies(section, decision):
            continue
        allowed = {provision.provision_id for provision in _citable(section)}
        found = [name for name in group["provisions"] if name in allowed]
        if found:
            hits.append(_make_hit(group, section, acts, found))
    return hits[: settings.search_top], fusion


async def search_lanes(
    db: AsyncDatabase,
    settings: Settings,
    search: SearchFilter,
    queries: Sequence[str],
    vectors: Sequence[Sequence[float]],
    acts: dict[str, Act],
    decision: RuleDecision,
) -> tuple[list[SearchHit], str]:
    """Search every lane at the same time and take the results in turns.

    Args:
        db: The application database.
        settings: The application settings.
        search: The filter of the question.
        queries: The queries for full-text search. Empty for vectors only.
        vectors: The queries as vectors. Empty for text only.
        acts: The loaded acts by ID.
        decision: The result of the date rules.

    Returns:
        The hits, the first lane first in each turn, and where the scores were fused.

    Raises:
        PyMongoError: The database failed.
    """
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(
                    _search_lane(
                        db,
                        settings,
                        store.search_pipelines(lane, search, queries, vectors, settings),
                        acts,
                        decision,
                    )
                )
                for lane in search.lanes
            ]
    except ExceptionGroup as errors:
        raise errors.exceptions[0] from None
    found = [task.result() for task in tasks]
    turns = zip_longest(*(hits for hits, _ in found))
    return [hit for hit in chain(*turns) if hit], found[0][1]


def search_strength(hits: Sequence[SearchHit]) -> float | None:
    """Measure how much a search can be trusted, from 0 to 1.

    It is the mean of two values: the best vector score, and the share of the first three
    sections that both vector search and text search found.

    Args:
        hits: The results of search, best first.

    Returns:
        The strength, or None when there is no vector score.
    """
    vector_scores = [hit.vector_score for hit in hits if hit.vector_score is not None]
    if not vector_scores:
        return None
    first = hits[:AGREEMENT_SIZE]
    both = sum(hit.vector_rank is not None and hit.text_rank is not None for hit in first)
    return round((max(vector_scores) + both / len(first)) / 2, 4)


def is_weak(hits: Sequence[SearchHit], threshold: float | None) -> bool:
    """Tell whether a search needs its one wider try.

    Args:
        hits: The results of search, best first.
        threshold: The lowest good strength, or None while it is not set.

    Returns:
        True when nothing was found, or when the strength is known and below the threshold.
    """
    strength = search_strength(hits)
    return not hits or (threshold is not None and strength is not None and strength < threshold)


def _exact_hits(lookups: Sequence[ExactLookup]) -> list[SearchHit]:
    """Turn the named sections that apply into results."""
    hits: dict[tuple[str, int], SearchHit] = {}
    for match in chain(*(lookup.matches for lookup in lookups)):
        key = (match.section_id, match.version)
        if match.applies and key in hits:
            hits[key].provision_ids.append(match.provision_id)
        elif match.applies:
            fields = match.model_dump(exclude={"provision_id", "applies"})
            hits[key] = SearchHit(**fields, provision_ids=[match.provision_id], exact=True)
    return list(hits.values())


def merge_hits(exact: Sequence[SearchHit], found: Sequence[SearchHit], top: int) -> list[SearchHit]:
    """Put the named sections first, drop repeats and number the results.

    Args:
        exact: The sections that the question names.
        found: The results of search, best first.
        top: The most sections to keep.

    Returns:
        The ranked results.
    """
    merged: dict[tuple[str, int], SearchHit] = {}
    for hit in found:
        merged[(hit.section_id, hit.version)] = hit
    named = {}
    for hit in exact:
        same = merged.pop((hit.section_id, hit.version), None)
        ids = list(dict.fromkeys([*hit.provision_ids, *(same.provision_ids if same else [])]))
        named[(hit.section_id, hit.version)] = (same or hit).model_copy(
            update={"exact": True, "provision_ids": ids}
        )
    ranked = [*named.values(), *merged.values()][:top]
    return [hit.model_copy(update={"rank": rank}) for rank, hit in enumerate(ranked, start=1)]


def _link_group(link: SectionLink, act_id: str) -> str:
    """Choose the place of a link in the order of linked provisions."""
    return "procedure" if act_id in PROCEDURE_ACTS else GROUP_OF[link.type]


def choose_linked(
    links: Sequence[SectionLink],
    sources: Sequence[Section],
    targets: Sequence[Section],
    acts: dict[str, Act],
    decision: RuleDecision,
    limit: int,
) -> list[LinkedProvision]:
    """Choose the provisions that are one step away from the results.

    Args:
        links: The links that leave the results.
        sources: The sections of the results, best first.
        targets: The sections at the other end of the links.
        acts: The loaded acts by ID.
        decision: The result of the date rules.
        limit: The most provisions to add.

    Returns:
        Definitions first, then punishments, exceptions and procedure. Inside each group the
        order of the results decides. Law that does not apply is left out.
    """
    place = {
        name: index
        for index, section in enumerate(sources)
        for name in (section.section_id, *(p.provision_id for p in section.provisions))
    }
    known = {section.section_id for section in sources}
    homes: dict[str, Section] = {}
    for section in targets:
        if section.section_id not in known and rules.section_applies(section, decision):
            names = (provision.provision_id for provision in _citable(section))
            homes |= dict.fromkeys((section.section_id, *names), section)
    found = []
    for link in links:
        section = homes.get(link.to_id)
        if section and link.from_id in place:
            group = _link_group(link, section.act_id)
            order = (LINK_GROUPS.index(group), place[link.from_id], link.to_id, link.from_id)
            found.append((order, group, link, section))
    chosen: dict[str, LinkedProvision] = {}
    for _, group, link, section in sorted(found, key=lambda item: item[0]):
        if link.to_id not in chosen and len(chosen) < limit:
            chosen[link.to_id] = LinkedProvision(
                **_section_fields(section, acts),
                group=group,
                type=link.type,
                from_id=link.from_id,
                to_id=link.to_id,
                printed_as=link.subject,
            )
    return list(chosen.values())


def _rule_of(name: str, by_id: dict[str, Provision]) -> str | None:
    """Find the sub-section or definition that holds a provision, or None for the whole."""
    found = None
    while name in by_id:
        if by_id[name].kind in RULE_KINDS:
            found = name
        name = by_id[name].parent_id or ""
    return found


def _is_below(provision: Provision, above: str, by_id: dict[str, Provision]) -> bool:
    """Tell whether a provision is another one or lies below it."""
    name: str | None = provision.provision_id
    while name:
        if name == above:
            return True
        name = by_id[name].parent_id if name in by_id else None
    return False


def cut_section(provisions: Sequence[Provision], matched: Collection[str]) -> list[Provision]:
    """Keep the matched rules of a long section with everything that limits them.

    A sub-section is kept whole, apart from its illustrations. The line above it and the
    provisos, exceptions and explanations of the whole section stay too. When only the section
    itself was named, every sub-section stays.

    Args:
        provisions: The provisions of the section that may be cited.
        matched: The provisions that search found.

    Returns:
        The kept provisions in printed order.
    """
    by_id = {provision.provision_id: provision for provision in provisions}
    top = {_rule_of(name, by_id) for name in matched if name in by_id}
    whole = None in top
    wanted = {name for name in top if name}
    kept = []
    for provision in provisions:
        rule = _rule_of(provision.provision_id, by_id)
        drawing = any(
            by_id[name].kind is ProvisionKind.ILLUSTRATION
            for name in by_id
            if _is_below(provision, name, by_id)
        )
        if drawing:
            keep = provision.provision_id in matched
        elif rule is None:
            first = provision.parent_id is None
            keep = (
                whole
                or first
                or not top
                or provision.kind in SIDE_KINDS
                or _in_side(provision, by_id)
            )
        else:
            keep = rule in wanted or not top
        if keep:
            kept.append(provision)
    return kept


def _in_side(provision: Provision, by_id: dict[str, Provision]) -> bool:
    """Tell whether a provision lies below a proviso, an exception or an explanation."""
    above = by_id.get(provision.parent_id or "")
    while above:
        if above.kind in SIDE_KINDS:
            return True
        above = by_id.get(above.parent_id or "")
    return False


def fit_budget(
    wanted: Sequence[tuple[Section, Collection[str]]], budget: int, longest: int
) -> tuple[list[ContextSection], int]:
    """Choose the law text that fits into the prompt of a model.

    Args:
        wanted: The sections in rank order, each with the provisions that search found.
        budget: The most tokens for all sections together.
        longest: A section with more tokens than this gives only its matched part.

    Returns:
        The sections with the text of their provisions, and how many did not fit.
    """
    context: list[ContextSection] = []
    left = budget
    for section, matched in wanted:
        provisions = _citable(section)
        whole = True
        tokens = sum(estimate_tokens(provision.text) for provision in provisions)
        if tokens > min(longest, left):
            provisions, whole = cut_section(provisions, matched), False
            tokens = sum(estimate_tokens(provision.text) for provision in provisions)
        if tokens > left or not provisions:
            continue
        left -= tokens
        context.append(
            ContextSection(
                section_id=section.section_id,
                version=section.version,
                whole=whole,
                tokens=tokens,
                provisions=[
                    ContextProvision(provision_id=p.provision_id, label=p.label, text=p.text)
                    for p in provisions
                ],
            )
        )
    return context, len(wanted) - len(context)


@contextmanager
def _timed(timings: dict[str, int], name: str) -> Iterator[None]:
    """Record how many milliseconds a step took."""
    started = time.monotonic()
    try:
        yield
    finally:
        timings[name] = round((time.monotonic() - started) * 1000)


async def search_law(
    db: AsyncDatabase,
    embed: Embed | None,
    settings: Settings,
    mode: SearchMode,
    decision: RuleDecision,
    citations: Sequence[Citation],
    queries: Sequence[str],
    method: SearchMethod = SearchMethod.HYBRID,
) -> SearchResult:
    """Find the law for one question: named sections, search, one wider try, links and budget.

    Args:
        db: The application database.
        embed: Sends texts to the embedding service, or None for text search only.
        settings: The application settings.
        mode: What the user asks about.
        decision: The result of the date rules.
        citations: The sections that the question names.
        queries: The search queries. One that fails query_problems is not used at all.
        method: hybrid, or one search method alone for a comparison.

    Returns:
        The ranked sections with their scores, the linked provisions, the text that fits into
        the budget, and what the caller must know about the search.

    Raises:
        PyMongoError: The database failed.
    """
    timings: dict[str, int] = {}
    safe, rejected = [], []
    for query in queries[: settings.search_max_queries]:
        problems = query_problems(query)
        if problems:
            rejected.append(problems)
        elif query.strip():
            safe.append(query)
    with _timed(timings, "exact"):
        acts = {act.act_id: act for act in await store.list_acts(db)}
        lookups = [await look_up(db, acts, citation, decision) for citation in citations]
    with _timed(timings, "embed"):
        needs_vectors = method is not SearchMethod.TEXT
        asked = embed if needs_vectors else None
        vectors = await embed_queries(asked, safe, settings.query_embed_seconds)
    texts = safe if method is not SearchMethod.VECTOR else []
    search = rules.build_filter(mode, decision)
    hits: list[SearchHit] = []
    weak = retried = False
    fusion = None
    if safe:
        with _timed(timings, "search"):
            found = (texts, vectors or [], acts, decision)
            hits, fusion = await search_lanes(db, settings, search, *found)
            weak = is_weak(hits, settings.weak_search_strength)
            wider = rules.build_filter(mode, decision, wide=True)
            if weak and wider != search:
                search, retried = wider, True
                hits, fusion = await search_lanes(db, settings, search, *found)
                weak = is_weak(hits, settings.weak_search_strength)
    results = merge_hits(_exact_hits(lookups), hits, settings.search_top)
    with _timed(timings, "linked"):
        forced = await _read_forced(db, decision)
        sections = await _read_hits(db, results)
        linked, targets = await _read_linked(db, settings, sections, acts, decision)
    with _timed(timings, "budget"):
        wanted = [*forced, *_with_matches(results, linked, sections, targets)]
        context, left_out = fit_budget(
            wanted, settings.retrieval_token_budget, settings.section_max_tokens
        )
    used = {item.act_id for item in (*results, *linked)}
    shown = [act for act_id, act in acts.items() if act_id in used]
    warnings = rules.decision_warnings(decision, shown, settings.rules_reviewed_by)
    loaded = {p.provision_id for section, _ in forced for p in section.provisions}
    loaded |= {section.section_id for section, _ in forced}
    warnings += [
        f"{name} must be considered here, but it is not loaded or does not apply."
        for name in decision.forced
        if name not in loaded
    ]
    text_only = bool(safe) and needs_vectors and vectors is None
    log.info(
        "law_search_done",
        mode=mode.value,
        method=method.value,
        results=len(results),
        linked=len(linked),
        left_out=left_out,
        text_only=text_only,
        retried=retried,
        weak=weak,
        rejected_queries=len(rejected),
        timings_ms=timings,
    )
    return SearchResult(
        filter=search,
        exact=lookups,
        ask_which_act=any(lookup.ask_which_act for lookup in lookups),
        results=results,
        linked=linked,
        context=context,
        left_out=left_out,
        text_only=text_only,
        weak=weak,
        retried=retried,
        strength=search_strength(hits),
        fusion=fusion,
        rejected_queries=rejected,
        warnings=warnings,
        timings_ms=timings,
    )


async def _read_forced(
    db: AsyncDatabase, decision: RuleDecision
) -> list[tuple[Section, list[str]]]:
    """Read the sections that a rule forces into the results and that apply."""
    sections = await store.read_sections(db, decision.forced)
    return [(s, decision.forced) for s in sections if rules.section_applies(s, decision)]


async def _read_hits(db: AsyncDatabase, results: Sequence[SearchHit]) -> list[Section]:
    """Read the sections of the results in rank order."""
    found = await store.read_sections(db, [hit.section_id for hit in results])
    stored = {(section.section_id, section.version): section for section in found}
    keys = [(hit.section_id, hit.version) for hit in results]
    return [stored[key] for key in keys if key in stored]


async def _read_linked(
    db: AsyncDatabase,
    settings: Settings,
    sections: Sequence[Section],
    acts: dict[str, Act],
    decision: RuleDecision,
) -> tuple[list[LinkedProvision], list[Section]]:
    """Follow the links of the results by one step."""
    names = {p.provision_id for section in sections for p in _citable(section)}
    links = await store.read_links(db, names | {section.section_id for section in sections})
    targets = await store.read_sections(db, {link.to_id for link in links})
    chosen = choose_linked(links, sections, targets, acts, decision, settings.linked_limit)
    return chosen, targets


def _with_matches(
    results: Sequence[SearchHit],
    linked: Sequence[LinkedProvision],
    sections: Sequence[Section],
    targets: Sequence[Section],
) -> list[tuple[Section, list[str]]]:
    """Pair every section with the provisions that matter in it, results before links."""
    stored = {(s.section_id, s.version): s for s in (*targets, *sections)}
    matches: dict[tuple[str, int], list[str]] = {}
    for hit in results:
        matches[(hit.section_id, hit.version)] = list(hit.provision_ids)
    for item in linked:
        matches.setdefault((item.section_id, item.version), []).append(item.to_id)
    return [(stored[key], names) for key, names in matches.items() if key in stored]


async def preview_search(
    db: AsyncDatabase, embed: Embed | None, settings: Settings, request: SearchRequest
) -> SearchPreview:
    """Run the rules and the search for one query, without a language model.

    Args:
        db: The application database.
        embed: Sends texts to the embedding service, or None for text search only.
        settings: The application settings.
        request: The query with its mode and dates.

    Returns:
        The rule decision and the whole search result.

    Raises:
        HTTPException: INVALID_REQUEST when the query is too long, a date is wrong, or the query
            holds a name, a number, a date, an amount or a redaction mark.
    """
    started = time.monotonic()
    if len(request.query) > settings.max_question_chars:
        raise app_error(ErrorCode.INVALID_REQUEST, "The query is too long.")
    today = today_in_india()
    offence = rules.read_date(request.offence_date, today)
    proceedings = rules.read_date(request.proceedings_date, today)
    decision = rules.decide(request.mode, offence, proceedings, today)
    citations, words = split_question(request.query)
    problems = query_problems(words)
    if problems:
        raise app_error(
            ErrorCode.INVALID_REQUEST,
            f"Take this out of the query: {', '.join(problems)}. Dates go in their own fields. "
            "Words in the middle of a sentence that start with a capital letter count as names.",
        )
    result = await search_law(db, embed, settings, request.mode, decision, citations, [words])
    total = round((time.monotonic() - started) * 1000)
    fields = {name: getattr(result, name) for name in SearchResult.model_fields}
    fields["timings_ms"] = result.timings_ms | {"total": total}
    return SearchPreview(decision=decision, **fields)
