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
    "text",
    [
        "About my other order",  # opened the About page in the middle of an enquiry (26 Dec)
        "can you call me at home?",
        "show me foil containers",
        "أرني ورق الألمنيوم",
        "where are your certificates?",
        "show me the factory film",
        "contact",
    ],
)
def test_only_a_product_number_moves_the_page_at_once(text: str) -> None:
    """#379 (26 Dec, replaces #293 / #305): families, pages and the film are the assistant's to understand; it
    moves the page with its own tools a little later."""
    assert instant_actions(text, MANIFEST) == []


def test_the_assistant_is_told_to_move_the_page_itself() -> None:
    from kx.agents.runtime.middleware import WEBSITE_GUIDE

    for words in (
        "names one of our product families",
        "start_factory_tour for the factory film",
        "no such wish",
    ):
        assert words in WEBSITE_GUIDE


def test_a_product_code_opens_the_product() -> None:
    action = one("I want product 8325")
    assert isinstance(action, ShowProduct) and action.product_id == "ac-8325" and action.view == "quick"
    assert one("AC-1 please").product_id == "ac-8325"  # type: ignore[attr-defined]


def test_the_full_reference_counts_first() -> None:
    """#380 (26 Dec): "8389 LS" opened the retail pack that is called "8389"."""
    more = (
        _product("ac-8389-e", "8389 E", "containers"),
        _product("ac-8389-ls", "8389 LS", "containers"),
        _product("sr-con-8389", "8389", "containers", "self"),
        _product("mw-500-black", "500 cc", "microwave"),
    )
    site = MANIFEST.model_copy(update={"products": (*MANIFEST.products, *more)})

    def moved(text: str) -> object:
        found = instant_actions(text, site)
        return getattr(found[0].action, "product_id", found[0].action.type) if found else None

    for text in ("8389 LS", "8389-ls", "I need the 8389LS container"):
        assert moved(text) == "ac-8389-ls"
    assert moved("8389 e") == "ac-8389-e" and moved("8389 retail pack") == "sr-con-8389"
    assert moved("8389 is what I need") == "show_family"  # three of them: the assistant asks which
    assert moved("8325 is what I need") == "ac-8325"
    assert moved("we need 500 cc") is None and moved("500 pieces") is None  # a size and a quantity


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
        "i want in email",
        "Please send me the quotation",
    ],
)
def test_no_move_without_a_clear_request(text: str) -> None:
    assert instant_actions(text, MANIFEST) == []


def test_pages_sections_and_the_film_get_their_paths() -> None:
    nav = resolve_action(Navigate(page="quality", section="documents"), MANIFEST)
    assert nav is not None and nav.resolved is not None  # type: ignore[union-attr]
    assert nav.resolved.path_ar == "/ar/quality#documents"  # type: ignore[union-attr]
    tour = resolve_action(FactoryTour(), MANIFEST)
    assert isinstance(tour, FactoryTour) and tour.resolved is not None and tour.resolved.anchor == "floor"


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
    fast = one("8325")
    slow = resolve_action(ShowProduct(product_id="ac-8325", layer="agent"), MANIFEST)
    assert slow is not None and fast.id == slow.id == intent_id(ShowProduct(product_id="ac-8325"))  # type: ignore[attr-defined]


def test_website_ids_never_reach_the_buyer() -> None:
    """WP-H4 (live website test, 15 Dec): "Aluminium Foil (foil-30)" and "the ac-8325" reached the buyer."""
    from kx.agents.site.actions import without_site_ids

    text = "We have the Aluminium Container (ac-8325) and the ac-8342 too. Which one?"
    assert without_site_ids(text, MANIFEST) == "We have the Aluminium Container and the 8342 too. Which one?"
    assert without_site_ids("Kitchen foil it is.", MANIFEST) == "Kitchen foil it is."
