"""Unit tests for pure CRM rules: stage machine, qualification, staleness, verdict mapping, content
hash, settings parsing (against the DDL seed values), PDF formatting and rendering."""

from __future__ import annotations

import pathlib
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from itertools import pairwise

import orjson
import pytest
from hypothesis import given
from hypothesis import strategies as st

from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealStage
from kx.core.errors import RuleViolation
from kx.core.identity import priced_content_sha256 as content_sha256
from kx.core.identity import sha256_hex
from kx.crm._shared.settings import parse_settings
from kx.crm.quotes.pdf import (
    DocLine,
    Letterhead,
    QuoteDocument,
    QuoteRenderer,
    fmt_unit_price,
    quote_message,
    weasyprint_available,
)
from kx.crm.rules import (
    DETAILS,
    OPEN_STAGES,
    OWN_ACTION_STAGES,
    STAGE_GATES,
    TRANSITIONS,
    QualificationFacts,
    StageFacts,
    check_transition,
    missing_fields,
    missing_for_a_person,
    missing_for_basic,
    next_stages,
    pause_reason,
    qualification_level,
    round_verdict,
    staleness,
)

S = DealStage
NOW = datetime(2026, 11, 4, 10, tzinfo=UTC)
DDL = pathlib.Path(__file__).resolve().parents[3] / "db" / "ddl" / "01_crm.sql"


# ---------------------------------------------------------------- stage machine
ALL_FACTS = StageFacts(qualified=True, quote_sent=True, final_quote=True)


def test_happy_path_is_allowed_when_each_stage_is_earned() -> None:
    """#319 / #321 (16 Dec): QUALIFIED, QUOTATION (the quote sent), NEGOTIATION (the buyer replied),
    READY_TO_CLOSE (the final quote sent), WON; no PAYMENT stage."""
    path = [S.NEW, S.QUALIFIED, S.QUOTATION, S.NEGOTIATION, S.READY_TO_CLOSE, S.WON]
    for a, b in pairwise(path):
        check_transition(a, b, ALL_FACTS)


@pytest.mark.parametrize(
    ("a", "b", "fact"),
    [
        (S.NEW, S.QUALIFIED, "qualified"),
        (S.QUALIFIED, S.QUOTATION, "quote_sent"),  # #319: sent, not only drafted
        (S.QUOTATION, S.NEGOTIATION, "quote_sent"),
        (S.READY_TO_CLOSE, S.NEGOTIATION, "quote_sent"),
        (S.QUOTATION, S.READY_TO_CLOSE, "final_quote"),
        (S.NEGOTIATION, S.READY_TO_CLOSE, "final_quote"),
        (S.READY_TO_CLOSE, S.WON, "final_quote"),
    ],
)
def test_wp_e25_a_stage_needs_what_it_stands_for(a: DealStage, b: DealStage, fact: str) -> None:
    """4 Dec live test: a deal with no product, no contact and no quote was moved NEW -> QUALIFIED ->
    QUOTATION -> NEGOTIATION by hand. Each move now needs its own fact, and only that fact unlocks it."""
    with pytest.raises(RuleViolation) as refused:
        check_transition(a, b)  # nothing proven: fail closed
    assert refused.value.extra["reason"] == f"needs_{fact}"
    others = StageFacts(**{f: True for f in StageFacts.__slots__ if f != fact})
    with pytest.raises(RuleViolation):
        check_transition(a, b, others)  # every OTHER fact does not help
    check_transition(a, b, StageFacts(**{fact: True}))


def test_every_reachable_stage_has_a_gate_and_facts_fail_closed() -> None:
    """The guard against this bug coming back: a stage added to the map without a gate fails here, and a
    StageFacts built with no arguments proves nothing."""
    targets = {t for nxt in TRANSITIONS.values() for t in nxt}
    assert targets - {S.LOST} == set(STAGE_GATES), "every stage a deal can move to needs a STAGE_GATES entry"
    assert {fact for fact, _ in STAGE_GATES.values()} <= set(StageFacts.__slots__)
    assert not any(getattr(StageFacts(), f) for f in StageFacts.__slots__)


@given(
    st.sampled_from(list(S)),
    st.sampled_from(list(S)),
    st.builds(StageFacts, *(st.booleans() for _ in StageFacts.__slots__)),
)
def test_a_move_passes_only_on_the_map_and_with_its_fact(a: DealStage, b: DealStage, f: StageFacts) -> None:
    try:
        check_transition(a, b, f, lost_reason="budget")
    except RuleViolation:
        allowed = False
    else:
        allowed = True
    expected = b in TRANSITIONS[a] and (b is S.LOST or bool(getattr(f, STAGE_GATES[b][0])))
    assert allowed == expected
    if b in next_stages(a, f):  # the deal page offers only moves that will work
        assert allowed and b not in OWN_ACTION_STAGES


def test_next_stages_offers_only_earned_moves() -> None:
    assert next_stages(S.NEW, StageFacts()) == [S.LOST]
    assert next_stages(S.NEW, StageFacts(qualified=True)) == [S.QUALIFIED, S.LOST]
    assert next_stages(S.QUALIFIED, StageFacts()) == [S.LOST]  # QUOTATION comes with the quote
    assert next_stages(S.QUOTATION, StageFacts(quote_sent=True)) == [S.NEGOTIATION, S.LOST]
    # the buyer reopens the price; WON is "Mark WON" (with the advance, #193), never a stage button
    assert next_stages(S.READY_TO_CLOSE, ALL_FACTS) == [S.NEGOTIATION, S.LOST]
    assert next_stages(S.WON, ALL_FACTS) == next_stages(S.LOST, ALL_FACTS) == []


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (S.NEW, S.QUOTATION),
        (S.QUALIFIED, S.WON),
        (S.WON, S.LOST),
        (S.LOST, S.NEW),
        (S.NEGOTIATION, S.QUOTATION),  # #327: a revised quote keeps the deal in NEGOTIATION
        (S.NEGOTIATION, S.WON),
        (S.NEW, S.NEW),
    ],
)
def test_illegal_moves_refused(a: DealStage, b: DealStage) -> None:
    with pytest.raises(RuleViolation):
        check_transition(a, b, ALL_FACTS, lost_reason="price_too_high")


@given(st.sampled_from(sorted(OPEN_STAGES)))
def test_any_open_stage_can_be_lost_only_with_reason(stage: DealStage) -> None:
    with pytest.raises(RuleViolation):
        check_transition(stage, S.LOST)
    with pytest.raises(RuleViolation):
        check_transition(stage, S.LOST, lost_reason="cheaper elsewhere")  # not in the closed set
    check_transition(stage, S.LOST, lost_reason="bought_competitor")


def test_won_follows_ready_to_close_and_terminal_stages() -> None:
    """#321 (16 Dec): no PAYMENT stage; WON straight from READY_TO_CLOSE (the final quote sent)."""
    with pytest.raises(RuleViolation, match="final quote"):
        check_transition(S.READY_TO_CLOSE, S.WON)
    check_transition(S.READY_TO_CLOSE, S.WON, StageFacts(final_quote=True))
    assert "PAYMENT" not in {s.value for s in S}
    assert TRANSITIONS[S.WON] == TRANSITIONS[S.LOST] == frozenset()


# ---------------------------------------------------------------- qualification
def facts(**over: bool) -> QualificationFacts:
    base = {
        "has_product": True,
        "lines_matched": True,
        "has_quantity": True,
        "has_contact_name": True,
        "has_phone_or_email": True,
        "channel_verified": False,
        "has_needed_by": True,
        "has_place": True,
        "channel_gap": None,
    }
    return QualificationFacts(**{**base, **over})


def test_the_delivery_date_is_needed_for_the_automatic_quotation() -> None:
    """#319 (16 Dec): without the needed-by date the deal is BASIC (the salesperson moves it on by hand);
    the AI asks for it (once, #238)."""
    assert qualification_level(facts(has_needed_by=False)) == "basic"
    assert qualification_level(facts()) == "full"
    assert missing_fields(facts(has_needed_by=False)) == ("needed_by",)


def test_everything_the_automatic_move_waits_for_in_asking_order() -> None:
    """28 Dec (Hamthan, fix.md 45): "customer full name, product name, quantity, delivery place, delivery
    date, channel": with all of them the system moves the deal by itself; with one missing it stays."""
    nothing = QualificationFacts(False, False, False, False, False)
    assert missing_fields(nothing) == (
        "product",
        "quantity",
        "contact_name",
        "preferred_channel",
        "contact_phone_or_email",
        "delivery_place",
        "needed_by",
    )
    assert missing_fields(facts()) == ()
    assert missing_fields(facts(lines_matched=False)) == ("product_details",)
    assert missing_fields(facts(has_place=False)) == ("delivery_place",)
    # the number or address of the channel they chose is asked for, not "a phone number or an email" as well
    gone = {"has_phone_or_email": False}
    assert missing_fields(facts(channel_gap="whatsapp_number", **gone)) == ("whatsapp_number",)
    assert missing_fields(facts(channel_gap="email_address", **gone)) == ("email_address",)
    assert missing_fields(facts(**gone)) == ("contact_phone_or_email",)  # they chose Telegram (#116)
    assert set(DETAILS) >= set(missing_fields(nothing)) | {"product_details", "whatsapp_number"}


def test_the_name_is_always_waited_for_and_never_needed_by_a_person() -> None:
    """28 Dec: a verified channel no longer stands in for the name. #103: a person moves the deal without it."""
    assert missing_fields(facts(has_contact_name=False, channel_verified=True)) == ("contact_name",)
    assert missing_for_basic(facts(has_contact_name=False, channel_verified=True)) == ()
    assert missing_for_basic(facts(has_contact_name=False)) == ("contact_name",)


@pytest.mark.parametrize(
    ("over", "level"),
    [
        ({}, "full"),
        ({"has_quantity": False}, "basic"),  # a product and a channel: the manual quotation
        ({"lines_matched": False}, "basic"),  # not a catalogue item: the salesperson prices it
        ({"has_phone_or_email": False}, None),  # no way to reach the buyer: not qualified
        ({"has_product": False, "lines_matched": False}, None),
        ({"has_contact_name": False}, None),  # unverified channel and no name
        ({"has_contact_name": False, "channel_verified": True}, "full"),
        # the AI reported that the rest will not come: a person prices it, with what is missing before them
        ({"for_a_person": True, "has_place": False}, "basic"),
        ({"for_a_person": True, "has_contact_name": False}, "basic"),
        ({"for_a_person": True, "has_phone_or_email": False}, None),  # nobody can answer this buyer
        ({"for_a_person": True}, "full"),
    ],
)
def test_qualification_levels(over: dict[str, bool], level: str | None) -> None:
    assert qualification_level(facts(**over)) == level


def test_missing_for_basic_lists_only_what_basic_needs() -> None:
    """WP-E28: the 422 of a refused move to QUALIFIED names what a person must add, never the quantity or the
    catalogue match (those are FULL, the automatic quotation)."""
    empty = QualificationFacts(False, False, False, False, False)
    assert missing_for_basic(empty) == ("product", "contact_phone_or_email", "contact_name")
    assert missing_for_a_person(empty) == ("product", "contact_phone_or_email")
    assert missing_for_basic(facts(lines_matched=False, has_quantity=False)) == ()
    assert missing_for_basic(facts(has_contact_name=False, channel_verified=True)) == ()


@given(st.builds(QualificationFacts, *(st.booleans() for _ in range(8)), for_a_person=st.booleans()))
def test_basic_is_reached_exactly_when_nothing_is_missing_for_it(f: QualificationFacts) -> None:
    assert (qualification_level(f) is not None) == (missing_for_basic(f) == ())


def test_ready_to_close_only_after_approval_2() -> None:
    """#104: QUOTATION or NEGOTIATION -> READY_TO_CLOSE only once the final quote is approved."""
    for current in (DealStage.QUOTATION, DealStage.NEGOTIATION):
        with pytest.raises(RuleViolation, match="Approval 2"):
            check_transition(current, DealStage.READY_TO_CLOSE, StageFacts(final_quote=False))
        check_transition(current, DealStage.READY_TO_CLOSE, StageFacts(final_quote=True))


# ---------------------------------------------------------------- staleness (T12)
@pytest.mark.parametrize(
    ("age", "level"),
    [
        (timedelta(days=2, hours=23), "ok"),
        (timedelta(days=3), "warn"),
        (timedelta(days=6, hours=23), "warn"),
        (timedelta(days=7), "block"),
        (timedelta(days=40), "block"),
    ],
)
def test_staleness_levels(age: timedelta, level: str) -> None:
    assert staleness(NOW - age, NOW, 3, 7) == level


def test_never_approved_blocks() -> None:
    assert staleness(None, NOW, 3, 7) == "block"


# ---------------------------------------------------------------- verdict mapping
def _v(kind: CounterVerdictKind, traded: str | None = None, reason: str = "") -> CounterVerdict:
    return CounterVerdict(
        kind=kind,
        offer_unit_price=D("0.2"),
        currency="AED",
        concessions_left=1,
        traded_for=traded,
        reason=reason,
    )


def test_round_verdicts() -> None:
    assert round_verdict(_v(CounterVerdictKind.COUNTER, "goodwill")) == "concession"
    assert round_verdict(_v(CounterVerdictKind.COUNTER, reason="ask_for_quantity")) == "within_range"
    assert round_verdict(_v(CounterVerdictKind.ACCEPT)) == "accepted"
    assert round_verdict(_v(CounterVerdictKind.NEEDS_MANAGER, reason="below_range")) == "below_range"
    assert round_verdict(_v(CounterVerdictKind.NEEDS_MANAGER, reason="concessions_exhausted")) == "exception"
    assert pause_reason("below_range") == "below_range"
    assert pause_reason("buyer wants a human") == "exception"


# ---------------------------------------------------------------- content hash
def test_content_sha_binds_body_and_pdf() -> None:
    pdf_sha = sha256_hex(b"%PDF-1.7 ...")
    assert content_sha256("Dear Ahmed", pdf_sha) == sha256_hex(b"Dear Ahmed\n" + pdf_sha.encode())
    assert content_sha256("Dear Ahmed", pdf_sha) != content_sha256("Dear Ahmed ", pdf_sha)
    assert content_sha256("مرحبا", pdf_sha) == sha256_hex("مرحبا".encode() + b"\n" + pdf_sha.encode())


# ---------------------------------------------------------------- settings parsing
def _ddl_settings() -> dict[str, object]:
    rows = re.findall(r"\('([a-z_.]+)',\s+'(.*?)',\s+'", DDL.read_text(encoding="utf-8"))
    return {k: orjson.loads(v) for k, v in rows}


def test_ddl_seed_settings_parse() -> None:
    raw = _ddl_settings()
    assert len(raw) == 20
    s = parse_settings(raw, {"ai_enabled": True})
    assert s.approval_window_minutes == 120 and s.md_value_limit_aed is None
    assert s.grant_ttl_hours == 48 and s.quote_validity_days == 7
    assert (s.stale_warn_days, s.stale_block_days) == (3, 7)
    assert s.alert_window().tz == "Asia/Dubai" and s.flag("ai_enabled") and not s.flag("missing")
    assert s.buyer_window("Asia/Colombo").start.hour == 9


def test_settings_reject_inconsistent_values() -> None:
    raw = _ddl_settings()
    for bad in (
        {"pricing.stale_block_days": 2},
        {"quote.validity_days": 0},
        {"approval.alert_hours": {"start": "22:00", "end": "08:00"}},
    ):
        with pytest.raises(RuleViolation):
            parse_settings({**raw, **bad})
    assert parse_settings({**raw, "approval.md_value_limit_aed": 50000}).md_value_limit_aed == D(50000)
    assert parse_settings({**raw, "unknown.key": 1}).approval_window_minutes == 120


# ---------------------------------------------------------------- PDF
def _doc(language: str = "en") -> QuoteDocument:
    return QuoteDocument(
        number="Q-2026-00001",
        version_no=1,
        issued_on=date(2026, 11, 4),
        valid_until=date(2026, 11, 11),
        currency="AED",
        language=language,
        buyer_name="Ahmed",
        buyer_company="Gulf Catering",
        lines=(DocLine(1, "Aluminium container 750 ml", D(50000), "pcs", D("0.227804"), D("11390.2000")),),
        subtotal=D("11390.2000"),
        vat_rate=D(5),
        vat_amount=D("569.5100"),
        total=D("11959.7100"),
        incoterm="EXW",
        clauses=("Advance payment is required.",),
        estimated_delivery=None,
        letterhead=Letterhead(name="Test Seller"),
    )


def test_formatting_and_message() -> None:
    assert fmt_unit_price(D("0.227804")) == "0.227804"
    assert fmt_unit_price(D("1.500000")) == "1.50"
    assert fmt_unit_price(D("1234.5")) == "1,234.50"
    subject, body = quote_message(_doc())
    assert "Q-2026-00001" in subject and "AED 11,959.71" in body and "11 November 2026" in body


def test_html_direction_per_language() -> None:
    r = QuoteRenderer()
    assert 'dir="rtl"' in r.html(_doc("ar")) and "عرض سعر" in r.html(_doc("ar"))
    html = r.html(_doc("en"))
    assert 'dir="ltr"' in html and "0.227804" in html and "11,959.71" in html


@pytest.mark.skipif(not weasyprint_available(), reason="WeasyPrint system libraries (Pango) not installed")
@pytest.mark.parametrize("language", ["en", "ar"])
async def test_pdf_renders(language: str) -> None:
    pdf = await QuoteRenderer().pdf(_doc(language))
    assert pdf.startswith(b"%PDF") and len(pdf) > 2000


def test_uuid_ids_are_v7() -> None:
    from kx.core.identity import new_id

    assert new_id().version == 7 and isinstance(new_id(), uuid.UUID)


@pytest.mark.parametrize("lead", ["=", "+", "-", "@", "\t", "\r"])
def test_export_cells_never_carry_a_formula(lead: str) -> None:
    """M4: CSV text cells that start like a formula get a `'`; XLSX text cells are explicit strings."""
    from openpyxl import Workbook  # type: ignore[import-untyped]

    from kx.crm.reports.router import csv_cell, xlsx_cell

    hostile = lead + "cmd|' /C calc'!A0"
    assert csv_cell(hostile) == "'" + hostile
    assert csv_cell("Omar") == "Omar" and csv_cell(None) == "" and csv_cell(D("-5")) == "-5"
    ws = Workbook(write_only=True).create_sheet("x")
    cell = xlsx_cell(ws, hostile)
    assert cell.value == hostile and cell.data_type == "s"  # type: ignore[attr-defined]
    assert xlsx_cell(ws, D("-5")) == D("-5")
