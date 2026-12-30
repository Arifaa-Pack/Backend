"""WP-C4 (D55 / D56 / D61): the agent moves the page with checked actions, finds products in the site map,
explains variants without amounts, and asks its specialists; the site tools exist only on the website."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.router.service import route
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import available_tools, deal_facts
from kx.agents.site.models import ShowFamily, ShowProduct, SiteAction, SiteContext
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.agents.tools.site import _ask, _show, describe_variants, find_in_manifest, no_match
from kx.core.contracts import (
    AiRole,
    Channel,
    ManifestFamily,
    ManifestPage,
    ManifestProduct,
    SiteManifest,
    VariantView,
)

MANIFEST = SiteManifest(
    revision=1,
    built_at=datetime(2026, 11, 20, tzinfo=UTC),
    pages=(ManifestPage(key="home", title="Home", path_en="/", path_ar="/ar"),),
    families=(
        ManifestFamily(
            id="containers",
            name="Aluminium Containers",
            synonyms={"en": ("takeaway boxes",)},
            path_en="/products?family=containers",
            path_ar="/ar/products?family=containers",
        ),
        ManifestFamily(id="foil", name="Aluminium Foil", path_en="/products?family=foil"),
    ),
    products=(
        ManifestProduct(
            id="ac-8325",
            ref="8325",
            family="containers",
            name="Aluminium Container & Lid",
            packing="1 x 1000 pcs",
            path_en="/products?p=ac-8325",
        ),
        ManifestProduct(
            id="sr-con-8325",
            ref="8325",
            family="containers",
            name="Container retail pack",
            range="self",
            path_en="/products?p=sr-con-8325",
        ),
        ManifestProduct(
            id="foil-30",
            ref="30 cm",
            family="foil",
            name="Aluminium Foil Roll",
            path_en="/products?p=foil-30",
        ),
    ),
)


def ctx(
    channel: Channel = "web_chat",
    *,
    manifest: SiteManifest | None = MANIFEST,
    fast: bool = False,
    sent: list[SiteAction] | None = None,
) -> AgentContext:
    async def collect(action: SiteAction) -> None:
        if sent is not None:
            sent.append(action)

    model = ModelSet(ScriptedChatModel(script=["The 8325 holds 1000 ml."]))
    return AgentContext(
        deal=make_deal(),
        spec=AgentRegistry().get(AiRole.CONCIERGE),
        channel=channel,
        language="en",
        gateway=FakeCrmGateway(make_deal()),
        prompts=DefaultPromptStore(),
        site=SiteContext(page="products", path="/products") if channel.startswith("web") else None,
        manifest=manifest,
        on_action=collect,
        specialist_model=model if fast else None,
    )


async def test_an_action_is_checked_sent_once_and_never_invented() -> None:
    sent: list[SiteAction] = []
    c = ctx(sent=sent)
    assert (await _show(c, ShowProduct(product_id="ac-8325"))).startswith("Shown")
    assert "Already" in await _show(c, ShowProduct(product_id="ac-8325"))  # the same intent: once
    assert "no such" in await _show(c, ShowProduct(product_id="ac-9999"))
    assert [a.type for a in sent] == ["show_product"] and sent[0].layer == "agent"
    assert [a.id for a in c.log.site_actions] == [sent[0].id]


async def test_the_instant_layer_and_the_agent_do_not_both_move_the_page() -> None:
    sent: list[SiteAction] = []
    c = ctx(sent=sent)
    c.log.site_actions.append(ShowFamily(family="containers", layer="instant", id="x"))
    first = c.log.site_actions[0]
    from kx.agents.site.actions import resolve_action

    resolved = resolve_action(first, MANIFEST)
    assert resolved is not None
    c.log.site_actions[0] = resolved
    assert "Already" in await _show(c, ShowFamily(family="containers"))
    assert sent == []


def test_site_tools_only_on_the_website_with_a_map() -> None:
    web = available_tools(ctx("web_chat"))
    assert {"show_product", "find_products"} <= web and "ask_for_contact" not in web  # #176: no card
    assert "ask_product_specialist" not in web  # no fast model wired
    whatsapp = available_tools(ctx("whatsapp", fast=True))
    assert (
        "show_product" not in whatsapp
        and "find_products" in whatsapp
        and "ask_product_specialist" in whatsapp
    )
    assert "find_products" not in available_tools(ctx("web_chat", manifest=None))


def test_the_prompt_knows_the_page_and_how_to_move_it() -> None:
    facts = deal_facts(ctx("web_chat"))
    assert "The visitor is on the website: page products" in facts and "find_products" in facts
    assert "find_products" not in deal_facts(ctx("whatsapp"))


def test_the_website_prompt_names_only_tools_the_assistant_has() -> None:
    """Step 15 (17 Dec): the website guide still told the model to "call ask_for_contact once" and spoke of
    "the ticks on the card", a tool and a card retired on 16 Dec (#176). Every tool it names must be one
    the website assistant really has."""
    import re

    from kx.agents.runtime.middleware import WEBSITE_GUIDE

    named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", WEBSITE_GUIDE))
    assert {"show_product", "find_products", "set_contact"} <= named
    assert named <= available_tools(ctx("web_chat", fast=True))
    assert "ticks" not in WEBSITE_GUIDE


def test_every_channel_knows_the_range_from_the_site_map() -> None:
    """Live Telegram test, 3 Dec: "list the products" got no list; the fast model knew nothing of the range."""
    for channel in ("telegram", "whatsapp", "web_chat"):
        facts = deal_facts(ctx(channel))
        assert "ARIFA'S PRODUCT RANGE" in facts and "Aluminium Containers, Aluminium Foil." in facts
    assert "PRODUCT RANGE" not in deal_facts(ctx("telegram", manifest=None))  # never invented


def test_the_range_is_families_and_a_product_is_searched_before_it_is_denied() -> None:
    """Live test 17 Dec: asked for plastic containers, both models answered that Arifa makes only aluminium
    (the families' names say "Aluminium"; the plastic ones are "Microwave Products") without searching."""
    for channel in ("telegram", "whatsapp", "web_chat"):
        assert "before telling a buyer we do not make or sell something, search for it first" in deal_facts(
            ctx(channel)
        )


def test_a_later_reply_is_told_not_to_greet_again() -> None:
    """Live Telegram test, 3 Dec: the fast model began its third reply with "Hello again"."""
    c = ctx("telegram")
    assert "already greeted" not in deal_facts(c)
    c.replied_before = True
    assert "You have already greeted this buyer" in deal_facts(c)


def test_find_products_by_reference_family_words_and_family() -> None:
    first = find_in_manifest(MANIFEST, "do you have 8325?")
    assert [p.id for p, _ in first][:2] == ["ac-8325", "sr-con-8325"]  # trade first, then the retail pack
    assert find_in_manifest(MANIFEST, "takeaway boxes")[0][0].family == "containers"
    assert [p.id for p, _ in find_in_manifest(MANIFEST, "anything", family="foil")] == ["foil-30"]
    assert find_in_manifest(MANIFEST, "bottles") == []
    # 30 Dec (live check): the family by its name, as our own answer lists it, found nothing
    named = find_in_manifest(MANIFEST, "roll", family="Aluminium Foil")
    assert [p.id for p, _ in named] == ["foil-30"]
    assert find_in_manifest(MANIFEST, "8325", family="takeaway things")[0][0].id == "ac-8325"


def test_a_word_in_the_product_name_beats_a_family_synonym() -> None:
    """Live Telegram test, 3 Dec: the containers' synonyms include "foil container", so every container tied
    with the foil rolls (retail packs, sorted last) and a buyer asking for foil was shown only containers."""
    containers = ManifestFamily(
        id="containers",
        name="Aluminium Containers",
        synonyms={"en": ("foil container", "takeaway boxes")},
        path_en="/products?family=containers",
    )
    boxes = tuple(
        ManifestProduct(
            id=f"ac-{n}", ref=str(n), family="containers", name="Aluminium Container", path_en=f"/p?{n}"
        )
        for n in range(8300, 8320)
    )
    roll = ManifestProduct(
        id="foil-45", ref="45 cm", family="foil", name="Aluminium Foil", range="self", path_en="/p?f"
    )
    manifest = MANIFEST.model_copy(
        update={"families": (containers, MANIFEST.families[1]), "products": (*boxes, roll)}
    )
    for query in ("foil", "aluminium foil", "foil roll"):
        assert find_in_manifest(manifest, query)[0][0].id == "foil-45", query
    assert find_in_manifest(manifest, "Aluminium Container 8305")[0][0].id == "ac-8305"
    assert find_in_manifest(manifest, "foil container")[0][0].family == "containers"


def test_a_general_word_gets_the_range_not_a_failed_search() -> None:
    """Live Telegram test, 3 Dec: "list the products" became a search for "packaging" and the buyer read
    "I couldn't find a match for the general word 'packaging'"."""
    text = no_match(MANIFEST)
    assert "Aluminium Containers, Aluminium Foil" in text
    assert "Never say that you searched or that nothing matched" in text


def test_variants_are_described_without_any_amount() -> None:
    text = describe_variants(
        (
            VariantView(
                sku="A",
                description="8325 ALUMINIUM CONTAINER",
                packing="1*1000 PCS",
                unit="pcs",
                availability="in_stock",
                moq=5000,
                quantity_breaks=(Decimal(10_000),),
            ),
            VariantView(
                sku="B",
                description="8325 LID",
                packing="1*1000 PCS",
                unit="pcs",
                availability="made_to_order",
                quotable=False,
            ),
        )
    )
    assert "available" in text and "better pricing from 10,000" in text and "minimum order 5,000" in text
    assert "made to order" in text and "the sales team prices it" in text and "AED" not in text
    assert "limited" not in text and "stock" not in text.replace("stock level", "")  # #91: never a level


def test_an_item_the_erp_never_listed_is_described_without_a_stock_word() -> None:
    """#91: "unknown" says nothing about stock (it used to raise KeyError and break the tool)."""
    text = describe_variants(
        (
            VariantView(
                sku="C", description="8342 LID", packing="1*1000 PCS", unit="pcs", availability="unknown"
            ),
        )
    )
    assert text.startswith("- 8342 LID; sold by the unit: 1 unit = 1*1000 PCS (1,000 pcs); item code C\n")
    assert "made to order" not in text.split("\n")[0]
    # live test 2 Dec: the AI saves the exact item by its code (D68 full qualification), never says the code
    assert "product_sku = its item code" in text and "never say it to the buyer" in text


async def test_a_specialist_answers_the_assistant_from_approved_facts_only() -> None:
    c = ctx(fast=True)
    answer = await _ask(c, "product", "what does the 8325 hold?")
    assert answer.startswith("product specialist (for you, not the buyer") and "1000 ml" in answer
    assert c.log.input_tokens > 0  # metered on the same run (D34 spend cap)
    nothing = await _ask(ctx(fast=True, manifest=None), "manufacturing", "how many machines?")
    assert nothing.startswith("Not in our approved content")  # no facts: no model call, no guess


@pytest.mark.parametrize(
    "text",
    [
        "what is the capacity of the 8325 container?",
        "هل عندكم حاويات ألمنيوم مع غطاء؟",
        "what is your monthly production capacity?",
        "كم السعر؟",
    ],
)
def test_no_word_list_picks_the_role_before_a_quote(text: str) -> None:
    """#301 (16 Dec): Arifa's router words are gone (they picked the product or manufacturing role). Before a
    quote the qualifying role answers every message; it reads the question itself and asks the product or
    manufacturing specialist when it needs one (D56)."""
    deal = make_deal(missing=["quantity"])
    rt = route(deal)
    assert (
        rt.role is AiRole.LEAD_QUALIFICATION
        and "ask_product_specialist" in AgentRegistry().get(rt.role).tools
    )
    assert text  # the buyer's words play no part in the route
