"""19 Dec final live test: the quote line the buyer reads names only what they asked for.

The e-mail buyer's locked-order line and quote PDF read "650ML ... (650ML-01-ARF-1X500-PCS) — erp_units: 100":
the CRM's own bookkeeping on the requirement (ERP units, cartons) was printed as if it were a buyer's spec.
"""

from __future__ import annotations

from kx.crm.models import DealRequirement, Product
from kx.crm.pricing.service import _describe


def _product() -> Product:
    return Product(name="650ML PLASTIC RECTANGULAR CONTAINER CLEAR", sku="650ML-01-ARF-1X500-PCS")


def test_the_crms_own_keys_are_never_printed() -> None:
    req = DealRequirement(
        spec={"erp_units": "100", "carton_pcs": 500, "carton_plan": "x", "_cms_proposed": True}
    )
    assert _describe(_product(), req) == "650ML PLASTIC RECTANGULAR CONTAINER CLEAR (650ML-01-ARF-1X500-PCS)"


def test_the_buyers_own_spec_stays_on_the_line() -> None:
    req = DealRequirement(spec={"erp_units": "100", "printing": "2 colours", "logo_position": "centre"})
    assert _describe(_product(), req) == (
        "650ML PLASTIC RECTANGULAR CONTAINER CLEAR (650ML-01-ARF-1X500-PCS) — logo_position: centre, printing: 2 colours"
    )


def test_no_spec_at_all() -> None:
    assert _describe(_product(), DealRequirement(spec=None)).endswith("(650ML-01-ARF-1X500-PCS)")
