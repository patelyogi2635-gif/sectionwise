from datetime import date

from pages import make_page

from controllers import ingestion
from models.section import Act

TODAY = date(2026, 1, 1)
NO_OVERRIDES = {"status_overrides": [], "schedule_overrides": []}
CONTENTS = [
    "ARRANGEMENT OF SECTIONS",
    "SECTIONS",
    "1. Short title.",
    "2. Definitions.",
    "3. Flying near wires.",
    "4. [Repealed.]",
    "4A. Night flying.",
]
BODY = [
    ("CHAPTER I", {"x0": 270}),
    ("PRELIMINARY", {"x0": 265}),
    "1. Short title.—This Act may be called the Kite Act.",
    "2. Definitions.—In this Act,—",
    "“kite” means a light frame covered with paper;",
    "“string” means a cotton thread.",
    ("CHAPTER II", {"x0": 270}),
    ("FLYING", {"x0": 280}),
    "3. Flying near wires.—(1) Whoever flies a kite near a wire shall stop at once and shall",
    "bring the kite down.",
    "(2) Whoever does not stop shall pay for the—",
    "(a) broken wire; and",
    "(b) lost time:",
    "Provided that a child shall not pay.",
    "Explanation.—A pole is not a wire.",
    "Illustration",
    "A flies a kite near a pole. A does not pay.",
    "4. [Kite fairs.] Rep. by the Kite (Amendment) Act, 2001 (9 of 2001), s. 4.",
    "4A. Night flying.—No person shall fly a kite at night.",
]


def make_act(act_id="kite", **changes):
    values = {
        "act_id": act_id,
        "title": "The Kite Act",
        "short": "Kite Act",
        "group": "test",
        "state": "IN",
        "raw_file": "kite.pdf",
        "effective_from": date(2000, 1, 1),
        "effective_to": None,
        "last_section": 4,
        "source_url": "https://example.test/kite.pdf",
        "downloaded_on": None,
        "text_as_of": None,
        "sha256": "0",
    }
    return Act.model_validate(values | changes)


def parse_sample(body=None, contents=None, overrides=None, act=None, **page):
    pages = [make_page(contents or CONTENTS), make_page(body or BODY, 2, **page)]
    return ingestion.parse_act(act or make_act(), pages, overrides or NO_OVERRIDES, TODAY)
