"""18 Nov client decision, kept with the new CMS (D54): the CRM's product workbook is the master for product
details. When a manager applies an upload, each product's website details arrive here (event
`catalogue.product_content_changed.v1`) and are saved **as a draft**; a manager previews and publishes it in
the CMS. Photos, videos, FAQs, SEO and Arabic text are never touched by the workbook. No price exists in the
payload (`kx.core.event_payloads.ProductContentChanged`).

The website product is the one the CRM variant is linked to (`cms_product_id`, D61); a variant linked to no
website product is skipped (an ERP packing variant never becomes a website product of its own). A link to a
product the CMS does not have yet creates that product as a draft; its family is the workbook's category code
when that names a family, else the editor picks one before publishing.
"""

from __future__ import annotations

import re
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.cms._shared.localized import BASE_LOCALE
from kx.cms.content.schemas import move_legacy_packing
from kx.cms.content.service import ContentService
from kx.cms.models import Document, Version
from kx.core.event_payloads import ErpPackingsChanged, ProductContentChanged

ACTOR: Final = "system:product-workbook"
ERP_ACTOR: Final = "system:erp-import"
_SPEC_FIELDS: Final = {
    "material": "material",
    "capacity": "capacity",
    "dimensions": "dimensions",
    "thickness": "thickness",
    "colours": "colours",
    "lidOptions": "lid_options",
    "units_per_carton": "units_per_carton",  # #284 (16 Dec): the CRM product's units per shipping carton
}


def slug(code: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", code.lower()).strip("-")[:120] or "product"


async def _find(s: AsyncSession, key: str) -> tuple[Document, dict[str, Any]] | None:
    """The website product with this id (its open draft if there is one, else its live version)."""
    rows = await s.execute(
        select(Document, Version)
        .join(Version, Version.document_id == Document.id)
        .where(Document.collection == "products", Document.key == key.strip().lower())
        .where(Version.status != "archived")
        .order_by(Version.number.desc())
        .limit(1)
    )
    row = rows.first()
    return (row[0], row[1].data) if row else None


def packing_text(packings: list[str]) -> str:
    """`1*1000 PCS` -> "1 x 1000 pcs" (the website's packing text); several packings joined with " / "."""

    def one(p: str) -> str:
        m = re.match(r"^\s*([\d.]+)\s*[*xX]\s*([\d.]+)\s*([A-Za-z]+)", p)
        return f"{m.group(1)} x {m.group(2)} {m.group(3).lower()}" if m else p.strip().lower()

    return " / ".join(one(p) for p in packings)[:80]


async def save_erp_packings(
    s: AsyncSession, content: ErpPackingsChanged, service: ContentService
) -> str | None:
    """4 Dec (the owner: "after the ERP import the CMS is not updated"): the ERP's packings of a website
    product saved as a DRAFT of its packing text (`specs.pieces_per_carton`, #353; it was `qty`); a manager
    previews and publishes it. Nothing is
    created (an ERP item never becomes a website product) and nothing is saved when the text is the same.
    Returns the document key when a draft was saved."""
    found = await _find(s, content.cms_product_id)
    if found is None or not content.packings:
        return None
    doc_key, data = found[0].key, dict(found[1])
    en: dict[str, Any] = move_legacy_packing("products", dict(data.get(BASE_LOCALE, {})))
    specs = dict(en.get("specs") or {})
    text = packing_text(content.packings)
    if specs.get("pieces_per_carton") == text:
        return None
    specs["pieces_per_carton"] = text
    en["specs"] = specs
    data[BASE_LOCALE] = en
    doc = await service.get(s, "products", doc_key)
    revision = doc.draft.revision if doc and doc.draft else None
    await service.save_draft(s, "products", doc_key, data, actor=ERP_ACTOR, revision=revision)
    return doc_key


async def save_product_draft(
    s: AsyncSession, content: ProductContentChanged, service: ContentService
) -> tuple[str, bool] | None:
    """(document key, created?) after saving the workbook's details into the website product's draft; None
    when the CRM variant is linked to no website product (an ERP packing variant never becomes a product
    page)."""
    if not content.cms_product_id:
        return None
    found = await _find(s, content.cms_product_id)
    created = found is None
    key = found[0].key if found else slug(content.cms_product_id)
    data: dict[str, Any] = dict(found[1]) if found else {}
    en: dict[str, Any] = move_legacy_packing("products", dict(data.get(BASE_LOCALE, {})))
    if created:  # 29 Dec: "ERP_FOR_SALE" is no family id, so 11 new ERP items never became a draft
        en.update({"ref": content.code[:40], "family": slug(content.category_code or "")[:40]})
    en["name"] = content.name
    specs = dict(en.get("specs") or {})
    for field, value in content.fields.items():
        if field == "shortDescription":
            en["short_description"] = str(value)
        elif field == "descriptionText":
            en["description"] = str(value)
        elif field in {"customPrinting", "custom_printing"}:
            en["custom_printing"] = bool(value)
        elif field == "packing" and not specs.get("pieces_per_carton"):  # #173 / #353: "1*1000 PCS"
            specs["pieces_per_carton"] = str(value)[:80]
        elif field in _SPEC_FIELDS:
            specs[_SPEC_FIELDS[field]] = str(value)
    for field in content.cleared:
        if field == "shortDescription":
            en.pop("short_description", None)
        elif field == "descriptionText":
            en.pop("description", None)
        elif field in _SPEC_FIELDS:
            specs.pop(_SPEC_FIELDS[field], None)
    en["specs"] = specs
    data[BASE_LOCALE] = en
    doc = (await service.get(s, "products", key)) if not created else None
    revision = doc.draft.revision if doc and doc.draft else None
    await service.save_draft(s, "products", key, data, actor=ACTOR, revision=revision)
    return key, created
