"""What other CRM slices may use from the `catalogue` slice (ADR-0001 rule 5).

WP-D12: the quote picks the brand of an item (#109) and checks quote lines against the ERP cost (#112). Names
resolve lazily (PEP 562), so `pricing` and `catalogue` can use each other's interface without an import cycle.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kx.crm._shared.surface import resolve

if TYPE_CHECKING:
    from kx.crm.catalogue.costs import below_cost
    from kx.crm.catalogue.items import brand_label, pack_size, unit_of
    from kx.crm.catalogue.named_items import ensure_in_catalogue
    from kx.crm.catalogue.variants import offered_item, one_item
    from kx.crm.catalogue.website_gaps import website_gaps
    from kx.crm.catalogue.workbook import add_product

_EXPORTS: dict[str, str] = {
    "add_product": "kx.crm.catalogue.workbook",  # #205 (16 Dec): one product from the CRM screen
    "below_cost": "kx.crm.catalogue.costs",
    "brand_label": "kx.crm.catalogue.items",
    "ensure_in_catalogue": "kx.crm.catalogue.named_items",  # 27 Dec: a staff answer names only what we sell
    "pack_size": "kx.crm.catalogue.items",  # 4 Dec: one ERP unit in pieces / kg (units talk)
    "unit_of": "kx.crm.catalogue.items",
    "offered_item": "kx.crm.catalogue.variants",
    "one_item": "kx.crm.catalogue.variants",
    "website_gaps": "kx.crm.catalogue.website_gaps",  # #381: priced items the website does not show
}

__all__ = [
    "add_product",
    "below_cost",
    "brand_label",
    "ensure_in_catalogue",
    "offered_item",
    "one_item",
    "pack_size",
    "unit_of",
    "website_gaps",
]


def __getattr__(name: str) -> Any:
    return resolve(globals(), _EXPORTS, name)
