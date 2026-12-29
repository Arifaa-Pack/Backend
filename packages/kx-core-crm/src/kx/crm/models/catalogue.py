"""Catalogue and cost inputs: products, cost recipes, material rates, FX, freight lanes, margin rules.

Everything here is MD/manager data. None of it may reach the AI (see kx.crm.gateway.DealContext).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CHAR, Boolean, ColumnElement, Date, Integer, Numeric, SmallInteger, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kx.crm.models.base import (
    DB_DEFAULT,
    TOUCHED,
    TZ,
    Base,
    Money,
    Pct,
    SoftDeleted,
    UnitPrice,
    created_at,
    ref,
    updated_at,
    uuid_pk,
)


class ProductCategory(Base):
    __tablename__ = "product_categories"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    # D6 shortcut: minimum = list price less this %, unless the tier sets its own minimum
    min_discount_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))


class Material(Base):
    __tablename__ = "materials"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(Text, default="kg")
    currency: Mapped[str] = mapped_column(CHAR(3), default="AED")


class Product(SoftDeleted, Base):
    __tablename__ = "products"
    __mapper_args__ = TOUCHED

    id: Mapped[uuid.UUID] = uuid_pk()
    sku: Mapped[str] = mapped_column(Text, unique=True)
    cms_product_id: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    category_code: Mapped[str] = mapped_column(ref("product_categories.code"))
    unit: Mapped[str] = mapped_column(Text, default="pcs")
    moq: Mapped[int | None] = mapped_column(Integer)
    carton_qty: Mapped[int | None] = mapped_column(Integer)  # #282: pieces per unit (the API also says so)
    # #284 (16 Dec): how many of the item's units fit in one shipping carton (crm_0039)
    units_per_carton: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # D10: default delivery time "X-Y working days after advance payment", editable on the quote
    default_lead_days_min: Mapped[int | None] = mapped_column(SmallInteger)
    default_lead_days_max: Mapped[int | None] = mapped_column(SmallInteger)
    # D8: printed variants are priced by the salesperson; not quotable = no list price, never AI-priced
    custom_printing: Mapped[bool] = mapped_column(Boolean, default=False)
    is_quotable: Mapped[bool] = mapped_column(Boolean, default=True)
    # §7 (D22): descriptive content mirrored from the CMS by product code; the CMS is its master
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    cms_published: Mapped[bool] = mapped_column(Boolean, default=False)
    cms_synced_at: Mapped[datetime | None] = mapped_column(TZ)
    # D61 (crm_0018): the ERP item this product is; the website product it is a variant of (cms_product_id)
    sellable: Mapped[bool] = mapped_column(Boolean, default=True)  # packing / raw material / scrap: False
    erp_category: Mapped[str | None] = mapped_column(Text)
    # #287 (16 Dec): the ERP row as the file wrote it (its own headers and cells, never the cost; crm_0038)
    erp_raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    erp_description: Mapped[str | None] = mapped_column(Text)
    erp_packing: Mapped[str | None] = mapped_column(Text)  # the ERP "Unit": 1*1000 PCS, 1*1.400 KG, CARTON
    brand: Mapped[str | None] = mapped_column(Text)
    # WP-D12 (crm_0026): #80 the ERP item is PartNo + Brand + Unit (unique together); a manager's for-sale
    # switch (None = the import's rule decides); #110 a link to confirm with the client
    erp_part_no: Mapped[str | None] = mapped_column(Text)
    for_sale_override: Mapped[bool | None] = mapped_column(Boolean)
    link_warning: Mapped[str | None] = mapped_column(Text)
    link_manual: Mapped[bool] = mapped_column(Boolean, default=False)  # a person set the link (or "no link")
    # #381 (26 Dec, crm_0051): when staff were told this priced item is not on the website; None = it is there
    website_warned_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()

    @property
    def website_id(self) -> str | None:
        """The website product this item is sold as: the linked one, else the one it was made for (#173)."""
        return self.cms_product_id or (self.spec or {}).get("_cms_proposed")

    @classmethod
    def of_website_product(cls, cms_id: str) -> ColumnElement[bool]:
        """The items a website product is sold as. 29 Dec (live check): "FOIL-45-BLUE", added in the CRM with
        its price, was made for the website's `foil-45-blue` and waited to be linked at the next publish, so
        a buyer's complete enquiry never found it and stayed in New."""
        made_for = cls.spec["_cms_proposed"].astext
        return func.lower(func.coalesce(cls.cms_product_id, made_for)) == cms_id.strip().lower()


class ErpCost(Base):
    """#112 (WP-D12): the ERP's cost of an item per ERP unit (CostPrice), one row each time it changes (who
    imported which cost when, #105). Manager / MD only: never in AI, buyer or reporting payloads."""

    __tablename__ = "erp_costs"

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(ref("products.id"))
    cost_per_unit: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    erp_unit: Mapped[str] = mapped_column(Text)
    imported_at: Mapped[datetime] = mapped_column(TZ)
    imported_by: Mapped[str] = mapped_column(Text)  # the user id or the job that ran the import


class ErpLinkRule(Base):
    """#110 (WP-D12): the client's own link for an ERP part number the matcher cannot place, or places wrongly
    (plain `8389` is the 8389 R; `83120 L` is the 831120 page). It wins over the matcher; `warning` is shown
    in the import report and on the product until a person confirms the link."""

    __tablename__ = "erp_link_rules"

    part_no: Mapped[str] = mapped_column(Text, primary_key=True)
    cms_product_id: Mapped[str] = mapped_column(Text)
    warning: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class WebsiteProduct(Base):
    """D61: a website product the CMS published; the CRM's ERP items (variants) are matched against it."""

    __tablename__ = "website_products"

    cms_id: Mapped[str] = mapped_column(Text, primary_key=True)
    ref: Mapped[str | None] = mapped_column(Text)
    family: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    range: Mapped[str] = mapped_column(Text, default="trade")
    match_words: Mapped[list[str]] = mapped_column(JSONB, default=list)
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = updated_at()


class ProductPriceTier(Base):
    """D6 / §10: one row per product per quantity tier: the list price (the AI quotes it) and the
    minimum (the AI never goes below it). Rows sharing a `valid_from` form one price-list version and never
    overlap (DB exclusion constraint). Manager/admin data: never in AI or buyer payloads."""

    __tablename__ = "product_price_tiers"
    __mapper_args__ = TOUCHED

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(ref("products.id"))
    min_qty: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    max_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    list_price: Mapped[Decimal] = mapped_column(UnitPrice)
    min_price: Mapped[Decimal | None] = mapped_column(UnitPrice)
    # #362 (26 Dec): the pieces in one counted unit of this tier (crm_0047): the quantities are in these units
    # and the prices per unit; 1 = an item sold by the piece (kg, roll ...)
    pieces_per_unit: Mapped[int] = mapped_column(Integer, default=1)
    currency: Mapped[str] = mapped_column(CHAR(3), default="AED")
    valid_from: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ProductCosting(Base):
    __tablename__ = "product_costings"

    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = mapped_column(ref("products.id"))
    material_code: Mapped[str] = mapped_column(ref("materials.code"))
    kg_per_1000: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    yield_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    production_cost_per_1000: Mapped[Decimal] = mapped_column(Money)
    packaging_cost_per_1000: Mapped[Decimal] = mapped_column(Money)
    pcs_per_40hc: Mapped[int | None] = mapped_column(Integer)
    pieces_per_day: Mapped[int] = mapped_column(Integer)
    packing_days: Mapped[int] = mapped_column(SmallInteger, default=1)
    currency: Mapped[str] = mapped_column(CHAR(3), default="AED")
    effective_from: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    created_at: Mapped[datetime] = created_at()


class MaterialRate(Base):
    """A raw-material price. Only `approved` rows are used for quotes; one approved row per material."""

    __tablename__ = "material_rates"

    id: Mapped[uuid.UUID] = uuid_pk()
    material_code: Mapped[str] = mapped_column(ref("materials.code"))
    rate_per_unit: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(CHAR(3), default="AED")
    source: Mapped[str] = mapped_column(Text)  # manual | scrape | supplier_quote | erp
    source_ref: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    observation_ref: Mapped[uuid.UUID | None] = mapped_column()
    change_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 3))
    status: Mapped[str] = mapped_column(Text)  # proposed | approved | rejected | superseded
    proposed_at: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TZ)
    effective_at: Mapped[datetime | None] = mapped_column(TZ)
    note: Mapped[str | None] = mapped_column(Text)


class PriceSource(Base):
    __tablename__ = "price_sources"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    material_code: Mapped[str | None] = mapped_column(ref("materials.code"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    terms_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    last_run_at: Mapped[datetime | None] = mapped_column(TZ)
    last_status: Mapped[str | None] = mapped_column(Text)


class SupplierLeadTime(Base):
    __tablename__ = "supplier_lead_times"

    id: Mapped[uuid.UUID] = uuid_pk()
    material_code: Mapped[str] = mapped_column(ref("materials.code"))
    supplier_name: Mapped[str] = mapped_column(Text)
    lead_time_days: Mapped[int] = mapped_column(SmallInteger)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)


class FxRate(Base):
    __tablename__ = "fx_rates"

    currency: Mapped[str] = mapped_column(CHAR(3), primary_key=True)
    rate_to_aed: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    as_of: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(Text)


class FreightLane(Base):
    __tablename__ = "freight_lanes"
    __mapper_args__ = TOUCHED

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(Text, unique=True)
    origin_port: Mapped[str] = mapped_column(Text)
    dest_country: Mapped[str] = mapped_column(CHAR(2))
    dest_port: Mapped[str | None] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)
    container_cost: Mapped[Decimal | None] = mapped_column(Money)
    surcharge: Mapped[Decimal] = mapped_column(Money, default=Decimal(0))
    currency: Mapped[str] = mapped_column(CHAR(3), default="USD")
    transit_days: Mapped[int] = mapped_column(SmallInteger)
    risk_score: Mapped[int] = mapped_column(SmallInteger, default=0)
    buffer_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(0))
    buffer_days: Mapped[int] = mapped_column(SmallInteger, default=0)
    rate_source: Mapped[str | None] = mapped_column(Text)
    rate_updated_at: Mapped[datetime | None] = mapped_column(TZ)
    risk_updated_at: Mapped[datetime | None] = mapped_column(TZ)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class LaneRiskHistory(Base):
    __tablename__ = "lane_risk_history"

    id: Mapped[uuid.UUID] = uuid_pk()
    lane_id: Mapped[uuid.UUID] = mapped_column(ref("freight_lanes.id"))
    score: Mapped[int] = mapped_column(SmallInteger)
    summary: Mapped[str] = mapped_column(Text)
    sources: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    assessment_ref: Mapped[uuid.UUID | None] = mapped_column()
    status: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    created_at: Mapped[datetime] = created_at()


class MarginRuleRow(Base):
    """Markup range on cost (T3) per category with optional customer-type / quantity overrides (T4)."""

    __tablename__ = "margin_rules"

    id: Mapped[uuid.UUID] = uuid_pk()
    category_code: Mapped[str] = mapped_column(ref("product_categories.code"))
    customer_type: Mapped[str | None] = mapped_column(Text)
    min_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    max_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    markup_min_pct: Mapped[Decimal] = mapped_column(Pct)
    markup_max_pct: Mapped[Decimal] = mapped_column(Pct)
    max_concessions: Mapped[int] = mapped_column(SmallInteger, default=3)
    priority: Mapped[int] = mapped_column(SmallInteger, default=100)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)


class MessageText(Base):
    """An edited message text in one language (crm_0014; catalogue and rules in kx.core.texts)."""

    __tablename__ = "message_texts"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    language: Mapped[str] = mapped_column(Text, primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)  # staff | ai
    en_version: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)
