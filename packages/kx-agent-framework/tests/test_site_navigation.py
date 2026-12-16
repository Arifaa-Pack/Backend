"""D55 / D57: the site actions and the instant resolver (no model, no database).

Precision over recall: a wrong move is worse than no move, so most of these check that the resolver keeps
quiet when the visitor is not asking to see something."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

import pytest

from kx.agents.site.actions import resolve_action
from kx.agents.site.models import (
    AddToEnquiry,
    EnquiryFill,
    FactoryTour,
    FillEnquiry,
    Navigate,
    ScrollTo,
    ShowFamily,
    ShowProduct,
    SiteContext,
    intent_id,
)
from kx.agents.site.resolver import instant_actions
from kx.core.contracts import (
    ManifestChapter,
    ManifestFamily,
    ManifestPage,
    ManifestProduct,
    ManifestSection,
    SiteManifest,
)


def _product(
    pid: str, ref: str, family: str, rng: Literal["trade", "self"] = "trade", code: str | None = None
) -> ManifestProduct:
    return ManifestProduct(
        id=pid,
        ref=ref,
        catalogue_code=code,
        family=family,
        name=pid,
        range=rng,
        path_en=f"/products?p={pid}",
        path_ar=f"/ar/products?p={pid}",
    )


MANIFEST = SiteManifest(
    revision=7,
    built_at=datetime(2026, 11, 19, tzinfo=UTC),
    pages=(
        ManifestPage(
            key="home",
            title="Home",
            path_en="/",
            path_ar="/ar",
            sections=(
                ManifestSection(id="factory", keywords=("how it is made", "production line")),
                ManifestSection(id="floor", keywords=("factory film",)),
            ),
        ),
        ManifestPage(
            key="products",
            title="Products",
            path_en="/products",
            path_ar="/ar/products",
            sections=(ManifestSection(id="catalogue"),),
        ),
        ManifestPage(
            key="quality",
            title="Quality",
            path_en="/quality",
            path_ar="/ar/quality",
            sections=(ManifestSection(id="documents", keywords=("certificates", "iso")),),
        ),
        ManifestPage(
            key="contact",
            title="Contact",
            path_en="/contact",
            path_ar="/ar/contact",
            sections=(
                ManifestSection(id="enquiry", keywords=("enquiry",)),
                ManifestSection(id="where", keywords=("address", "directions")),
            ),
        ),
    ),
    families=(
        ManifestFamily(
            id="foil",
            name="Aluminium Foil",
            names={"en": "Aluminium Foil", "ar": "ورق الألمنيوم"},
            synonyms={"en": ("kitchen foil", "foil roll"), "ar": ("ورق قصدير",)},
            path_en="/products?family=foil",
            path_ar="/ar/products?family=foil",
        ),
        ManifestFamily(
            id="containers",
            name="Aluminium Containers",
            names={"en": "Aluminium Containers"},
            synonyms={"en": ("foil containers", "takeaway containers")},
            path_en="/products?family=containers",
            path_ar="/ar/products?family=containers",
        ),
        ManifestFamily(
            id="cling-film",
            name="Cling Film",
            names={"zh": "保鲜膜"},
            path_en="/products?family=cling-film",
            path_ar="/ar/products?family=cling-film",
        ),
    ),
    products=(
        _product("ac-8325", "8325", "containers", code="AC-1"),
        _product("ac-8342", "8342", "containers", code="AC-2"),
        _product("sr-con-8342", "8342", "containers", "self", code="ARF-8342"),
    ),
    chapters=(ManifestChapter(id="foil", title="Foil", seconds=82.8, family="foil"),),
)


def one(text: str, context: SiteContext | None = None) -> object:
    found = instant_actions(text, MANIFEST, context)
    assert len(found) == 1, (text, found)
    return found[0].action


@pytest.mark.parametrize(
    ("text", "family"),
    [
        ("show me foil containers", "containers"),
        ("kitchen foil", "foil"),
        ("Do you have takeaway containers?", "containers"),
        ("أرني ورق الألمنيوم", "foil"),
        ("ورق قصدير", "foil"),
        ("给我看保鲜膜", "cling-film"),
    ],
)
def test_family_words_in_six_languages(text: str, family: str) -> None:
    action = one(text)
    assert isinstance(action, ShowFamily) and action.family == family
    assert action.layer == "instant" and action.resolved is not None
    assert action.resolved.path_en == f"/products?family={family}"


@pytest.mark.parametrize(
    ("text", "family"),
    [
        ("foils page can you navigate", "foil"),
        ("go to the containers", "containers"),
        ("can you redirect me to aluminium foils", "foil"),
        ("i want a foil roll and can u show the product", "foil"),
    ],
)
def test_the_live_test_phrasings_move_the_page(text: str, family: str) -> None:
    """WP-H4 (live website test, 15 Dec): these moved nothing ("navigate", "redirect", plurals)."""
    action = one(text)
    assert isinstance(action, ShowFamily) and action.family == family


@pytest.mark.parametrize(
    ("text", "family"),
    [
        (
            "do you have aluminium containers for biryani takeaway, we need about 20,000 a month?",
            "containers",
        ),
        ("we are a catering company looking for kitchen foil rolls for our branches in Dubai", "foil"),
    ],
)
def test_naming_a_family_is_enough_at_any_length(text: str, family: str) -> None:
    """#293 / #305 (15-16 Dec): whenever the visitor names a product family, the page opens it while the AI
    answers; no "show me" word and no short-message limit."""
    action = one(text)
    assert isinstance(action, ShowFamily) and action.family == family


def test_a_product_code_opens_the_product() -> None:
    action = one("I want product 8325")
    assert isinstance(action, ShowProduct) and action.product_id == "ac-8325" and action.view == "quick"
    assert one("AC-1 please").product_id == "ac-8325"  # type: ignore[attr-defined]


def test_a_shared_reference_is_narrowed_or_left_to_the_family() -> None:
    assert one("show me 8342 retail pack").product_id == "sr-con-8342"  # type: ignore[attr-defined]
    ambiguous = one("8342")  # the trade carton and the self-range pack share it: the agent asks which
    assert isinstance(ambiguous, ShowFamily) and ambiguous.family == "containers"


@pytest.mark.parametrize(
    "text",
    [
        "what is your production capacity per month and do you hold ISO certificates for food contact items",
        "my email is buyer@example.com",
        "call me on +971 50 123 4567",
        "we need 20,000 pieces delivered to Dubai every month for our restaurants please",
        "hello",
        "",
        "i want in email",  # WP-H4 (15 Dec): a section keyword alone jumped to the contact form
        "Please send me the quotation",
    ],
)
def test_no_move_without_a_clear_request(text: str) -> None:
    assert instant_actions(text, MANIFEST) == []


def test_a_section_keyword_alone_never_moves_the_page() -> None:
    """WP-H4 (live website test, 15 Dec): the Contact page's section keywords ("email", "quotation") moved
    "i want in email" and "Please send me the quotation" to the contact form in the middle of the chat."""
    pages = tuple(
        p.model_copy(
            update={"sections": (*p.sections, ManifestSection(id="call", keywords=("email", "quotation")))}
        )
        if p.key == "contact"
        else p
        for p in MANIFEST.pages
    )
    site = MANIFEST.model_copy(update={"pages": pages})
    assert instant_actions("i want in email", site) == []
    assert instant_actions("Please send me the quotation", site) == []
    moved = instant_actions("show me where to email you", site)[0].action
    assert isinstance(moved, Navigate) and moved.page == "contact"
    named = instant_actions("contact", site)[0].action  # a page the visitor names still opens
    assert isinstance(named, Navigate) and named.page == "contact"


def test_pages_sections_and_the_film() -> None:
    nav = one("where are your certificates?")
    assert isinstance(nav, Navigate) and (nav.page, nav.section) == ("quality", "documents")
    assert nav.resolved is not None and nav.resolved.path_ar == "/ar/quality#documents"
    tour = one("show me the factory film")
    assert isinstance(tour, FactoryTour) and tour.resolved is not None and tour.resolved.anchor == "floor"


def test_already_on_that_family_does_not_move() -> None:
    here = SiteContext(page="products", family="foil", path="/products?family=foil")
    assert instant_actions("kitchen foil", MANIFEST, here) == []


def test_unknown_targets_are_dropped() -> None:
    assert resolve_action(ShowProduct(product_id="ac-9999"), MANIFEST) is None
    assert resolve_action(ShowFamily(family="bottles"), MANIFEST) is None
    assert resolve_action(Navigate(page="careers"), MANIFEST) is None
    assert resolve_action(Navigate(page="quality", section="nope"), MANIFEST) is None
    assert resolve_action(FactoryTour(chapter="painting"), MANIFEST) is None


def test_scroll_to_another_pages_section_becomes_navigate() -> None:
    action = resolve_action(ScrollTo(section="documents"), MANIFEST, SiteContext(page="home"))
    assert isinstance(action, Navigate) and action.page == "quality"
    here = resolve_action(ScrollTo(section="floor"), MANIFEST, SiteContext(page="home"))
    assert isinstance(here, ScrollTo) and here.resolved is not None and here.resolved.path_en == "/#floor"


def test_the_cms_switch_decides_page_or_quick_view() -> None:
    """#90 (1 Dec): `site.product_pages` on -> the full product page; off -> the quick view, whatever was asked."""
    action = resolve_action(ShowProduct(product_id="ac-8325", view="page"), MANIFEST)
    assert isinstance(action, ShowProduct) and action.view == "quick"  # off
    live = MANIFEST.model_copy(update={"product_pages": True})
    action = resolve_action(ShowProduct(product_id="ac-8325"), live)  # the tool and the resolver ask "quick"
    assert isinstance(action, ShowProduct) and action.view == "page"


def test_enquiry_fill_never_carries_a_price_and_keeps_known_families() -> None:
    priced = FillEnquiry(fill=EnquiryFill(message="they quoted AED 0.30 each", family=["foil"]))
    assert resolve_action(priced, MANIFEST) is None
    clean = resolve_action(
        FillEnquiry(fill=EnquiryFill(quantity="20,000 a month", family=["foil", "x"])), MANIFEST
    )
    assert isinstance(clean, FillEnquiry) and clean.fill.family == ["foil"]
    assert clean.resolved is not None and clean.resolved.anchor == "enquiry"
    add = resolve_action(AddToEnquiry(product_ids=["ac-8325", "nope", "ac-8325"]), MANIFEST)
    assert isinstance(add, AddToEnquiry) and add.product_ids == ["ac-8325"]


def test_the_same_intent_has_the_same_id_in_both_layers() -> None:
    fast = one("kitchen foil")
    slow = resolve_action(ShowFamily(family="foil", layer="agent"), MANIFEST)
    assert slow is not None and fast.id == slow.id == intent_id(ShowFamily(family="foil"))  # type: ignore[attr-defined]


def test_website_ids_never_reach_the_buyer() -> None:
    """WP-H4 (live website test, 15 Dec): "Aluminium Foil (foil-30)" and "the ac-8325" reached the buyer."""
    from kx.agents.site.actions import without_site_ids

    text = "We have the Aluminium Container (ac-8325) and the ac-8342 too. Which one?"
    assert without_site_ids(text, MANIFEST) == "We have the Aluminium Container and the 8342 too. Which one?"
    assert without_site_ids("Kitchen foil it is.", MANIFEST) == "Kitchen foil it is."
