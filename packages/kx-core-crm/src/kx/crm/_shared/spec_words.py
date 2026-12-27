"""What of a requirement line's `spec` a buyer may read: their own specifications, in plain words.

The CRM keeps figures of its own on the same field (packs and cartons counted, the carton plan, the website
link). #286 (16 Dec) kept them off the summary PDF; 27 Dec: the quotation line still printed "website_product:
ac-73365", because it had a second list of its own. One list now, for both.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

INTERNAL_SPEC_KEYS: Final = frozenset(
    {
        "erp_units",
        "units_pending",
        "cartons_pending",
        "website_product",
        "carton_pcs",
        "carton_units",
        "cartons",
        "carton_plan",
        "carton_source",
    }
)


def plain_spec(spec: Mapping[str, object] | None) -> tuple[tuple[str, str], ...]:
    """#286: the buyer's own specifications in plain words ("Printing: 2-colour logo"), internal keys left
    out."""
    return tuple(
        (str(k).replace("_", " ").strip().capitalize(), str(v))
        for k, v in (spec or {}).items()
        if v not in (None, "") and str(k) not in INTERNAL_SPEC_KEYS and not str(k).startswith("_")
    )
