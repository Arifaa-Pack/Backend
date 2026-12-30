"""30 Dec: what the third round of chats with the real AI showed, on the AI's side. Each test names the chat."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal as D
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_order_shown import DETAILS, FINAL_ASKS, FIRST_ASKS, PROMPTS, asked, finished, names, quoted, turn

from kx.agents.graphs.deal import build_deal_graph
from kx.agents.graphs.reading import BuyerAsk
from kx.agents.guard.promises import without_early_quotation
from kx.agents.llm.service import ModelSet
from kx.agents.roles.language import written_in
from kx.agents.roles.registry import Phrase
from kx.agents.runtime.order_summary import Summary
from kx.agents.runtime.service import ItemRead, _only_an_address, with_intro_line
from kx.agents.runtime.tidy import by_name, not_again, not_the_best, one_referral, without_details_below
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel
from kx.agents.tools.choice import ProductChoice, only_chosen
from kx.agents.tools.service import quote_by_email_too
from kx.core.contracts import (
    Changed,
    ContactCheckView,
    ContactPatch,
    CounterVerdict,
    CounterVerdictKind,
    DealStage,
    ManifestProduct,
    OrderLineView,
    RequirementPatch,
    SiteManifest,
    VariantView,
)

PHONE = "+918754477767"


# ---------------------------------------------------------------- one referral, by name
@pytest.mark.parametrize(
    ("text", "left"),
    [
        (
            "Our prices are without VAT. For the food safety question, your salesperson Rizwan can give you a clear "
            f"answer on {PHONE}. Rizwan, your salesperson, can give you a clear answer on food safety for this cling "
            f"film. You can reach him on {PHONE}.",
            "Our prices are without VAT. For the food safety question, your salesperson Rizwan can give you a clear "
            f"answer on {PHONE}.",
        ),
        (  # another thing he does is news
            "Rizwan prepares your quotation. Rizwan will also check the delivery date.",
            "Rizwan prepares your quotation. Rizwan will also check the delivery date.",
        ),
        ("Rizwan has it. Shall I ask Rizwan to call you?", "Rizwan has it. Shall I ask Rizwan to call you?"),
        (  # what he will do is the answer to "please ask someone to call me"
            "Of course! Rizwan has your request. He will call you on this number.",
            "Of course! Rizwan has your request. He will call you on this number.",
        ),
        (
            "The film is food safe. You can use it for meat.",
            "The film is food safe. You can use it for meat.",
        ),
    ],
)
def test_the_buyer_is_sent_to_our_salesperson_once(text: str, left: str) -> None:
    """Yusuf: the same referral three times in one reply, in other words each time."""
    assert one_referral(text, "rizwan", PHONE, "30 CM CLING FILM") == left


@pytest.mark.parametrize(
    ("text", "left"),
    [
        (
            "Rizwan has your order. You can reach him on 123, he's quick.",
            "Rizwan has your order. You can reach Rizwan on 123, Rizwan's quick.",
        ),
        ("Rizwan will call. Her number is 123.", "Rizwan will call. Rizwan's number is 123."),
        (
            "RIZWAN can help. Give her a call on 123, or send her a message.",
            "RIZWAN can help. Give RIZWAN a call on 123, or send RIZWAN a message.",
        ),
    ],
)
def test_a_colleague_is_named_never_he_or_she(text: str, left: str) -> None:
    assert by_name(text, "Rizwan Ahmed") == left


@pytest.mark.parametrize(
    ("colleague", "text"),
    [
        (
            "Rizwan Ahmed",
            "Rizwan has your order. When your manager is back, he can confirm it right here.",
        ),
        ("Rizwan Ahmed", "Rizwan has your order. Let Khalid take his time; once he approves, tell me here."),
        ("Rizwan Ahmed", "Tell him we deliver. Rizwan helps."),
        ("Rizwan Ahmed", "Rizwan prepares it. It takes a day. She can write to me here."),  # who is she?
        (
            "Ali Hassan",  # "Ali" is in "quality"
            "Take your time! Once your manager has checked the quality, she can reply right here.",
        ),
        ("Ali Hassan", "The quality is the same. He can call you."),
        (None, "He can call you."),
    ],
)
def test_somebody_else_keeps_their_pronoun(colleague: str | None, text: str) -> None:
    """Review of 30 Dec: "when your manager is back, Rizwan can confirm it" was a false statement."""
    assert by_name(text, colleague) == text


# ---------------------------------------------------------------- nothing three times running
TIME = "Our sales team will confirm the delivery time on your quotation."


def test_a_statement_is_not_repeated_under_a_bare_answer() -> None:
    """Rizu: that sentence stood in three replies in a row."""
    said = [f"Telegram it is, Rizu! {TIME}"]
    reply = f"Your email is saved. {TIME} Where should we deliver it?"
    left = "Your email is saved. Where should we deliver it?"
    assert not_again(reply, said) == left
    # a reply never ends up empty, and other figures are another statement
    assert not_again(f"{TIME} Which size?", said) == f"{TIME} Which size?"
    assert not_again(reply, [f"{TIME[:-1]} of 9 units."]) == reply


@pytest.mark.parametrize(
    ("said", "bare"),
    [
        ("rizu.pots76@gmail.com", True),
        ("+971 50 123 4567", True),
        ("it's rizu.pots76@gmail.com", True),
        ("ravi@buyers.ae, and please tell me how fast you ship", False),
        (  # an email with its signature
            "Kindly advise how soon the goods can reach us in Doha.\n\nBest regards,\nRavi Menon\n"
            "Buyers Trading LLC\n+971 50 123 4567",
            False,
        ),
        ("when?", False),
        ("ok", False),
    ],
)
def test_only_a_bare_address_or_number_hears_nothing_twice(said: str, bare: bool) -> None:
    """Review of 30 Dec: a question answered with the sentence of before lost its answer."""
    assert _only_an_address(said) is bare


@pytest.mark.parametrize(
    ("said", "left"),
    [
        ("Our best offer for the 8325 is AED 309.67.", "Our offer for the 8325 is AED 309.67."),
        ("It is our best and final price.", "It is our price."),
        (
            "That's the best we can do. Shall I prepare the final quotation?",
            "That's what we can do. Shall I prepare the final quotation?",
        ),
    ],
)
def test_an_offer_never_calls_itself_the_best(said: str, left: str) -> None:
    """Omid: "our best offer" was the first of several moves."""
    assert not_the_best(said) == left


def test_the_introduction_comes_before_telegram_it_is() -> None:
    intro = "I'm Zara, Arifa Pack's AI assistant!"
    assert with_intro_line("Telegram it is! Thank you, Sara.", intro) == (
        f"{intro} Telegram it is! Thank you, Sara."
    )
    assert with_intro_line("Hello Sara! Noted.", intro) == f"Hello Sara! {intro} Noted."


# ---------------------------------------------------------------- one question a reply, and nothing announced
CHANNEL = "Where would you like the quotation sent: WhatsApp, email, or Telegram?"


async def test_the_contact_check_waits_for_what_the_order_needs() -> None:
    """Lena: "Where would you like the quotation sent?" and "Is everything correct?" in one message."""
    gw = asked(DealStage.NEW)
    contact = gw.deal.contact.model_copy(update={"preferred_channel": None, "name": "Lena"})
    gw.deal = gw.deal.model_copy(update={"contact": contact, "missing_fields": ("preferred_channel",)})
    gw.check = ContactCheckView(details=DETAILS)
    text, _ = await finished(gw, f"Lovely, thank you! {CHANNEL} Email is the easiest.")
    assert text.count("?") == 1 and CHANNEL in text and "contact_check" not in names(gw)


async def test_the_check_replaces_every_question_the_order_does_not_need() -> None:
    gw = quoted(state="confirmed")
    gw.deal = gw.deal.model_copy(update={"agreement": None})
    gw.check = ContactCheckView(details=DETAILS)
    text, _ = await finished(gw, "Noted!", script=())
    assert text.startswith("Noted!\n\n") and text.count("?") == 1 and "Ahmed Khan" in text


@pytest.mark.parametrize(
    ("said", "left"),
    [
        (
            "Email it is! Once you confirm the address shown below, the quotation goes out straight away.",
            "Email it is!",
        ),
        ("The address below is wrong.", "The address below is wrong."),  # never an empty reply
        (  # review of 30 Dec: the sentence that explains the link, and the link itself, were cut
            "Thank you, Ahmed! With your details saved, just tap the link below:\nhttps://t.me/x?start=a",
            "Thank you, Ahmed! With your details saved, just tap the link below:\nhttps://t.me/x?start=a",
        ),
        ("I saved your email under this enquiry. Ok?", "I saved your email under this enquiry. Ok?"),
        ("Noted, by email.", "Noted, by email."),
    ],
)
def test_no_address_is_announced_that_is_not_there(said: str, left: str) -> None:
    assert without_details_below(said) == left


async def test_who_chose_email_needs_no_copy_by_email() -> None:
    """Dina: "send the quotation by email please" - "once you confirm the address shown below ...", and none was."""
    assert quote_by_email_too.coroutine is not None
    gw = asked(DealStage.NEW)
    chosen = gw.deal.contact.model_copy(update={"preferred_channel": "email"})
    gw.deal = gw.deal.model_copy(update={"contact": chosen})
    _, ctx = turn(gw)
    told = await quote_by_email_too.coroutine(SimpleNamespace(context=ctx))
    assert "goes there by itself" in told and "quote_by_email_too" not in names(gw)

    # review of 30 Dec: the quotation is out, and "email it to me please" was answered with "nothing to do"
    gw = quoted()
    gw.deal = gw.deal.model_copy(update={"contact": chosen})
    _, ctx = turn(gw)
    await quote_by_email_too.coroutine(SimpleNamespace(context=ctx))
    assert "quote_by_email_too" in names(gw)
    gw = asked(DealStage.NEW)  # and without an address the CRM says so
    gw.deal = gw.deal.model_copy(update={"contact": chosen.model_copy(update={"has_email": False})})
    _, ctx = turn(gw)
    await quote_by_email_too.coroutine(SimpleNamespace(context=ctx))
    assert "quote_by_email_too" in names(gw)

    gw = asked(DealStage.NEW)
    gw.email_copy = "unconfirmed"
    _, ctx = turn(gw)
    told = await quote_by_email_too.coroutine(SimpleNamespace(context=ctx))
    assert "once our team approved the quotation and they confirmed it" in told
    gw = quoted()
    gw.email_copy = "unconfirmed"
    _, ctx = turn(gw)
    assert "as soon as they confirm it" in await quote_by_email_too.coroutine(SimpleNamespace(context=ctx))


async def test_after_no_go_on_the_order_waits_for_their_yes_again() -> None:
    """Nadia: "Do you want us to stop messaging you here?" - "no, go on" - and we asked about a lid instead."""
    stop = PROMPTS.phrase(Phrase.STOP_CONFIRM, "en")
    gw = quoted(state="shown", asks=1)
    text, _ = await finished(
        gw,
        "Let's keep going! Would you like a lid?",
        f"Here are the terms:\n\n{FINAL_ASKS}",
        stop,
        buyer="no, go on",
    )
    assert text.startswith("Let's keep going!") and text.endswith(FINAL_ASKS) and "lid" not in text
    assert names(gw) == ["read_back_terms"]

    # review of 30 Dec: "no, go on. And I need it by 20 December", which has passed: our question goes first
    gw = quoted(state="shown", asks=1)
    ask = "That date has passed. By which date do you need it?"
    text, _ = await finished(gw, ask, stop, buyer="no, go on, by 20 December", log={"ask_again": True})
    assert text == ask and names(gw) == []
    # a deal closed meanwhile shows no terms, and the reply is never empty
    gw = quoted(state="shown", asks=1)
    gw.deal = gw.deal.model_copy(update={"stage": DealStage.LOST})
    text, _ = await finished(gw, "What would you like to pick up again?", stop, buyer="no, it's fine")
    assert text and "read_back_terms" not in names(gw)


# ---------------------------------------------------------------- above the summary
def _graph(*said: str, read: BuyerAsk) -> Any:
    return build_deal_graph(
        ModelSet(ScriptedChatModel(script=list(said))), ModelSet(ScriptedChatModel(script=[read]))
    )


@pytest.mark.parametrize(
    ("written", "kept"),
    [
        ("Thank you, Sara! Your final quotation is being prepared now, and it will reach you here.", False),
        ("Great, Rizu! Here are the terms for your 10 aluminium pots.", False),  # 100 units of 500
        ("நன்றி! உங்கள் இறுதி விலைப்புள்ளி இப்போது தயாராகிறது.", False),  # the same in Tamil, Sinhala, Arabic
        ("ස්තුතියි! ඔබේ අවසාන මිල ගණන් දැන් සූදානම් වේ.", False),
        ("شكراً! يتم الآن إعداد عرض الأسعار النهائي.", False),
        ("Wonderful, that makes my day!", True),
    ],
)
async def test_the_line_above_the_summary_says_nothing_wrong(written: str, kept: bool) -> None:
    gw = quoted()
    ours = gw.deal.order.lines[0].unit_price if gw.deal.order is not None else None
    gw.verdicts = [
        CounterVerdict(
            kind=CounterVerdictKind.ACCEPT, offer_unit_price=ours, currency="AED", concessions_left=0
        )
    ]
    gw.deal = gw.deal.model_copy(update={"latest_offer": ours})
    _, ctx = turn(gw, channel="telegram")
    graph = _graph(written, read=BuyerAsk(intent="accept"))
    out = await graph.ainvoke({"text": "ok i take it", "history": []}, context=ctx)
    fixed = Summary.of(ctx.prompts, "en", ctx.deal, "telegram").agreed()
    assert out["reply"] == (written if kept else fixed)


async def test_what_our_team_changed_is_said_before_the_next_yes() -> None:
    """Sara: the summary said 13 units, our salesperson made it 14, and she said yes to it."""
    ours = (Changed(field="quantity", now="14 units (14,000 pcs)", was="13 units (13,000 pcs)"),)
    said = "Our team updated your order, Omar: 14 units instead of 13. Here is how it stands now:"
    gw = quoted(by_our_team=ours)
    ask = quoted().deal.order
    assert ask is not None and gw.deal.order is not None
    price = gw.deal.order.lines[0].unit_price
    gw.verdicts = [
        CounterVerdict(
            kind=CounterVerdictKind.ACCEPT, offer_unit_price=price, currency="AED", concessions_left=0
        )
    ]
    gw.deal = gw.deal.model_copy(update={"latest_offer": price})
    _, ctx = turn(gw, channel="telegram")
    out = await _graph(read=BuyerAsk(intent="accept")).ainvoke({"text": "yes", "history": []}, context=ctx)
    assert out["reply"].startswith(said)

    # the same before the first quotation
    text, _ = await finished(asked(order={"by_our_team": ours}), "Of course.")
    assert said in text and text.endswith(FIRST_ASKS) and "Please note" not in text


NOTE = "Please note, our team updated your order: "
OURS = (Changed(field="quantity", now="14 units (14,000 pcs)", was="13 units (13,000 pcs)"),)


async def test_what_our_team_changed_stands_above_the_question_on_every_way_to_the_summary() -> None:
    """Review of 30 Dec: it was lost beside the buyer's own change, in an overview and under the enquiry in full."""
    line = "Done, Omar! I changed the delivery date to 20 January 2027. Here are the updated terms:"
    said = f"{NOTE}14 units instead of 13."
    for log in (
        {"show_order": "confirm", "order_line": line, "order_values": ("20 January 2027",)},
        {"show_order": "confirm", "order_line": "Here is your order as it stands now, Omar:"},
    ):
        text, _ = await finished(quoted(by_our_team=OURS), log["order_line"], log=log)
        assert text.startswith(log["order_line"]) and text.endswith(f"{said}\n\n{FINAL_ASKS}")
        assert text.count("instead of 13") == 1
    waits = quoted(by_our_team=OURS, waiting=("delivery place: Doha, Qatar",), complete=False)
    waits.refuse["read_back_terms"] = "order_not_ready"
    overview = {"show_order": "overview", "order_line": "Here is your order as it stands now, Omar:"}
    text, _ = await finished(waits, overview["order_line"], log=overview)
    assert said in text and FINAL_ASKS not in text
    text, _ = await finished(asked(order={"by_our_team": OURS}), "Welcome, Omar!", listed=True)
    assert text == f"Welcome, Omar!\n\n{said}\n\n{FIRST_ASKS}"
    text, _ = await finished(quoted(), "Of course.", log={"show_order": "confirm"})
    assert NOTE not in text


def test_what_our_team_changed_in_words() -> None:
    gw = quoted()
    order = gw.deal.order
    assert order is not None
    two = (order.lines[0], order.lines[0].model_copy(update={"description": "8325 lid (LID-01-X)"}))

    def note(*changes: Changed, language: str = "en", lines: tuple[OrderLineView, ...] = two) -> str:
        summary = Summary.of(PROMPTS, language, gw.deal, "telegram")
        now = order.model_copy(update={"lines": lines, "by_our_team": changes})  # type: ignore[union-attr]
        return summary.team_note(now)

    fewer = OURS[0].model_copy(update={"line_no": 2})  # before the quotation the lines have no number
    unnumbered = tuple(ln.model_copy(update={"line_no": None}) for ln in two)
    assert note(fewer, lines=unnumbered) == f"{NOTE}14 units of 8325 lid instead of 13."
    dearer = Changed(field="unit_price", now="AED 140.00 per unit", was="AED 104.00 per unit")
    assert note(dearer) == f"{NOTE}the price is now AED 140.00 per unit instead of AED 104.00 per unit."
    of_lids = dearer.model_copy(update={"line_no": 2})
    assert "the price of 8325 lid is now AED 140.00" in note(of_lids, lines=unnumbered)
    alone = dearer.model_copy(update={"was": None})  # another product: nothing to compare with
    assert note(alone) == f"{NOTE}AED 140.00 per unit."
    gone, new = Changed(field="removed", now="8325 lid"), Changed(field="added", now="5 units of Oval tray")
    way = Changed(field="collection", now="collection from our factory")
    assert note(gone, new, way) == (
        f"{NOTE}8325 lid taken off, 5 units of Oval tray added and you collect it from our Ajman factory."
    )
    for language, words in {"ar": "بدون", "hi": "हटाया", "ta": "நீக்க", "zh": "移除", "si": "ඉවත්"}.items():
        said = note(gone, language=language)
        assert words in said and "8325 lid" in said
    assert note() == ""


@pytest.mark.parametrize(
    ("said", "left"),
    [
        ("Noted! Your final quotation is being prepared now.", "Noted!"),
        ("Noted! We'll send the quotation once you confirm.", None),  # that is what happens
        ("The quotation includes 5% VAT.", None),
        ("好的！报价正在准备中。", "好的！"),
    ],
)
def test_no_quotation_is_on_its_way_above_the_question(said: str, left: str | None) -> None:
    assert without_early_quotation(said) == (left or said)


async def test_the_first_quotation_is_on_its_way_all_the_same() -> None:
    """Decision 12: it never waits for their yes, so our words may say so."""
    text, _ = await finished(asked(), "Lovely, your quotation is on its way to our team.")
    assert text.startswith("Lovely, your quotation is on its way to our team.")
    text, _ = await finished(
        quoted(), "Lovely, your quotation is being prepared.", log={"show_order": "confirm"}
    )
    assert "being prepared" not in text


# ---------------------------------------------------------------- the price talk
async def test_the_crm_hears_when_the_buyer_wrote_it() -> None:
    """Nadia: "we order every month" was written before she had read our 336, and the AI gave in to her 300."""
    gw = quoted()
    v = CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=D("120.00"),
        currency="AED",
        concessions_left=0,
        reason="offer_not_read",
        pieces_per_unit=500,
    )
    gw.verdicts = [v]
    at = datetime(2026, 12, 30, 9, tzinfo=UTC)
    _, ctx = turn(gw, channel="telegram", said_at=at)
    fast = ScriptedChatModel(script=["Lovely! Our best offer is AED 120.00 per unit of 500 pcs. Shall we?"])
    read = BuyerAsk(intent="counter", ask_unit_price=D("110.00"), price_per="unit", basis="repeat_order")
    graph = build_deal_graph(ModelSet(fast), ModelSet(ScriptedChatModel(script=[read])))
    out = await graph.ainvoke({"text": "we order every month", "history": []}, context=ctx)
    assert gw.said_at == [at]
    assert out["reply"] == "Lovely! Our offer is AED 120.00 per unit of 500 pcs. Shall we?"
    prompt = str(fast.calls[0][0].content)
    assert "before they had read our offer" in prompt and "Our price stays exactly AED 120.00" in prompt


@pytest.mark.parametrize(
    ("reply", "stage", "kept"),
    [
        ("I've noted your target for the lids too, Lena.", DealStage.QUALIFIED, True),
        ("Prices come on the quotation.", DealStage.QUALIFIED, False),
        ("I've noted your target.", DealStage.NEGOTIATION, False),  # the CRM weighs it then
        # review of 30 Dec: no price was named, and our salesperson read that one was
        ("I've noted 12 units, and the price comes with your quotation!", DealStage.QUALIFIED, False),
        ("Please note that our price is without VAT.", DealStage.QUALIFIED, False),
    ],
)
async def test_a_price_named_before_the_quotation_is_kept(reply: str, stage: DealStage, kept: bool) -> None:
    """Lena: "can you do 0.30 per piece?" - "I'll keep your target in mind", and it was nowhere."""
    gw = asked(stage)
    svc, ctx = turn(gw)
    await svc._keep_price_wish(ctx, "and 200 for the lids", reply)
    assert [n for n in gw.notes if "and 200 for the lids" in n] == (gw.notes if kept else [])
    assert len(gw.notes) == (1 if kept else 0)
    await svc._keep_price_wish(ctx, "ok", reply)  # said once more, to a message without a figure
    assert len(gw.notes) == (1 if kept else 0)


# ---------------------------------------------------------------- which item it is
WEBSITE = "[web_chat] We: A plain round finish or a gold one? | [web_chat] Buyer: standard round"
POTS = (
    VariantView(
        sku="34POT-01",
        description="34 ALU POT ROUND",
        packing="2*38 PCS",
        unit="pcs",
        availability="made_to_order",
    ),
    VariantView(
        sku="34POT-02",
        description="34 ALU POT ROUND GOLD",
        packing="2*38 PCS",
        unit="pcs",
        availability="made_to_order",
    ),
)


def _pots(**update: Any) -> FakeCrmGateway:
    gw = asked(DealStage.NEW, product_sku=None, product_text="Aluminium Pot & Lid, ref L", **update)
    gw.deal = gw.deal.model_copy(update={"missing_fields": ("product_details",)})
    return gw


async def test_the_choice_made_on_the_website_counts_on_telegram() -> None:
    """Rizu: "standard round" was said on the website; on Telegram the AI saved the plain round pot and was refused,
    and later nobody knew which one it was."""
    gw = _pots()
    model = ScriptedChatModel(script=[ProductChoice(chosen=True)])
    _, ctx = turn(gw, other_channels=WEBSITE, specialist_model=ModelSet(model))
    patch = RequirementPatch(product_sku="POT-ROUND", product_text="pot")
    saved, asks = await only_chosen(ctx, patch, {"messages": [HumanMessage("dubai, next week saturday")]})
    assert saved.product_sku == "POT-ROUND" and asks is None
    assert "standard round" in str(model.calls[0][-1].content)

    gw = _pots(spec={"website_product": "pot-34"})
    gw.variants = {"pot-34": POTS}
    svc, ctx = turn(gw, ItemRead(code="34POT-01"), other_channels=WEBSITE)
    await svc._items_read(ctx, gw.deal, "what is the price?")
    prompt = str(svc.runner.models.for_tier("smart").primary.calls[0][-1].content)  # type: ignore[arg-type, attr-defined]
    assert "standard round" in prompt
    patches = [c[1] for c in gw.calls if c[0] == "update_requirement"]
    assert [p.product_sku for p in patches] == ["34POT-01"]


LISTED = (
    "- 34 ALU POT ROUND; sold by the unit: 1 unit = 2*38 PCS (76 pcs); available; item code 34POT-01\n"
    "- 34 ALU POT ROUND GOLD; sold by the unit: 1 unit = 2*38 PCS (76 pcs); available; item code 34POT-02\n"
    "Talk about quantity in the item's unit only."
)


async def test_the_choice_is_read_with_the_names_of_our_items() -> None:
    """Rizu (fourth round): "standard round" was no choice of "(item 34POT-01)" in four messages running, and the AI
    searched the catalogue again in each: 38 seconds for one reply."""

    async def read(gw: FakeCrmGateway, sku: str, *more: Any, **ctx_: Any) -> tuple[str | None, str]:
        model = ScriptedChatModel(script=[ProductChoice(chosen=True)])
        _, ctx = turn(gw, specialist_model=ModelSet(model), **ctx_)
        messages = [
            HumanMessage("a L size"),
            AIMessage("Silver or gold?"),
            HumanMessage("standard round"),
            *more,
        ]
        saved, _ = await only_chosen(ctx, RequirementPatch(product_sku=sku), {"messages": messages})
        return saved.product_sku, str(model.calls[0][0].content) if model.calls else ""

    tool = ToolMessage(LISTED, tool_call_id="1")
    sku, prompt = await read(_pots(), "34POT-01", tool)
    assert sku == "34POT-01"
    assert "34 ALU POT ROUND (item 34POT-01; this product also comes as: 34 ALU POT ROUND GOLD)" in prompt
    # the website's product, by the site map; and nothing is read when the line has it already
    pot = ManifestProduct(id="pot-34", ref="L", name="Aluminium Pot & Lid", family="pots")
    site = SiteManifest(revision=1, built_at=datetime(2026, 12, 30, tzinfo=UTC), products=(pot,))
    _, prompt = await read(_pots(), "pot-34", manifest=site)
    assert "Aluminium Pot & Lid, L (item pot-34)" in prompt
    assert await read(_pots(spec={"website_product": "pot-34"}), "pot-34", manifest=site) == ("pot-34", "")
    _, prompt = await read(_pots(), "34POT-09", tool)
    assert "(item 34POT-09)" in prompt


@pytest.mark.parametrize(
    ("text", "lately", "asks"),
    [
        ("an aluminium container", (), True),
        ("8325 lid", (), False),  # the number is there: that item is ours to find
        (
            "30 cm foil njm",
            ("Which one do you need: the standard Aluminium Foil 30 cm or the Blue Line?",),
            False,
        ),
        ("30 cm foil njm", ("Which city should we deliver to?",), True),
        # review of 30 Dec: a question for the quantity names the product too, and is no "which one?"
        ("aluminium containers", ("How many units of the aluminium containers do you need?",), True),
    ],
)
def test_which_item_is_asked_once_and_never_for_a_model_number(
    text: str, lately: tuple[str, ...], asks: bool
) -> None:
    gw = asked(DealStage.NEW, product_sku=None, product_text=text)
    gw.deal = gw.deal.model_copy(update={"missing_fields": ("product_details",)})
    svc, ctx = turn(gw, asked_lately=lately)
    question = svc._which_item(ctx, gw.deal, [], "Noted.")
    assert (question is not None) is asks and (not asks or text in str(question))


# ---------------------------------------------------------------- the buyer's language
@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("مرحبا، أحتاج حاويات ألمنيوم 8325", "ar"),
        ("send me the final quotation", "en"),
        ("aap ka price kya hai", None),
        ("8325 aluminium container 10 units dubai", None),
        ("احتاج 8325 container with lid for 10 units", None),
        ("rizu.pots76@gmail.com", None),
        # review of 30 Dec: an Arabic buyer's address or an email's footer made them an English buyer
        ("Warehouse 12, behind the Oasis Mall and next to the ENOC station, Al Quoz, Dubai", None),
        (
            "8325 - 10 units\n\nThis email and any files transmitted with it are confidential and intended "
            "solely for the use of the individual or entity to whom they are addressed.",
            None,
        ),
        ("can you deliver to Sharjah?", "en"),
        ("I need 10 units", "en"),
    ],
)
def test_the_language_of_their_own_words(text: str, language: str | None) -> None:
    assert written_in(text) == language


async def test_the_language_they_write_in_is_on_their_record() -> None:
    """Khalid wrote Arabic on our English website: his summary, his quotation and its message came in English."""
    gw = asked(DealStage.NEW)
    svc, _ = turn(gw)
    await svc._keep_language(gw.deal, "ar")
    patches = [c[1] for c in gw.calls if c[0] == "set_contact"]
    assert patches == [ContactPatch(language="ar")]
    await svc._keep_language(gw.deal, "en")  # it says so already
    guest = gw.deal.contact.model_copy(update={"guest": True})
    await svc._keep_language(
        gw.deal.model_copy(update={"contact": guest}), "ar"
    )  # a saved buyer's own record
    assert len([c for c in gw.calls if c[0] == "set_contact"]) == 1


async def test_the_reply_goes_on_when_the_language_cannot_be_saved() -> None:
    gw = asked(DealStage.NEW)
    gw.refuse["set_contact"] = "no"
    svc, _ = turn(gw)
    await svc._keep_language(gw.deal, "ar")
    assert names(gw) == ["set_contact"]


async def test_our_own_message_last_is_no_stop_question() -> None:
    svc, _ = turn(quoted())
    stop = PROMPTS.phrase(Phrase.STOP_CONFIRM, "en")
    assert (
        svc._after_no_stop([stop]) and not svc._after_no_stop([stop, "Noted."]) and not svc._after_no_stop([])
    )
    assert not svc._after_no_stop([AIMessage("Hello!").text])
