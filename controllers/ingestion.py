import hashlib
import json
import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from datetime import date
from difflib import SequenceMatcher, get_close_matches
from itertools import pairwise, takewhile
from pathlib import Path

import pdfplumber

from controllers.retrieval import find_citations
from models.section import (
    Act,
    ActReport,
    Citation,
    ContentsEntry,
    LinkSource,
    LinkType,
    Paragraph,
    PrintedLine,
    Provision,
    ProvisionKind,
    ScheduleRow,
    Section,
    SectionBlock,
    SectionLink,
    SectionStatus,
)

WATERMARK_SIZE = 25.0
MARK_SIZE = 7.6
MARK_RATIO = 0.8
LONE_MARK_SIZE = 6.0
WORD_GAP = 0.25
SPACE_GAP = 0.08
CELL_TOLERANCE = 1.2
ROW_WINDOW = 3.0
BASELINE_TOLERANCE = 3.0
NOTE_RULE_WIDTH = (143.0, 145.5)
MIN_PAGE_CHARS = 30
HEADING_NUMBER = re.compile(r"^[\[\s*\"“]*(\d+-?[A-Z]{0,3})(?:\s?\.\s*|\s+(?=[“\"]))")
CONTENTS_NUMBER = re.compile(r"^\[?(\d+-?[A-Z]{0,3})\s?[.,]\s*(.*)$")
CHAPTER_LINE = re.compile(r"^[\[\s*]*(CHAPTER|PART)\s*[IVXLC]+[A-Z]{0,2}\b")
STATE_LINE = re.compile(r"^\W*STATE AMEN\w+\W*$", re.IGNORECASE)
LABEL_START = re.compile(
    r"^[\[*\s\"“]*(?:\(\w{1,5}\)|\d+[A-Z]{0,3}\s?\.\s|Provided\b|Explanations?\b|Exceptions?\b|Illustrations?\b)"
)
ACT_END = re.compile(
    r"^\W*(?:THE\s+(?:FIRST\s+)?SCHEDULE\b|STATEMENT\s+OF\s+OBJECTS\s+AND\s+REASONS\b)"
)
TITLE_END = re.compile(r"\s*[.:]?\s*(?:[—–]+|[.:]\s?-+)\s*")
VIDE = re.compile(r"\[\s*Vide\b.*\]?$", re.IGNORECASE)
PAREN_LABEL = re.compile(r"^\((\d+[A-Z]{0,2}|[a-z]{1,4}|[A-Z]{1,2})\)\s*")
SPECIAL_LABEL = re.compile(
    r"^(?P<word>Provided|Explanations?|Exceptions?|(?:First|Second|Third|Fourth|Fifth|Sixth"
    r"|Seventh|Eighth|Ninth|Tenth) Exception)\b\.?\s*(?P<number>\d+[A-Z]?|[IVX]+\b)?"
)
ORDER_WORDS = tuple("first second third fourth fifth sixth seventh eighth ninth tenth".split())
ILLUSTRATION_HEAD = re.compile(
    r"^Illustrations?\b(?:\s+to\s+(?:sub-section|clause)s?\s*\((?P<rule>\d+|[a-z])\))?"
    r"[\s\].:—–-]*(?:$|[(A-Z])"
)
ROMAN = {
    name: value
    for value, name in enumerate(
        "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(), start=1
    )
}
STATE_NAMES = frozenset(
    {
        "andaman and nicobar islands",
        "andhra pradesh",
        "arunachal pradesh",
        "assam",
        "bihar",
        "chandigarh",
        "chhattisgarh",
        "dadra and nagar haveli",
        "dadra and nagar haveli and daman and diu",
        "daman and diu",
        "delhi",
        "goa",
        "goa daman and diu",
        "gujarat",
        "haryana",
        "himachal pradesh",
        "jammu and kashmir",
        "jammu and kashmir and ladakh",
        "jharkhand",
        "karnataka",
        "kerala",
        "ladakh",
        "lakshadweep",
        "madhya pradesh",
        "maharashtra",
        "manipur",
        "meghalaya",
        "mizoram",
        "nagaland",
        "odisha",
        "orissa",
        "puducherry",
        "pondicherry",
        "punjab",
        "rajasthan",
        "sikkim",
        "tamil nadu",
        "telangana",
        "tripura",
        "uttar pradesh",
        "uttarakhand",
        "uttaranchal",
        "west bengal",
    }
)
PART_TWO = re.compile(r"^II\W+CLASSIFICATION OF OFFENCES AGAINST OTHER LAWS")
COLUMN_NUMBERS = re.compile(r"^\(?1\)?\s+\(?2\)?\s+\(?3\)?\s+\(?4\)?\b")
TABLE_HEAD = re.compile(r"^\s*(?:Section\s+)?Offence\b.*\b(?:Punishment|Cognizable|Bailable)")
ROW_NUMBER = re.compile(r"^[\[\s]*\d+-?[A-Z]{0,3}\b")
SECOND_SCHEDULE = re.compile(r"^\W*THE\s+SECOND\s+SCHEDULE\b")
COGNIZABLE_CELL = re.compile(
    r"^\W*(?:(?:Non-?\s?)?cognizable|Cognizable (?:if|\(only) .*"
    r"|According as .*(?:cognizable|not))\W*$",
    re.IGNORECASE,
)
BAILABLE_CELL = re.compile(
    r"^\W*(?:(?:Non-?\s?)?bailable|According as .*(?:bailable|not))\W*$", re.IGNORECASE
)
COURT_CELL = re.compile(
    r"^\W*(?:Court of Session|Any Magistrate|Magistrate \w{1,2} (?:the )?(?:first|1\s?st)\s?class"
    r"|(?:The )?Court (?:by|in) which .*(?:triable|Magistrate|Chapter [XVI]+))\W*$",
    re.IGNORECASE,
)
HEADING_WORDS = frozenset(
    "section offence punishment cognizable or non noncognizable bailable nonbailable by what "
    "court triable".split()
)
MIN_COLUMN = 20
CELL_END = re.compile(r"[.\]]\s*$")
DITTO = re.compile(r"^\W*Ditto\W*$", re.IGNORECASE)
LINK_PHRASES = (
    (LinkType.PUNISHMENT, re.compile(r"\bpunishable\s+(?:[\w-]+\s+){0,8}under\s+$", re.I)),
    (LinkType.EXCEPTION, re.compile(r"\bsubject\s+to\s+(?:[\w-]+\s+){0,8}$", re.I)),
    (LinkType.DEFINITION, re.compile(r"\b(?:defined\s+in|within\s+the\s+meaning\s+of)\s+$", re.I)),
)
LATER_ACT = re.compile(
    r"[^.;]{0,200}?\bof\s+the\s+(?!said\b)[A-Z][\w ]{0,80}?(?:Act|Code|Sanhita|Adhiniyam)\b"
)
LINK_KINDS = {
    ProvisionKind.PROVISO: LinkType.PROVISO,
    ProvisionKind.EXCEPTION: LinkType.EXCEPTION,
}
PAGE_NUMBER_TOP = 700
SCHEDULE_CODES = {"bnss": "bns", "crpc": "ipc"}
SCHEDULE_TITLE = re.compile(r"^\W*THE FIRST SCHEDULE\W*$")
NOTE_START = re.compile(r"^(\d{1,2})\s?\.\s*(?=\S)")
SHORT_TEXT = 40
LONG_TEXT = 9000
COMMON_WORD = 8
OMITTED_TITLE = re.compile(r"^\W*(?:Repealed|Omitted)\b", re.IGNORECASE)
OMITTED_TEXT = re.compile(r"\b(?:Rep\s?\.|Repealed|Omitted)\s*(?:by|vide)\b", re.IGNORECASE)
PARAGRAPH_END = re.compile(r"(?:[.;:—–\]\-]|[.;,:]\s*(?:and|or))[\"”’'\]*\s]*$")


def read_pages(path: Path, pages: Sequence[int] | None = None) -> Iterator[dict]:
    """Read the characters and ruled lines of each page of a PDF.

    Args:
        path: The PDF file.
        pages: Page numbers to read, counted from 1. All pages when missing.

    Yields:
        One dict for each page with number, width, chars and rules.

    Raises:
        RuntimeError: A page is a picture with no text layer.
    """
    with pdfplumber.open(path) as document:
        for page in document.pages:
            if pages is not None and page.page_number not in pages:
                continue
            if len(page.chars) < MIN_PAGE_CHARS and page.images:
                raise RuntimeError(
                    f"{path.name} page {page.page_number} has no text layer. It is a scan. "
                    "Use a PDF with real text."
                )
            yield {
                "number": page.page_number,
                "width": float(page.width),
                "chars": [
                    {
                        "text": char["text"],
                        "x0": char["x0"],
                        "x1": char["x1"],
                        "top": char["top"],
                        "bottom": char["bottom"],
                        "size": char["size"],
                        "bold": "bold" in char["fontname"].lower(),
                        "upright": char["upright"],
                        "order": order,
                    }
                    for order, char in enumerate(page.chars)
                ],
                "rules": [
                    {name: item[name] for name in ("x0", "x1", "top", "bottom")}
                    for item in [*page.rects, *page.lines]
                ],
            }
            page.close()


def _group_lines(chars: list[dict], tolerance: float = BASELINE_TOLERANCE) -> list[list[dict]]:
    """Group characters that share a baseline."""
    groups: list[list[dict]] = []
    for char in sorted(chars, key=lambda item: item["bottom"]):
        if groups and char["bottom"] - groups[-1][0]["bottom"] <= tolerance:
            groups[-1].append(char)
        else:
            groups.append([char])
    return groups


def _line_text(chars: list[dict]) -> str:
    """Join the characters of one line.

    Some tables have a second layer of spaces over the words, so a printed space counts only
    when it was written between the two characters or stands in a visible gap. A gap left by a
    footnote mark gets a space.
    """
    visible = sorted((c for c in chars if not c["text"].isspace()), key=lambda c: c["x0"])
    spaces = [c for c in chars if c["text"].isspace()]
    orders = sorted(c["order"] for c in spaces)
    places = sorted(c["x0"] for c in spaces)
    parts: list[str] = []
    for position, char in enumerate(visible):
        if position and _has_space(visible[position - 1], char, orders, places):
            parts.append(" ")
        parts.append(char["text"])
    return "".join(parts).replace("\u00ad", "").strip()


def _has_space(left: dict, right: dict, orders: list[int], places: list[float]) -> bool:
    """Tell whether two characters are separate words."""
    written = bisect_left(orders, left["order"])
    if written < len(orders) and orders[written] < right["order"] <= left["order"] + 4:
        return True
    gap = right["x0"] - left["x1"]
    if gap < SPACE_GAP * left["size"]:
        return False
    first = bisect_left(places, left["x1"] - 1)
    if first < len(places) and places[first] <= right["x0"]:
        return True
    words = left["text"][-1] not in "[(“‘—–-" and right["text"][0] not in ".,;:)]”’"
    return gap > WORD_GAP * left["size"] and words


def _build_line(chars: list[dict], page: int) -> PrintedLine | None:
    """Turn the characters of one baseline into a line."""
    visible = sorted((c for c in chars if not c["text"].isspace()), key=lambda item: item["x0"])
    if not visible:
        return None
    letters = [c for c in visible if c["text"].isalnum()] or visible
    return PrintedLine(
        text=_line_text(chars),
        page=page,
        x0=visible[0]["x0"],
        x1=visible[-1]["x1"],
        top=min(c["top"] for c in visible),
        bottom=max(c["bottom"] for c in visible),
        size=Counter(round(c["size"], 1) for c in visible).most_common(1)[0][0],
        bold=letters[0]["bold"],
    )


def _note_start(rules: list[dict], width: float) -> float | None:
    """Find the short rule that Word prints above the footnotes."""
    low, high = NOTE_RULE_WIDTH
    tops = [
        rule["top"]
        for rule in rules
        if low <= rule["x1"] - rule["x0"] <= high
        and rule["bottom"] - rule["top"] < 2
        and rule["x0"] < width / 4
    ]
    return max(tops) if tops else None


def split_chars(page: dict) -> tuple[list[dict], list[dict]]:
    """Drop the watermark and separate the body of a page from its footnotes."""
    chars = [c for c in page["chars"] if c["upright"] and c["size"] < WATERMARK_SIZE]
    limit = _note_start(page["rules"], page["width"])
    if limit is None:
        return chars, []
    return [c for c in chars if c["top"] <= limit], [c for c in chars if c["top"] > limit]


def split_marks(chars: list[dict]) -> tuple[list[list[dict]], list[dict]]:
    """Group characters into lines and take out the raised footnote numbers.

    A digit is a footnote mark only when it is clearly smaller than the line it belongs to.
    Raised letters, as in 6th, stay in the line.

    Args:
        chars: The body characters of a page.

    Returns:
        The characters of each line, and the footnote marks.
    """
    marks: list[dict] = []
    lines: list[list[dict]] = []
    raised: list[list[dict]] = []
    for group in _group_lines(chars):
        visible = [c for c in group if not c["text"].isspace()]
        if not visible:
            continue
        size = Counter(round(c["size"], 1) for c in visible).most_common(1)[0][0]
        small = [
            c
            for c in visible
            if c["text"].isdigit() and c["size"] < size * MARK_RATIO and c["size"] <= MARK_SIZE
        ]
        marks += small
        rest = [c for c in group if c not in small] if small else group
        (raised if size <= MARK_SIZE else lines).append(rest)
    for group in raised:
        line = _line_below(group, lines)
        text = "".join(c["text"] for c in group).strip()
        if line is None and text.isdigit() and max(c["size"] for c in group) < LONE_MARK_SIZE:
            marks += [c for c in group if c["text"].isdigit()]
            continue
        if line is None:
            lines.append(group)
            continue
        marks += [c for c in group if c["text"].isdigit()]
        base = max(c["bottom"] for c in line)
        line += [{**c, "bottom": base} for c in group if not c["text"].isdigit()]
    return sorted(lines, key=lambda group: max(c["bottom"] for c in group)), marks


def _line_below(group: list[dict], lines: list[list[dict]]) -> list[dict] | None:
    """Find the larger line that a raised group of characters belongs to."""
    low = max(c["bottom"] for c in group)
    size = max(c["size"] for c in group)
    for line in lines:
        top, bottom = min(c["top"] for c in line), max(c["bottom"] for c in line)
        biggest = max(c["size"] for c in line if not c["text"].isspace())
        if top - 4 <= low < bottom - 1 and size < biggest * MARK_RATIO:
            return line
    return None


def page_lines(page: dict) -> tuple[list[PrintedLine], list[PrintedLine]]:
    """Split one page into body lines and footnote lines.

    The watermark, the page number and the small footnote marks are left out.

    Args:
        page: A page from read_pages.

    Returns:
        The body lines and the footnote lines, both from top to bottom.
    """
    body_chars, note_chars = split_chars(page)
    groups, body_marks = split_marks(body_chars)
    number = page["number"]
    body = [line for group in groups if (line := _build_line(group, number))]
    notes = [line for group in _group_lines(note_chars) if (line := _build_line(group, number))]
    body = _without_page_number(body, page)
    notes = _without_page_number(notes, page)
    _mark_position(body, page["width"])
    _attach_marks(body, body_marks)
    return body, notes


def _attach_marks(lines: list[PrintedLine], marks: list[dict]) -> None:
    """Record the small footnote numbers on the line they are printed in."""
    previous = None
    for char in sorted(marks, key=lambda item: (round(item["bottom"]), item["x0"])):
        middle = (char["top"] + char["bottom"]) / 2
        line = next((x for x in lines if x.top - 4 <= middle <= x.bottom), None)
        if line is None:
            continue
        joined = previous and previous[0] is line and 0 <= char["x0"] - previous[1] < 0.6
        if joined:
            line.marks[-1] += char["text"]
        else:
            line.marks.append(char["text"])
        previous = (line, char["x1"])


def _without_page_number(lines: list[PrintedLine], page: dict) -> list[PrintedLine]:
    """Drop a last line that only holds the page number."""
    if lines and re.fullmatch(r"\d{1,3}", lines[-1].text) and lines[-1].x0 > page["width"] / 3:
        return lines[:-1]
    return lines


def _mark_position(lines: list[PrintedLine], width: float) -> None:
    """Mark lines that reach the right margin and lines that are centred."""
    if not lines:
        return
    edges = sorted(line.x1 for line in lines)
    right = edges[int(len(edges) * 0.9)] if len(edges) > 5 else width * 0.88
    right = max(right, width * 0.8)
    left = min(line.x0 for line in lines)
    for line in lines:
        line.full = line.x1 >= right - 10
        middle = (line.x0 + line.x1) / 2
        line.centred = line.x0 > left + 40 and abs(middle - (left + right) / 2) < 15


def join_lines(lines: Sequence[PrintedLine]) -> list[Paragraph]:
    """Join wrapped lines into paragraphs, also across pages.

    A line continues the paragraph when the line before it reaches the right margin and does
    not end a clause, or when its position shows no new indent.

    Args:
        lines: Body lines in reading order.

    Returns:
        The paragraphs with their text exactly as printed.
    """
    paragraphs: list[Paragraph] = []
    previous: PrintedLine | None = None
    first_x0 = 0.0
    for line in lines:
        if previous is not None and _continues(previous, line, first_x0):
            current = paragraphs[-1]
            current.text = _join(current.text, line.text)
            current.page_end = line.page
        else:
            paragraphs.append(
                Paragraph(
                    text=line.text,
                    page=line.page,
                    page_end=line.page,
                    size=line.size,
                    bold=line.bold,
                    centred=line.centred,
                )
            )
            first_x0 = line.x0
        previous = line
    return paragraphs


def _continues(previous: PrintedLine, line: PrintedLine, first_x0: float) -> bool:
    """Decide whether a line belongs to the paragraph of the line before it."""
    if line.centred and previous.centred:
        return False
    if not previous.full:
        broken = re.search(r"[A-Za-z]$", previous.text) and line.x0 <= previous.x0 + 5
        return bool(broken) and not LABEL_START.match(line.text) and not line.bold
    ended = PARAGRAPH_END.search(previous.text) is not None
    listed = LABEL_START.match(line.text) and previous.text.endswith(",")
    if not ended and not (listed and line.x0 > first_x0 - 5):
        return True
    if LABEL_START.match(line.text):
        return False
    return line.x0 <= first_x0 - 5 and line.page == previous.page or line.text[:1].islower()


def _join(text: str, addition: str) -> str:
    """Join two pieces of a paragraph. A word split at a hyphen is closed up."""
    if re.search(r"\w-$", text) and re.match(r"\w", addition):
        return text + addition
    return f"{text} {addition}"


def section_number(printed: str) -> str:
    """Write a printed number such as 105-I in one form, 105I."""
    return printed.replace("-", "")


def _letters(text: str) -> str:
    """Keep only the letters and digits of a title."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _same_title(first: str, second: str) -> float:
    """Compare two titles by their letters only."""
    left, right = _letters(first), _letters(second)
    return SequenceMatcher(None, left, right[: len(left)], autojunk=False).ratio()


def read_contents(lines: Sequence[PrintedLine]) -> tuple[list[ContentsEntry], int]:
    """Read the arrangement of sections printed before the act.

    Args:
        lines: All body lines of the act.

    Returns:
        The printed numbers with their titles, and the position of the first line of the act.

    Raises:
        RuntimeError: The act has no contents pages.
    """
    start = next((i for i, x in enumerate(lines) if "ARRANGEMENT OF" in x.text.upper()), None)
    if start is None:
        raise RuntimeError("No arrangement of sections was found.")
    entries: list[ContentsEntry] = []
    for position in range(start + 1, len(lines)):
        text = lines[position].text
        match = CONTENTS_NUMBER.match(text)
        if match:
            number = section_number(match[1])
            if entries and number == entries[0].number:
                return entries, position
            entries.append(ContentsEntry(number=number, title=match[2]))
        elif entries and _is_title_rest(text):
            entries[-1].title = _join(entries[-1].title, text)
    raise RuntimeError("The end of the arrangement of sections was not found.")


def _is_title_rest(text: str) -> bool:
    """Tell whether a contents line continues the title above it."""
    return not (text.isupper() or CHAPTER_LINE.match(text) or text == "SECTIONS")


def find_headings(
    lines: Sequence[PrintedLine], entries: Sequence[ContentsEntry]
) -> dict[str, int]:
    """Find the line where each section of the contents list starts.

    Titles are matched first. A section whose title differs, such as an omitted one, is then
    looked for by number between its two neighbours.

    Args:
        lines: The body lines of the act, without the contents pages and schedules.
        entries: The contents list.

    Returns:
        The line position for each number that was found.
    """
    candidates: dict[str, list[int]] = {}
    for position, line in enumerate(lines):
        match = HEADING_NUMBER.match(line.text)
        if match:
            candidates.setdefault(section_number(match[1]), []).append(position)
    found: dict[str, int] = {}
    last = -1
    for entry in entries:
        for position in candidates.get(entry.number, []):
            if position > last and _title_matches(lines, position, entry.title):
                found[entry.number] = last = position
                break
    order = [entry.number for entry in entries]
    for index, number in enumerate(order):
        if number in found:
            continue
        before = max((found[n] for n in order[:index] if n in found), default=-1)
        after = min((found[n] for n in order[index + 1 :] if n in found), default=len(lines))
        inside = [p for p in candidates.get(number, []) if before < p < after]
        plain = [p for p in inside if not _in_state_block(lines, p, before)]
        gone = [p for p in inside if _says_omitted(lines, p)]
        if plain or gone:
            found[number] = (plain or gone)[0]
    return found


def _title_matches(lines: Sequence[PrintedLine], position: int, title: str) -> bool:
    """Compare a printed heading with the title in the contents list."""
    heading = " ".join(line.text for line in lines[position : position + 3])
    printed = HEADING_NUMBER.sub("", heading)
    short = re.split(r"[—–]", title)[0]
    if OMITTED_TITLE.match(short) or not re.search(r"\w{3}", short):
        return False
    return _same_title(short, printed) >= 0.6


def _says_omitted(lines: Sequence[PrintedLine], position: int) -> bool:
    """Tell whether a printed heading says that the section was removed."""
    heading = " ".join(line.text for line in lines[position : position + 5])
    return OMITTED_TEXT.search(heading) is not None


def _in_state_block(lines: Sequence[PrintedLine], position: int, start: int) -> bool:
    """Tell whether a state amendment heading stands between two positions."""
    return any(STATE_LINE.match(line.text) for line in lines[max(start, 0) : position])


def split_sections(
    lines: Sequence[PrintedLine], start: int, entries: Sequence[ContentsEntry]
) -> tuple[list[SectionBlock], int]:
    """Cut the act into one block for each section.

    Chapter names and group headings go to the chapter of the section that follows them.
    State amendments are kept apart from the text of the central act.

    Args:
        lines: All body lines of the act.
        start: The position of the first line of section 1.
        entries: The contents list.

    Returns:
        The blocks in printed order, and the position after the last section.
    """
    end = next(
        (i for i in range(start, len(lines)) if ACT_END.match(lines[i].text)), len(lines)
    )
    found = {n: start + p for n, p in find_headings(lines[start:end], entries).items()}
    order = [entry for entry in entries if entry.number in found]
    chapter = _chapter_before(lines, start)
    group = ""
    blocks = []
    for index, entry in enumerate(order):
        stop = found[order[index + 1].number] if index + 1 < len(order) else end
        content = list(lines[found[entry.number] : stop])
        content, headings = _cut_headings(content)
        state_at = _state_start(content)
        blocks.append(
            SectionBlock(
                number=entry.number,
                contents_title=entry.title,
                chapter=": ".join(part for part in (chapter, group) if part),
                lines=content[:state_at],
                state_lines=content[state_at:],
            )
        )
        chapter, group = _next_heading(chapter, group, headings)
    return blocks, end


def _chapter_before(lines: Sequence[PrintedLine], start: int) -> str:
    """Read the chapter heading printed above section 1."""
    for position in range(start - 1, max(start - 12, -1), -1):
        if CHAPTER_LINE.match(lines[position].text):
            names = [line.text for line in lines[position:start]]
            return " ".join(takewhile(str.isupper, names))
    return ""


def _cut_headings(lines: list[PrintedLine]) -> tuple[list[PrintedLine], list[PrintedLine]]:
    """Take the headings of the next section off the end of a block."""
    chapters = [i for i, line in enumerate(lines) if i and CHAPTER_LINE.match(line.text)]
    if chapters and all(_is_heading(line) for line in lines[chapters[-1] + 1 :]):
        cut = chapters[-1]
    else:
        cut = len(lines)
    while cut > 1 and _is_heading(lines[cut - 1]):
        cut -= 1
    return lines[:cut], lines[cut:]


def _is_heading(line: PrintedLine) -> bool:
    """Tell whether a line at the end of a block is a heading and not law text."""
    text = line.text
    if CHAPTER_LINE.match(text):
        return True
    if re.match(r"^\W*Illustrations?\b", text) or not re.search(r"[A-Za-z]{3}", text):
        return False
    if re.match(r"^\([A-Z]\)\s+[A-Z]", text) and not line.full and text[-1].isalpha():
        return True
    if LABEL_START.match(text) or text.startswith("[Vide"):
        return False
    if line.centred or (text.isupper() and not line.full):
        return True
    return not line.full and text[0].isupper() and re.search(r"[A-Za-z]$", text) is not None


def _next_heading(chapter: str, group: str, headings: list[PrintedLine]) -> tuple[str, str]:
    """Work out the chapter and the group heading for the next section."""
    if not headings:
        return chapter, group
    chapters = [i for i, line in enumerate(headings) if CHAPTER_LINE.match(line.text)]
    if not chapters:
        return chapter, " ".join(line.text for line in headings)
    rest = headings[chapters[-1] :]
    names = [rest[0].text]
    others = []
    for line in rest[1:]:
        (names if line.text.isupper() and not others else others).append(line.text)
    return " ".join(names), " ".join(others)


def _state_start(lines: Sequence[PrintedLine]) -> int:
    """Find where state amendments begin inside a block."""
    for position, line in enumerate(lines):
        if STATE_LINE.match(line.text) or (position and state_name(line)):
            return position
    return len(lines)


def state_name(line: PrintedLine) -> str | None:
    """Return the state when a line is only the name of a state."""
    if not line.bold or line.full or len(line.text) > 80:
        return None
    name = re.sub(r"[^a-z ]", "", line.text.lower().replace("&", "and")).strip()
    bare = re.sub(r"\buts?\b|\bunion territory of\b", "", name)
    bare = re.sub(r"\s+", " ", bare).strip()
    if get_close_matches(bare, STATE_NAMES, n=1, cutoff=0.92):
        return get_close_matches(bare, STATE_NAMES, n=1, cutoff=0.92)[0]
    return None


def state_blocks(lines: Sequence[PrintedLine]) -> list[tuple[str, list[PrintedLine]]]:
    """Split the state amendments of one section by state."""
    blocks: list[tuple[str, list[PrintedLine]]] = []
    for line in lines:
        if STATE_LINE.match(line.text):
            continue
        name = state_name(line)
        if name:
            blocks.append((name, []))
        elif blocks:
            blocks[-1][1].append(line)
        else:
            blocks.append(("unknown", [line]))
    return blocks


def gujarat_provisions(section_id: str, lines: Sequence[PrintedLine]) -> list[Provision]:
    """Build one provision for each Gujarat amendment of a section.

    The start date is not printed, so each one waits for a person to confirm it.

    Args:
        section_id: The section the amendments change.
        lines: The state amendment lines of the section.

    Returns:
        Provisions with state GJ and status pending_check.
    """
    texts: list[list[str]] = []
    for name, content in state_blocks(lines):
        if name != "gujarat":
            continue
        texts.append([])
        for paragraph in join_lines(content):
            texts[-1].append(paragraph.text)
            if VIDE.search(paragraph.text):
                texts.append([])
    return [
        Provision(
            provision_id=f"{section_id}-gj-{index}",
            label="Gujarat",
            kind=ProvisionKind.AMENDMENT,
            parent_id=section_id,
            text="\n".join(parts),
            status=SectionStatus.PENDING_CHECK,
            state="GJ",
        )
        for index, parts in enumerate((parts for parts in texts if parts), start=1)
    ]


def cut_title(text: str, contents_title: str) -> tuple[str, str]:
    """Separate the printed title of a section from its text.

    Args:
        text: The first paragraph, starting with the section number.
        contents_title: The title in the contents list, used to choose the right dash.

    Returns:
        The printed title and the rest of the paragraph.
    """
    body = HEADING_NUMBER.sub("", text, count=1)
    wanted = re.split(r"[—–]", contents_title)[0]
    best = (0.0, contents_title.rstrip(". "), body)
    for match in TITLE_END.finditer(body[:600]):
        title = body[: match.start()].strip()
        if not title:
            continue
        score = _same_title(title, wanted) if len(title) <= len(wanted) * 2 + 40 else 0.0
        if score > best[0]:
            best = (score, title, body[match.end() :].strip())
    return best[1], best[2]


def label_value(label: str) -> list[tuple[str, tuple[int, str]]]:
    """List the ways to read a label, such as (i) as a letter or as a roman number."""
    values = []
    match = re.fullmatch(r"(\d+)([A-Z]{0,2})", label)
    if match:
        return [("digit", (int(match[1]), match[2]))]
    if label.lower() in ROMAN:
        values.append(("roman" if label.islower() else "ROMAN", (ROMAN[label.lower()], "")))
    if re.fullmatch(r"[a-z]{1,2}", label):
        values.append(("alpha", (ord(label[0]) - 96, label[1:])))
    if re.fullmatch(r"[A-Z]{1,2}", label):
        values.append(("ALPHA", (ord(label[0]) - 64, label[1:])))
    return values


def build_provisions(
    section_id: str, paragraphs: Sequence[Paragraph], definitions: bool = False
) -> list[Provision]:
    """Turn the paragraphs of a section into a tree of provisions.

    Every paragraph goes to exactly one provision, so the texts joined in order give the
    section text back. Labels are read with plain rules and the order of the labels before them.

    Args:
        section_id: The ID of the section.
        paragraphs: The paragraphs of the section without its number and title.
        definitions: True when the section holds definitions.

    Returns:
        The provisions in printed order, each with the ID of its parent.
    """
    tree = {"nodes": [], "lists": [], "anchor": None, "drawing": None, "definitions": definitions}
    readers = (_read_illustration, _read_special, _read_label, _read_definition, _read_plain)
    for paragraph in paragraphs:
        plain = paragraph.text.lstrip('[*"“ ')
        for reader in readers:
            if reader(tree, paragraph, plain):
                break
    _settle_loose_nodes(tree["nodes"])
    return _name_nodes(section_id, tree["nodes"])


def _add_node(
    tree: dict, parent: int | None, tag: str, label: str, kind: ProvisionKind, text: str
) -> int:
    """Add a node to the tree and return its position."""
    tree["nodes"].append(
        {"parent": parent, "tag": tag, "label": label, "kind": kind, "text": text}
    )
    return len(tree["nodes"]) - 1


def _read_illustration(tree: dict, paragraph: Paragraph, plain: str) -> bool:
    """Read a heading of illustrations, or a paragraph that belongs to one."""
    nodes = tree["nodes"]
    heading = ILLUSTRATION_HEAD.match(plain)
    if heading:
        parent = _node_with_tag(nodes, heading["rule"]) if heading["rule"] else _last_rule(tree)
        kind = ProvisionKind.ILLUSTRATION
        head = _add_node(tree, parent, "ill", "Illustration", kind, paragraph.text)
        tree["drawing"] = {"head": head, "last": 0, "size": paragraph.size}
        return True
    drawing = tree["drawing"]
    if drawing is None:
        return False
    label = PAREN_LABEL.match(plain)
    bigger = paragraph.size > drawing["size"] + 1
    if bigger or SPECIAL_LABEL.match(plain) or (label and _leaves_drawing(tree, label[1])):
        tree["drawing"] = None
        return False
    if label is None:
        nodes[-1]["text"] = f"{nodes[-1]['text']}\n{paragraph.text}"
        return True
    letters = [value[0] for style, value in label_value(label[1]) if style.lower() == "alpha"]
    drawing["last"] = letters[0] if letters else drawing["last"] + 1
    name = f"Illustration ({label[1]})"
    kind = ProvisionKind.ILLUSTRATION
    _add_node(tree, drawing["head"], label[1].lower(), name, kind, paragraph.text)
    return True


def _leaves_drawing(tree: dict, label: str) -> bool:
    """Tell whether a label goes on with the rule and not with its illustrations."""
    values = label_value(label)
    if any(style == "digit" for style, _ in values):
        return True
    last = tree["drawing"]["last"]
    if any(style.lower() == "alpha" and value[0] == last + 1 for style, value in values):
        return False
    return any(
        item["style"] == style and value[0] == item["last"][0] + 1
        for item in tree["lists"]
        for style, value in values
    )


def _node_with_tag(nodes: Sequence[dict], tag: str) -> int | None:
    """Find the sub-section with this number."""
    return next(
        (i for i, node in enumerate(nodes) if node["tag"] == tag and node["parent"] is None), None
    )


def _last_rule(tree: dict) -> int | None:
    """Find the explanation, exception or sub-section that an illustration explains."""
    nodes = tree["nodes"]
    if nodes and nodes[-1]["kind"] in (ProvisionKind.EXCEPTION, ProvisionKind.EXPLANATION):
        return len(nodes) - 1
    return tree["anchor"]


def _read_special(tree: dict, paragraph: Paragraph, plain: str) -> bool:
    """Read a proviso, an explanation or an exception."""
    match = SPECIAL_LABEL.match(plain)
    if match is None:
        return False
    word = match["word"].lower()
    number = match["number"] or ""
    if word.startswith("provided"):
        tag, kind = "prv", ProvisionKind.PROVISO
    elif word.startswith("expl"):
        tag, kind = "exp", ProvisionKind.EXPLANATION
    else:
        tag, kind = "exc", ProvisionKind.EXCEPTION
        order = word.split()[0]
        number = str(ORDER_WORDS.index(order) + 1) if order in ORDER_WORDS else number
    label = f"{kind.value.capitalize()} {number}".strip()
    tag = f"{tag}-{number.lower()}" if number else tag
    _add_node(tree, tree["anchor"], tag, label, kind, paragraph.text)
    tree["lists"] = [
        item
        for item in tree["lists"]
        if item["style"] == "digit" or item["owner"] == tree["anchor"]
    ]
    return True


def _read_label(tree: dict, paragraph: Paragraph, plain: str) -> bool:
    """Read a sub-section, a clause or a numbered definition."""
    match = PAREN_LABEL.match(plain)
    place = _place_label(tree, match[1]) if match else None
    if place is None:
        return False
    parent, style = place
    top = parent is None
    kind = ProvisionKind.SUBSECTION if top and style == "digit" else ProvisionKind.CLAUSE
    if tree["definitions"] and top:
        kind = ProvisionKind.DEFINITION
    tag = match[1].lower()
    position = _add_node(tree, parent, tag, f"({match[1]})", kind, paragraph.text)
    if kind is not ProvisionKind.CLAUSE:
        tree["anchor"] = position
    inner = PAREN_LABEL.match(plain[match.end() :].lstrip('[*"“ '))
    first = _first_value(label_value(inner[1])) if inner else None
    if first:
        tree["lists"].append({"owner": position, "style": first[0], "last": first[1]})
    return True


def _first_value(values: list[tuple[str, tuple[int, str]]]) -> tuple[str, tuple[int, str]] | None:
    """Return the reading of a label that starts a new list."""
    return next((item for item in values if item[1] == (1, "")), None)


def _place_label(tree: dict, label: str) -> tuple[int | None, str] | None:
    """Decide which list a label belongs to.

    The next label of an open list comes first, then a new list, then a later label of an open
    list, which happens when labels were omitted by an amendment.

    Args:
        tree: The tree so far. Its open lists are updated.
        label: The label without brackets.

    Returns:
        The parent node and the style of the list, or None when the label has no meaning.
    """
    values = label_value(label)
    if not values:
        return None
    follower = _continue_list(tree["lists"], values, exact=True)
    if follower:
        return follower
    first = _first_value(values)
    later = None if first else _continue_list(tree["lists"], values, exact=False)
    if later:
        return later
    style, value = first or values[-1]
    owner = len(tree["nodes"]) - 1 if tree["nodes"] else None
    if owner is not None and tree["nodes"][owner]["tag"] == "main":
        owner = None
    tree["lists"].append({"owner": owner, "style": style, "last": value})
    return owner, style


def _continue_list(
    lists: list[dict], values: list[tuple[str, tuple[int, str]]], exact: bool
) -> tuple[int | None, str] | None:
    """Find the innermost open list that a label continues, and close the lists inside it."""
    for depth in range(len(lists) - 1, -1, -1):
        item = lists[depth]
        number, suffix = item["last"]
        for style, value in values:
            follows = value == (number + 1, "") or (value[0] == number and value[1] > suffix)
            if item["style"] == style and (follows if exact else value > item["last"]):
                del lists[depth + 1 :]
                item["last"] = value
                return item["owner"], style
    return None


def _read_definition(tree: dict, paragraph: Paragraph, plain: str) -> bool:
    """Read a definition that has no number and starts with the defined word in quotes."""
    if not tree["definitions"] or not re.match(r'^[\[\s]*["“]', paragraph.text):
        return False
    kind = ProvisionKind.DEFINITION
    tree["anchor"] = _add_node(tree, None, "def", "", kind, paragraph.text)
    tree["lists"] = []
    return True


def _read_plain(tree: dict, paragraph: Paragraph, plain: str) -> bool:
    """Read a paragraph with no label."""
    nodes = tree["nodes"]
    if not nodes:
        _add_node(tree, None, "main", "", ProvisionKind.MAIN, paragraph.text)
    elif nodes[-1]["kind"] is ProvisionKind.CLAUSE:
        _add_node(tree, tree["anchor"], "cont", "", ProvisionKind.MAIN, paragraph.text)
    else:
        nodes[-1]["text"] = f"{nodes[-1]['text']}\n{paragraph.text}"
    return True


def _settle_loose_nodes(nodes: list[dict]) -> None:
    """Give each proviso and each closing paragraph to the rule it belongs to.

    Between two clauses of one list it belongs to the clause above it. After the last clause it
    belongs to the rule that owns the list.
    """
    for position, node in enumerate(nodes):
        if node["kind"] is not ProvisionKind.PROVISO and node["tag"] != "cont":
            continue
        above = position - 1
        while above >= 0 and nodes[above]["kind"] is ProvisionKind.PROVISO:
            above -= 1
        if above < 0:
            continue
        rule = nodes[above]
        if rule["kind"] in (ProvisionKind.EXPLANATION, ProvisionKind.EXCEPTION):
            if rule["text"].endswith(":"):
                node["parent"] = above
        elif rule["kind"] is ProvisionKind.CLAUSE:
            node["parent"] = _owner_in_chain(nodes, above, position)


def _owner_in_chain(nodes: Sequence[dict], clause: int, position: int) -> int | None:
    """Find the owner of a loose node among a clause and the clauses around it."""
    chain = [clause]
    while (parent := nodes[chain[-1]]["parent"]) is not None:
        if nodes[parent]["kind"] is not ProvisionKind.CLAUSE:
            break
        chain.append(parent)
    inside = {position}
    for index in range(position + 1, len(nodes)):
        node = nodes[index]
        if node["parent"] in inside or node["kind"] is ProvisionKind.PROVISO:
            inside.add(index)
            continue
        if node["kind"] is ProvisionKind.CLAUSE:
            for link in chain:
                if nodes[link]["parent"] == node["parent"]:
                    return link
        break
    return nodes[chain[-1]]["parent"]


def _name_nodes(section_id: str, nodes: Sequence[dict]) -> list[Provision]:
    """Give every node its ID. A repeated ID gets the ending -r2 and goes to the report."""
    names: list[str] = []
    used: Counter[str] = Counter()
    for node in nodes:
        parent = section_id if node["parent"] is None else names[node["parent"]]
        name = section_id if node["tag"] == "main" else f"{parent}-{node['tag']}"
        used[name] += 1
        if node["tag"] in ("prv", "exp", "exc", "def"):
            name = f"{name}-{used[name]}"
        elif node["tag"] in ("cont", "ill") and used[name] > 1:
            name = f"{name}-{used[name]}"
        elif used[name] > 1:
            name = f"{name}-r{used[name]}"
        names.append(name)
    return [
        Provision(
            provision_id=name,
            label=node["label"],
            kind=node["kind"],
            parent_id=None
            if name == section_id
            else (section_id if node["parent"] is None else names[node["parent"]]),
            text=node["text"],
            status=SectionStatus.IN_FORCE,
        )
        for name, node in zip(names, nodes, strict=True)
    ]


def read_schedule(
    pages: Iterable[dict], act_id: str, code_id: str
) -> tuple[list[ScheduleRow], list[str]]:
    """Read the First Schedule as a table with six columns.

    The column edges come from the lines printed on each page. A row that does not fill every
    column is reported and not stored.

    Args:
        pages: The pages of the schedule, from its heading to the next schedule.
        act_id: The procedure act that holds the schedule.
        code_id: The penal act that Part I of the schedule lists.

    Returns:
        The rows that were read, and a description of each row that was not.
    """
    raw: list[dict] = []
    part, started = "I", False
    for page in pages:
        for cells, page_number, kind in _schedule_lines(page):
            if kind == "stop":
                return _finish_rows(raw, act_id, code_id)
            if kind == "part":
                part = "II"
            started = started or kind == "numbers"
            if kind == "row" and started:
                _add_cells(raw, cells, page_number, part)
    return _finish_rows(raw, act_id, code_id)


def _schedule_lines(page: dict) -> Iterator[tuple[list[str], int, str]]:
    """Yield each printed line of a schedule page, cut into columns."""
    tables = _table_edges(page["rules"])
    groups, _ = split_marks(split_chars(page)[0])
    chars = [char for group in groups for char in group]
    lines = [group for group in _group_lines(chars, CELL_TOLERANCE) if _line_text(group)]
    edges = tables[0] if tables else None
    position = 0
    while position < len(lines):
        group = lines[position]
        kind = _schedule_kind(_line_text(group), max(c["bottom"] for c in group))
        edges = _best_edges(group, tables, edges)
        if kind != "row" or edges is None:
            position += 1
            yield [], page["number"], kind if kind != "row" else "skip"
            continue
        cells, used = _merge_window(lines, position, edges)
        position += used
        yield cells, page["number"], "row"


def _schedule_kind(text: str, bottom: float) -> str:
    """Tell what a printed line of the schedule is."""
    if re.fullmatch(r"\d{1,3}", text) and bottom > PAGE_NUMBER_TOP:
        return "skip"
    if STATE_LINE.match(text) or SECOND_SCHEDULE.match(text):
        return "stop"
    if PART_TWO.match(text):
        return "part"
    if COLUMN_NUMBERS.match(text):
        return "numbers"
    return "skip" if CHAPTER_LINE.match(text) else "row"


def _merge_window(lines: list[list[dict]], position: int, edges: list[float]) -> tuple[list, int]:
    """Join cells of one row that are printed on slightly different baselines.

    Args:
        lines: The lines of the page.
        position: The line to start from.
        edges: The column edges.

    Returns:
        The cells, and how many lines were used.
    """
    cells = _cut_columns(lines[position], edges)
    start = lines[position][0]["bottom"]
    used = 1
    for line in lines[position + 1 :]:
        extra = _cut_columns(line, edges)
        clash = any(old and new for old, new in zip(cells, extra, strict=True))
        if line[0]["bottom"] - start > ROW_WINDOW or clash:
            break
        cells = [old or new for old, new in zip(cells, extra, strict=True)]
        used += 1
    return cells, used


def _table_edges(rules: list[dict]) -> list[list[float]]:
    """Read the different sets of column edges from the horizontal lines of a page."""
    rows: list[list[dict]] = []
    low, high = NOTE_RULE_WIDTH
    for rule in sorted(rules, key=lambda item: item["top"]):
        wide = rule["x1"] - rule["x0"]
        if rule["bottom"] - rule["top"] >= 2 or wide <= MIN_COLUMN or low <= wide <= high:
            continue
        if rows and rule["top"] - rows[-1][0]["top"] < 2:
            rows[-1].append(rule)
        else:
            rows.append([rule])
    tables: list[list[float]] = []
    for row in rows:
        parts = sorted(row, key=lambda rule: rule["x0"])
        edges = [part["x0"] for part in parts] + [parts[-1]["x1"]]
        known = any(
            len(old) == len(edges)
            and all(abs(x - y) < 2.5 for x, y in zip(old, edges, strict=True))
            for old in tables
        )
        if len(parts) in (4, 6) and not known:
            tables.append(edges)
    return tables


def _best_edges(
    group: list[dict], tables: list[list[float]], current: list[float] | None
) -> list[float] | None:
    """Choose the column edges that do not cut through a word of the line."""
    if current is None or _words_cut(group, current) == 0:
        return current
    return min(tables, key=lambda edges: _words_cut(group, edges))


def _words_cut(group: list[dict], edges: list[float]) -> int:
    """Count the edges that fall inside a word."""
    letters = sorted((c for c in group if not c["text"].isspace()), key=lambda c: c["x0"])
    spaces = [c for c in group if c["text"].isspace()]
    cut = 0
    for edge in edges[1:-1]:
        for left, right in pairwise(letters):
            close = right["x0"] - left["x1"] < 1.5
            split = left["x0"] + 1 < edge < right["x1"] - 1
            blank = any(left["x1"] - 1 <= s["x0"] <= right["x0"] for s in spaces)
            cut += close and split and not blank
    return cut


def _cut_columns(group: list[dict], edges: list[float]) -> list[str]:
    """Cut the characters of one line into the cells of a table."""
    cells: list[list[dict]] = [[] for _ in edges[:-1]]
    for char in group:
        middle = (char["x0"] + char["x1"]) / 2
        column = sum(middle >= edge for edge in edges[1:-1])
        cells[column].append(char)
    return [_line_text(cell) if cell else "" for cell in cells]


def _add_cells(raw: list[dict], cells: list[str], page: int, part: str) -> None:
    """Start a new row, or add a printed line to the row above it."""
    if len(cells) == 4:
        cells = ["", cells[0], "", *cells[1:]]
    if cells == list("123456"):
        return
    item = {"head": False, "cells": cells, "page": page, "part": part, "lines": 1}
    if TABLE_HEAD.match(" ".join(cells)):
        raw.append({**item, "head": True})
        return
    current = _current_row(raw)
    if current and _number_comes_late(current, cells):
        current["cells"][0] = ""
    elif _starts_row(current, cells, part):
        raw.append(item)
        return
    if current is not None and not _is_heading_rest(raw, cells):
        current["lines"] += 1
        current["cells"] = [
            _join(old, new) if old and new else old or new
            for old, new in zip(current["cells"], cells, strict=True)
        ]


def _number_comes_late(current: dict, cells: list[str]) -> bool:
    """Tell whether a section number belongs to the row that started one line above it."""
    first = current["cells"]
    waiting = not first[1] or current["lines"] == 1 and not CELL_END.search(first[1])
    fresh = all(re.match(r"^[\[\"“*]*[A-Z]", cells[column]) for column in (3, 4, 5))
    return bool(ROW_NUMBER.match(cells[0]) and not first[0] and waiting and not fresh)


def _current_row(raw: list[dict]) -> dict | None:
    """Return the last row that is not a table heading."""
    return next((item for item in reversed(raw) if not item["head"]), None)


def _is_heading_rest(raw: list[dict], cells: list[str]) -> bool:
    """Tell whether a line is the second line of a table heading."""
    words = re.sub(r"[^a-z ]", "", " ".join(cells).lower()).split()
    return raw[-1]["head"] and set(words) <= HEADING_WORDS


def _is_filled(cells: list[str], part: str) -> bool:
    """Tell whether a line fills every column that a row must have."""
    needed = [1, 3, 4, 5] if part == "II" else [1, 2, 3, 4, 5]
    return all(cells[column] for column in needed)


def _starts_row(current: dict | None, cells: list[str], part: str) -> bool:
    """Tell whether a printed line starts a new row of the schedule.

    A row starts at a new section number, or where the last three columns start again after the
    same columns of the row above are complete.
    """
    if part == "I" and ROW_NUMBER.match(cells[0]) and cells[1]:
        return True
    if current is None or current["part"] != part:
        return _is_filled(cells, part)
    fresh = all(re.match(r"^[\[\"“*]*[A-Z]", cells[column]) for column in (3, 4, 5))
    return fresh and _values_are_valid(current["cells"])


def _values_are_valid(cells: list[str]) -> bool:
    """Check that the last three columns read as complete values."""
    checks = zip((COGNIZABLE_CELL, BAILABLE_CELL, COURT_CELL), cells[3:], strict=True)
    return all(check.match(cell) or DITTO.match(cell) for check, cell in checks)


def _finish_rows(
    raw: list[dict], act_id: str, code_id: str
) -> tuple[list[ScheduleRow], list[str]]:
    """Check the rows and turn them into records.

    A row fails when a column is empty or does not read as a complete value, and also when it
    repeats a cell of a row that failed.
    """
    rows: list[ScheduleRow] = []
    failed: list[str] = []
    used: Counter[str] = Counter()
    above: list[str] = [""] * 6
    doubtful: set[int] = set()
    for item in (item for item in raw if not item["head"]):
        cells, repeated = _complete_cells(item, above)
        above = cells
        valid = _is_filled(cells, item["part"]) and cells[0] and _values_are_valid(cells)
        if not valid or repeated & doubtful:
            doubtful = set(range(1, 6)) if not valid else repeated & doubtful
            failed.append(f"page {item['page']}: {' | '.join(cells)}")
            continue
        doubtful = set()
        used[cells[0]] += 1
        rows.append(_schedule_row(item, cells, used[cells[0]], act_id, code_id))
    return rows, failed


def _complete_cells(item: dict, above: list[str]) -> tuple[list[str], set[int]]:
    """Fill a row from the row above it.

    The section number and a blank offence are carried down. A Ditto becomes the cell above it.

    Args:
        item: The printed row.
        above: The cells of the row above.

    Returns:
        The six cells, and the columns that were taken from the row above.
    """
    cells = [cell.strip() for cell in item["cells"]]
    repeated = {column for column in range(1, 6) if DITTO.match(cells[column])}
    if not cells[0] and not cells[1]:
        repeated.add(1)
    for column in repeated:
        cells[column] = above[column]
    if item["part"] == "II":
        cells[0] = "II"
    else:
        base = re.match(r"^[\[\s]*\d+-?[A-Z]*", above[0])
        if base and cells[0].startswith("("):
            cells[0] = base[0] + cells[0]
        cells[0] = cells[0] or above[0]
    return cells, repeated


def _schedule_row(
    item: dict, cells: list[str], count: int, act_id: str, code_id: str
) -> ScheduleRow:
    """Build the record of one checked row."""
    first = item["part"] == "I"
    return ScheduleRow(
        row_id=f"{act_id}-sch1-{_slug(cells[0])}-{count}",
        act_id=act_id,
        part=item["part"],
        provision=cells[0],
        provision_id=_schedule_provision(cells[0], code_id) if first else None,
        offence=cells[1],
        punishment=cells[2],
        cognizable=cells[3],
        bailable=cells[4],
        court=cells[5],
        status=SectionStatus.IN_FORCE,
        page=item["page"],
    )


def _slug(text: str) -> str:
    """Write a printed section label in the form used in IDs."""
    return "-".join(re.findall(r"\d+[A-Z]*|[a-zA-Z]+", text.replace("-", ""))).lower()


def _schedule_provision(printed: str, code_id: str) -> str | None:
    """Build the provision ID that a schedule row points to."""
    match = re.match(r"^[\[\s]*(\d+-?[A-Z]{0,3})((?:\s*\(\w+\))*)", printed)
    return f"{code_id}-{_slug(match[0])}" if match else None


def read_sources(path: Path) -> tuple[list[Act], dict[str, list[dict]]]:
    """Read the list of acts and the status overrides.

    Args:
        path: The sources file.

    Returns:
        The acts that have a downloaded file, and the overrides by kind.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    acts = [Act.model_validate(item) for item in data["acts"] if item["sha256"]]
    kinds = ("status_overrides", "schedule_overrides")
    return acts, {kind: data[kind] for kind in kinds}


def read_links(path: Path) -> list[SectionLink]:
    """Read the pairs of old and new sections, keeping the verified mark of each row."""
    rows = json.loads(path.read_text(encoding="utf-8"))["rows"]
    return [
        SectionLink(
            from_id=old,
            to_id=new,
            type="replaced_by",
            subject=row["subject"],
            verified=row["verified"],
        )
        for row in rows
        for old in row["old"]
        for new in row["new"]
    ]


def check_file(act: Act, path: Path) -> None:
    """Make sure the PDF is the file that was recorded in the sources list.

    Raises:
        RuntimeError: The file is missing or its checksum is different.
    """
    if not path.exists():
        raise RuntimeError(f"{path} is missing.")
    if hashlib.sha256(path.read_bytes()).hexdigest() != act.sha256:
        raise RuntimeError(f"{path} is not the file recorded in data/sources.json.")


def parse_act(
    act: Act, pages: Iterable[dict], overrides: dict[str, list[dict]], today: date
) -> tuple[list[Section], list[ScheduleRow], ActReport]:
    """Turn the pages of an act into sections, schedule rows and a report.

    Args:
        act: The act details from the sources list.
        pages: The pages from read_pages.
        overrides: The status overrides from the sources list.
        today: The date that decides whether the act is repealed.

    Returns:
        The sections in printed order, the First Schedule rows and the report of all checks.
    """
    lines, notes, schedule_pages = _collect(act.act_id, pages)
    entries, start = read_contents(lines)
    blocks, _ = split_sections(lines, start, entries)
    sections = [_build_section(act, block, notes, today) for block in blocks]
    rows, failed = [], []
    if act.act_id in SCHEDULE_CODES:
        rows, failed = read_schedule(schedule_pages, act.act_id, SCHEDULE_CODES[act.act_id])
    report = _check_act(act, entries, blocks, sections)
    report.schedule_rows = len(rows)
    report.unparsed_schedule_rows = failed
    _apply_overrides(act.act_id, sections, rows, overrides, report)
    return sections, rows, report


def _collect(
    act_id: str, pages: Iterable[dict]
) -> tuple[list[PrintedLine], dict[tuple[int, str], str], list[dict]]:
    """Read all lines and footnotes, and keep the pages of the First Schedule."""
    lines: list[PrintedLine] = []
    notes: dict[tuple[int, str], str] = {}
    schedule: list[dict] = []
    ended = False
    for page in pages:
        body, foot = page_lines(page)
        lines += body
        notes |= _read_notes(foot)
        texts = [line.text for line in body]
        first = any(SCHEDULE_TITLE.match(text) for text in texts)
        table = any(COLUMN_NUMBERS.match(text) for text in texts)
        if act_id in SCHEDULE_CODES and not ended and (schedule or first and table):
            schedule.append(page)
            ended = any(SECOND_SCHEDULE.match(text) or STATE_LINE.match(text) for text in texts)
    return lines, notes, schedule


def _read_notes(lines: Sequence[PrintedLine]) -> dict[tuple[int, str], str]:
    """Read the numbered footnotes of one page."""
    notes: dict[tuple[int, str], str] = {}
    current = None
    for line in lines:
        match = NOTE_START.match(line.text)
        if match:
            current = (line.page, match[1])
            notes[current] = line.text
        elif current:
            notes[current] = _join(notes[current], line.text)
    return notes


def _build_section(
    act: Act, block: SectionBlock, notes: dict[tuple[int, str], str], today: date
) -> Section:
    """Build one section from its block of lines."""
    section_id = f"{act.act_id}-{block.number.lower()}"
    paragraphs = join_lines(block.lines)
    title, rest = cut_title(paragraphs[0].text, block.contents_title)
    paragraphs[0].text = rest
    paragraphs = [paragraph for paragraph in paragraphs if paragraph.text]
    ended = act.effective_to is not None and act.effective_to < today
    status = SectionStatus.REPEALED if ended else SectionStatus.IN_FORCE
    if _is_omitted(block, title, rest):
        status = SectionStatus.OMITTED
    definitions = re.search(r"definition|interpretation", title, re.IGNORECASE) is not None
    provisions = build_provisions(section_id, paragraphs, definitions)
    for provision in provisions:
        provision.status = status
    text = "\n".join(paragraph.text for paragraph in paragraphs)
    provisions += gujarat_provisions(section_id, block.state_lines)
    marks = dict.fromkeys((line.page, mark) for line in block.lines for mark in line.marks)
    digits = re.match(r"\d+", block.number)[0]
    hashed = "\n".join([title, text, *(p.text for p in provisions if p.state != "IN")])
    return Section(
        section_id=section_id,
        act_id=act.act_id,
        number=block.number,
        sort_key=f"{int(digits):05d}{block.number[len(digits) :]}",
        title=title,
        chapter=block.chapter,
        text=text,
        provisions=provisions,
        amendment_notes=[notes[mark] for mark in marks if mark in notes],
        effective_from=act.effective_from,
        effective_to=act.effective_to,
        status=status,
        source_url=act.source_url,
        page_start=block.lines[0].page,
        page_end=block.lines[-1].page,
        content_hash=hashlib.sha256(hashed.encode()).hexdigest(),
    )


def _is_omitted(block: SectionBlock, title: str, text: str) -> bool:
    """Tell whether only a note is left in place of a section."""
    if OMITTED_TITLE.match(re.split(r"[—–]", block.contents_title)[0]):
        return True
    return len(text) < 300 and OMITTED_TEXT.search(f"{title} {text}") is not None


def _apply_overrides(
    act_id: str,
    sections: Sequence[Section],
    rows: Sequence[ScheduleRow],
    overrides: dict[str, list[dict]],
    report: ActReport,
) -> None:
    """Set the status that a person recorded for a provision or a schedule row."""
    provisions = {p.provision_id: p for section in sections for p in section.provisions}
    for item in overrides["status_overrides"]:
        name = item["provision_id"]
        if name.split("-")[0] != act_id:
            continue
        inside = [p for key, p in provisions.items() if key == name or key.startswith(f"{name}-")]
        for provision in inside:
            provision.status = SectionStatus(item["status"])
        (report.overrides_applied if inside else report.overrides_unmatched).append(name)
    for item in overrides["schedule_overrides"]:
        if item["act_id"] != act_id:
            continue
        matched = [row for row in rows if row.provision == item["provision"]]
        for row in matched:
            row.status = SectionStatus(item["status"])
        name = f"schedule {item['provision']}"
        (report.overrides_applied if matched else report.overrides_unmatched).append(name)


def _check_act(
    act: Act,
    entries: Sequence[ContentsEntry],
    blocks: Sequence[SectionBlock],
    sections: Sequence[Section],
) -> ActReport:
    """Run every check that does not need a person."""
    printed = [entry.number for entry in entries]
    found = {section.number for section in sections}
    expected = {str(number) for number in range(1, (act.last_section or 0) + 1)}
    counts = Counter(printed)
    skipped: Counter[str] = Counter(
        name for b in blocks for name, _ in state_blocks(b.state_lines) if name != "gujarat"
    )
    live = [s for s in sections if s.status is not SectionStatus.OMITTED]
    provisions = [provision for section in sections for provision in section.provisions]
    return ActReport(
        act_id=act.act_id,
        contents_count=len(printed),
        section_count=len(sections),
        missing=sorted((set(printed) | expected) - found),
        repeated=[number for number, count in counts.items() if count > 1]
        + [p.provision_id for p in provisions if re.search(r"-r\d+$", p.provision_id)],
        very_short=[s.number for s in live if len(s.text) < SHORT_TEXT],
        very_long=[s.number for s in sections if len(s.text) > LONG_TEXT],
        unmatched_brackets=[b.number for b in blocks if _brackets_differ(b.lines)],
        title_differences=_title_differences(blocks, sections),
        suspected_typos=_suspected_typos(sections),
        omitted_sections=[s.number for s in sections if s.status is SectionStatus.OMITTED],
        state_provisions=[p.provision_id for p in provisions if p.state != "IN"],
        skipped_states=dict(skipped),
    )


def _brackets_differ(lines: Sequence[PrintedLine]) -> bool:
    """Compare the number of opening and closing brackets in a printed section."""
    text = " ".join(line.text for line in lines)
    return text.count("[") != text.count("]") or text.count("(") != text.count(")")


def _title_differences(blocks: Sequence[SectionBlock], sections: Sequence[Section]) -> list[str]:
    """List sections whose printed title is not the title in the contents list.

    The contents list often runs a group heading on after the title, so a match up to any full
    stop counts as the same title.
    """
    differences = []
    for block, section in zip(blocks, sections, strict=True):
        listed = re.split(r"[—–]", block.contents_title)[0]
        stops = [match.start() for match in re.finditer(r"\.", listed)] + [len(listed)]
        same = _letters(section.title) in {_letters(listed[:stop]) for stop in stops}
        if section.status is not SectionStatus.OMITTED and not same:
            differences.append(f"{block.number}: {section.title} | {listed.strip()}")
    return differences


def _suspected_typos(sections: Sequence[Section]) -> list[str]:
    """List words that are printed once and look like a common word of the same act.

    The text is never changed. A person decides whether each word is a typo.
    """
    where: dict[str, str] = {}
    counts: Counter[str] = Counter()
    typos = []
    for section in sections:
        for word in re.findall(r"\b[a-z]{5,}\b", section.text):
            counts[word] += 1
            where.setdefault(word, section.number)
        for match in re.finditer(r"\b(the|of|to|and|by|or|a|in|shall|be) \1\b", section.text):
            typos.append(f"{section.number}: {match[0]}")
    common = [word for word, count in counts.items() if count >= COMMON_WORD]
    for word, count in counts.items():
        if count > 1:
            continue
        for near in get_close_matches(word, common, n=1, cutoff=0.88):
            if not _same_stem(word, near):
                typos.append(f"{where[word]}: {word} (common word: {near})")
    return typos


def _same_stem(first: str, second: str) -> bool:
    """Tell whether two words differ only by a normal beginning or ending."""
    short, long = sorted((first, second), key=len)
    ending = r"(?:s|es|ed|d|ing|ly|er|or|r|al|able|ment|ion|ive|y|ies|ied|ance|ence|ation|ations)?"
    if re.fullmatch(rf"(?:un|in|im|dis|re|non|mis|ab)?{short}{ending}", long):
        return True
    stem = re.sub(rf"{ending}$", "", short)
    return len(stem) >= 4 and re.fullmatch(rf"{stem}\w?{ending}", long) is not None


def settle_schedule_links(rows: Sequence[ScheduleRow], known: set[str]) -> list[str]:
    """Point each schedule row to a provision that exists.

    Some rows are printed with a clause that the penal act does not have. The printed label is
    kept, and the row is linked to the closest provision above it.

    Args:
        rows: The schedule rows, changed in place.
        known: The IDs of all sections and provisions of the penal act.

    Returns:
        A description of each row whose link was changed.
    """
    changed = []
    for row in rows:
        if row.provision_id is None or row.provision_id in known:
            continue
        parts = row.provision_id.split("-")
        above = ("-".join(parts[:size]) for size in range(len(parts) - 1, 1, -1))
        row.provision_id = next((name for name in above if name in known), None)
        changed.append(f"{row.provision}: linked to {row.provision_id or 'nothing'}")
    return changed


def dump_act(
    act: Act, sections: Sequence[Section], rows: Sequence[ScheduleRow], report: ActReport
) -> str:
    """Write the parsed act as JSON that is easy to compare in Git."""
    data = {
        "act": act.model_dump(mode="json"),
        "report": report.model_dump(mode="json"),
        "sections": [section.model_dump(mode="json") for section in sections],
        "schedule": [row.model_dump(mode="json") for row in rows],
    }
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def load_dump(path: Path) -> tuple[Act, list[Section], list[ScheduleRow], ActReport]:
    """Read a parsed act back from its JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return (
        Act.model_validate(data["act"]),
        [Section.model_validate(item) for item in data["sections"]],
        [ScheduleRow.model_validate(item) for item in data["schedule"]],
        ActReport.model_validate(data["report"]),
    )


def find_links(act_id: str, sections: Sequence[Section], known: set[str]) -> list[SectionLink]:
    """Read the references from one provision to another out of the official text.

    A reference counts when the words before it say "subject to", "defined in", "within the
    meaning of" or "punishable under", or when it stands in a proviso or an exception. A
    reference to an act that is not loaded is skipped. So is one that may belong to an act named
    later in the same clause, because a missing link is safer than a wrong one.

    Args:
        act_id: The act.
        sections: All sections of the act.
        known: The IDs of all sections and provisions of every parsed act.

    Returns:
        The links, each with the printed words as its subject. They are not marked as verified,
        because no person has checked them.
    """
    links: dict[tuple[str, str, LinkType], SectionLink] = {}
    for section in sections:
        for provision in section.provisions:
            for start, end, citations in find_citations(provision.text):
                kind = _link_type(provision, provision.text[max(0, start - 200) : start])
                unclear = LATER_ACT.match(provision.text, end) is not None
                for citation in citations if kind else ():
                    if unclear and citation.act_id is None:
                        continue
                    target = _link_target(citation.act_id or act_id, citation, known)
                    if citation.other_act or not target or _same_section(target, section):
                        continue
                    printed = " ".join(provision.text[start:end].split())
                    links[(provision.provision_id, target, kind)] = SectionLink(
                        from_id=provision.provision_id,
                        to_id=target,
                        type=kind,
                        subject=printed,
                        source=LinkSource.TEXT,
                    )
    return list(links.values())


def _link_type(provision: Provision, before: str) -> LinkType | None:
    """Choose the type of a reference from the words before it, or from its provision."""
    for kind, phrase in LINK_PHRASES:
        if phrase.search(before):
            return kind
    return LINK_KINDS.get(provision.kind)


def _link_target(act_id: str, citation: Citation, known: set[str]) -> str | None:
    """Find the named provision, or the section when only that exists."""
    section_id = f"{act_id}-{citation.number.lower()}"
    for length in range(len(citation.parts), -1, -1):
        name = "-".join([section_id, *citation.parts[:length]])
        if name in known:
            return name
    return section_id if any(item.startswith(f"{section_id}-") for item in known) else None


def _same_section(target: str, section: Section) -> bool:
    """Tell whether a reference stays inside its own section."""
    return target == section.section_id or target.startswith(f"{section.section_id}-")
