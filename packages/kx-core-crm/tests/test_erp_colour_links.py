"""WP-E11 / CRM-19b (#92): the ERP auto-link never puts an item under a website product of another colour.

On 2 Dec the CLEAR 1000 ML container was linked to the BLACK website product because the BLACK one was
published first: it scored 0.0 there, and a lone 0.0 was accepted. An item that names a colour now does not
fit a product whose words name a different one; an item or a product without a colour is not affected."""

from __future__ import annotations

import pytest

from kx.crm.catalogue.variants import Candidate, best_match, candidate, decide_link, fits
from kx.crm.models import Product, WebsiteProduct

CLEAR_ITEM = "1000ML PLASTIC RECTANGULAR CONTAINER CLEAR"


def _web(cms_id: str, ref: str, family: str, range_: str = "trade") -> Candidate:
    return candidate(
        WebsiteProduct(cms_id=cms_id, name=cms_id, ref=ref, family=family, range=range_, match_words=[])
    )


BLACK = _web("mw-1000-black", "1000 cc", "microwave")
CLEAR = _web("mw-1000-clear", "1000 cc", "microwave")
PLAIN = _web("mw-1000", "1000 cc", "microwave")


def test_an_item_of_one_colour_does_not_fit_a_product_of_another() -> None:
    assert fits(CLEAR_ITEM, BLACK) is None
    assert (fits(CLEAR_ITEM, CLEAR) or 0.0) > 0.0


def test_the_link_no_longer_depends_on_which_product_was_published_first() -> None:
    assert best_match(CLEAR_ITEM, [BLACK]) is None  # only BLACK published: the CLEAR item waits
    assert best_match(CLEAR_ITEM, [BLACK, CLEAR]) == "mw-1000-clear"
    assert best_match(CLEAR_ITEM, [CLEAR, BLACK]) == "mw-1000-clear"


def test_a_product_without_a_colour_still_takes_a_coloured_item() -> None:
    assert fits(CLEAR_ITEM, PLAIN) == 1.0
    assert best_match(CLEAR_ITEM, [PLAIN]) == "mw-1000"


@pytest.mark.parametrize("cands", [[BLACK], [CLEAR], [BLACK, CLEAR]])
def test_an_item_without_a_colour_is_not_rejected_by_a_coloured_product(cands: list[Candidate]) -> None:
    for c in cands:
        assert fits("1000ML PLASTIC RECTANGULAR CONTAINER", c) is not None


def test_the_colour_kept_in_brand_counts_too() -> None:
    """Cutlery keeps the colour in the ERP Brand: a WHITE spoon is not linked to the black spoon page."""
    black_spoon = _web("cut-black-spoon", "spoon", "cutlery")
    white = Product(sku="x", name="x", erp_description="PLASTIC TABLE SPOON HD", brand="WHITE")
    decision = decide_link(white, [black_spoon], {}, {"cut-black-spoon"})
    assert decision.target is None and not decision.ambiguous  # listed as missing, not as a tie


def test_an_item_naming_both_colours_fits_either() -> None:
    """A two-colour item ("BLACK BASE CLEAR LID") names the product's colour too: it is not contradicted."""
    assert fits("1000ML PLASTIC CONTAINER BLACK BASE CLEAR LID", BLACK) is not None
