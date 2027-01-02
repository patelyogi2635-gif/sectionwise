from datetime import date

import pytest
from fastapi import HTTPException

from controllers import rules
from models.section import DateWindow, DeadlineRule, SearchMode, SectionStatus
from samples import make_act

TODAY = date(2027, 1, 2)
CRIME = SearchMode.CRIME_INFO


def read(text):
    return rules.read_date(text, TODAY)


def decide(offence=None, proceedings=None, mode=CRIME, **more):
    return rules.decide(mode, read(offence), read(proceedings), TODAY, **more)


def lanes(decision, mode=CRIME, wide=False):
    return [list(lane) for lane in rules.build_filter(mode, decision, wide).lanes]


@pytest.mark.parametrize(
    ("offence", "proceedings", "penal", "procedure"),
    [
        ("2024-06-30", None, "ipc", "unknown"),
        ("2024-07-01", None, "bns", "bnss"),
        ("2024-06-30", "2024-06-30", "ipc", "crpc"),
        ("2024-06-30", "2024-07-01", "ipc", "bnss"),
        ("2019-06-01", "2024-10-15", "ipc", "bnss"),
        ("2024-06", None, "ipc", "unknown"),
        ("2024-07", None, "bns", "bnss"),
        ("2024", None, "unknown", "unknown"),
        ("2023", "2023", "ipc", "crpc"),
        ("2025", None, "bns", "bnss"),
        ("2024-06-20/2024-07-05", None, "both", "unknown"),
        ("2024-06-01/2024-06-30", None, "ipc", "unknown"),
        ("2024-05/2024-07", "2024-08-01", "both", "bnss"),
        (None, None, "unknown", "unknown"),
        (None, "2024-06-01", "unknown", "crpc"),
        ("2024-03-01", "2024", "ipc", "unknown"),
    ],
)
def test_choice_of_law(offence, proceedings, penal, procedure):
    decision = decide(offence, proceedings)
    assert (decision.penal, decision.procedure) == (penal, procedure)
    assert decision.penal_reason and decision.procedure_reason
    assert decision.needs_advocate is (penal == "both")


@pytest.mark.parametrize(
    "text",
    [
        "2027-01-03",
        "2027-02",
        "2028",
        "2026-12-01/2027-03-01",
        "2024-02-30",
        "2024-13",
        "0000",
        "June 2024",
        "2024-07-05/2024-06-20",
        "2024/2024-08",
        "2024-01/2024-02/2024-03",
        "२०२४",
    ],
)
def test_wrong_and_future_dates_are_rejected(text):
    with pytest.raises(HTTPException) as caught:
        read(text)
    assert caught.value.status_code == 422


def test_missing_dates_and_the_present_year():
    assert read(None) is None
    assert read("  ") is None
    assert read("2027-01-02").end == TODAY
    assert read("2027").end == TODAY


def test_proceedings_before_the_offence_are_rejected():
    with pytest.raises(HTTPException):
        decide("2024-08-01", "2024-07-15")
    assert decide("2024-08-20", "2024-08").procedure == "bnss"


@pytest.mark.parametrize(
    ("offence", "proceedings", "expected"),
    [
        ("2024-08-10", None, [["bns", "bnss"]]),
        ("2024-06-10", "2024-06-20", [["ipc", "crpc"]]),
        ("2024-06-10", "2024-08-20", [["ipc", "bnss"]]),
        ("2024-06-10", None, [["ipc", "bnss", "crpc"]]),
        (None, None, [["bns", "bnss"], ["ipc", "crpc"]]),
        (None, "2024-08-20", [["bns", "bnss"], ["ipc"]]),
        ("2024-06-20/2024-07-05", "2024-07-10", [["bns", "bnss"], ["ipc"]]),
    ],
)
def test_lanes_of_a_crime_search(offence, proceedings, expected):
    assert lanes(decide(offence, proceedings)) == expected


def test_wider_filter_adds_acts_and_keeps_the_rest():
    decision = decide()
    narrow = rules.build_filter(CRIME, decision)
    wide = rules.build_filter(CRIME, decision, wide=True)
    assert lanes(decision, wide=True) == [
        ["bns", "bnss", "tpa", "registration", "limitation"],
        ["ipc", "crpc"],
    ]
    assert (wide.states, wide.statuses) == (narrow.states, narrow.statuses)
    assert wide.lanes[0]["bns"] == narrow.lanes[0]["bns"]
    assert wide.states == ["IN", "GJ"]
    assert wide.statuses == [SectionStatus.IN_FORCE, SectionStatus.REPEALED]


@pytest.mark.parametrize("mode", [SearchMode.PROPERTY_BUY, SearchMode.PROPERTY_SELL])
def test_buy_and_sell_never_reach_criminal_law(mode):
    decision = decide("2024-06-10", mode=mode)
    assert decision.penal == decision.procedure == "not_used"
    assert lanes(decision, mode) == lanes(decision, mode, wide=True)
    assert lanes(decision, mode) == [["tpa", "registration", "limitation"]]


def test_dispute_gets_criminal_acts_only_when_wide():
    mode = SearchMode.PROPERTY_DISPUTE
    decision = decide("2024-08-10", mode=mode)
    assert lanes(decision, mode) == [["tpa", "registration", "limitation"]]
    assert lanes(decision, mode, wide=True) == [
        ["bns", "bnss", "tpa", "registration", "limitation"]
    ]


def test_windows_keep_each_law_inside_its_own_time():
    windows = decide("2024").windows
    assert windows["ipc"] == DateWindow(start=date(2024, 1, 1), end=date(2024, 6, 30))
    assert windows["bns"] == DateWindow(start=date(2024, 7, 1), end=date(2024, 12, 31))
    unknown = decide().windows
    assert unknown["ipc"].end == unknown["crpc"].end == date(2024, 6, 30)
    assert unknown["bns"].start == unknown["bnss"].start == TODAY


def test_property_uses_today_unless_there_is_a_transaction_date():
    mode = SearchMode.PROPERTY_BUY
    assert rules.window_of(decide(mode=mode), "tpa").start == TODAY
    decision = decide(mode=mode, transaction=read("2010-05"))
    assert rules.window_of(decision, "tpa").start == date(2010, 5, 1)


def test_agricultural_land_forces_the_provision_named_in_the_spec():
    assert decide(mode=SearchMode.PROPERTY_BUY, agricultural_land=True).forced == ["gj-tenancy-63"]
    assert decide().forced == []


@pytest.mark.parametrize(
    ("status", "start", "end", "expected"),
    [
        ("in_force", date(2024, 7, 1), None, True),
        ("in_force", date(2024, 7, 11), None, False),
        ("repealed", date(1900, 1, 1), date(2024, 7, 10), True),
        ("repealed", date(1900, 1, 1), date(2024, 6, 30), False),
        ("not_in_force", date(2024, 7, 1), None, False),
        ("pending_check", date(2024, 7, 1), None, False),
        ("proposed", date(2024, 7, 1), None, False),
        ("in_force", None, None, False),
    ],
)
def test_only_law_in_force_applies(status, start, end, expected):
    window = DateWindow(start=date(2024, 7, 10), end=date(2024, 7, 10))
    assert rules.applies_in(SectionStatus(status), start, end, window) is expected


def test_warnings_for_old_text_and_unreviewed_rules():
    act = make_act("bns", text_as_of="2025-10-06", short="BNS 2023")
    warnings = rules.decision_warnings(decide("2024-08-10"), [act], None)
    assert warnings[0] == rules.REVIEW_WARNING
    assert warnings[1].startswith("BNS 2023: This text includes changes up to 2025-10-06.")
    assert rules.decision_warnings(decide("2026-01-10"), [act], "A. Advocate") == []
    unknown = make_act("ipc", short="IPC 1860")
    assert "not confirmed" in rules.decision_warnings(decide(), [unknown], "A. Advocate")[0]


RULE = {"situation": "kite", "provision_id": "kite-1", "starts_from": "the day of the sale"}


@pytest.mark.parametrize(
    ("period", "start", "due"),
    [
        ({"years": 3}, date(2024, 2, 29), date(2027, 2, 28)),
        ({"months": 1}, date(2026, 1, 31), date(2026, 2, 28)),
        ({"months": 11}, date(2026, 1, 15), date(2026, 12, 15)),
        ({"days": 30}, date(2026, 12, 15), date(2027, 1, 14)),
    ],
)
def test_deadline_from_a_reviewed_rule(period, start, due):
    rule = DeadlineRule(**RULE, **period, reviewed_by="A. Advocate")
    assert rules.calculate_deadline(rule, start).due == due


def test_deadline_is_unknown_without_a_reviewed_rule_and_a_start():
    reviewed = DeadlineRule(**RULE, years=1, reviewed_by="A. Advocate")
    cases = [
        (None, TODAY),
        (DeadlineRule(**RULE, years=1), TODAY),
        (DeadlineRule(**RULE, reviewed_by="A. Advocate"), TODAY),
        (reviewed, None),
    ]
    for rule, start in cases:
        result = rules.calculate_deadline(rule, start)
        assert result.due is None
        assert result.reason
