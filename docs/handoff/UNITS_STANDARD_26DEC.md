# Units everywhere (26 Dec, #362): what changes on the CRM screens

For Nishath (CRM and CMS screens) and the tester. The website (Rizwan) shows no prices and no quantities, so
nothing changes there. The CRM screens are built on the `Hamthan_Fix` branch
([FRONTEND_CHANGES_27DEC.md](FRONTEND_CHANGES_27DEC.md) 2.1 to 2.3).

## The rule

An item sold in packs is counted in **units** and priced **per unit**. One unit is one ERP pack. For example,
`1*500 PCS` is one unit of 500 pieces, and the item's "Pieces per unit" (`pieces_per_unit` on the product) is 500.
Pieces are shown only beside units, never in their place:

> **100 units** (50,000 pcs) × **AED 125.00** per unit of 500 pcs = AED 12,500.00

Items sold loose (pieces, kg, cartons, packets, litres) have `pieces_per_unit` 1 and do not change. Packs sold by
weight (`1*25 KG`, the 1.5 kg foil rolls) stay in kg and are priced per kg; the rolls the buyer named are said beside
the kg (#363, decided 26 Dec).

Every price tier, deal line and quote line says which unit it is in, through its own `pieces_per_unit`:

- **1**: the row is in pieces (or kg), as before. This includes every quote issued before 26 Dec.
- **Above 1**: the quantity is in units and the price is per unit.

Read that field on each row. Never take it from the product.

## The API, field by field

| Endpoint / schema | What changed | What the screen shows |
|---|---|---|
| Price tiers (`GET /v1/products/{id}/price-tiers`, `PriceTierOut`) | New `pieces_per_unit`. Above 1, `min_qty` / `max_qty` are whole units and `list_price` / `min_price` are per unit. | Column headings "From (units)", "To (units)", "Price per unit (AED)", and "1 unit = 500 pcs" under the table. |
| Add or edit a tier (`PriceTierIn`, `PriceTierPatch`) | No new field: the tier takes the item's "Pieces per unit". Type quantities in units and prices per unit. | The same headings on the form. |
| Products (`pieces_per_unit`, `moq`) | The MOQ is in units. The workbook column always said "Whole number of units", but the old code compared it with pieces. | "MOQ 10 units (5,000 pcs)". |
| Deal lines (`RequirementOut` in the deal detail) | New `pieces_per_unit` and `pieces`. Above 1, `quantity` is in units and `pieces` is the same quantity in pieces. `unit` is still the piece word ("pcs"). | "100 units (50,000 pcs)" when `pieces_per_unit` > 1, else "50,000 pcs". Don't print `quantity` followed by `unit` for a line in units. |
| New deal by hand (`POST /v1/deals`, `ManualDealIn`) | New optional `unit`: `pcs`, `units` or `kg`. A quantity sent without it is read as units. | "Quantity" with "Counted in" beside it. |
| Quote lines (`QuoteLineOut`) | New `priced_per_unit` (true when the line is in units) and `pieces`. `quantity` is in units and `unit_price` is per unit. `pieces_per_unit`, `units` and `unit_pack_price` are as before. | `priced_per_unit` true: "100 units (50,000 pcs)" and "AED 125.00 per unit of 500 pcs", the same as the PDF. False (older quotes): as now. |
| Hand-priced lines (`ManualLineIn`) | New optional `pieces_per_unit`. If left out, a line with a catalogue item takes that item's units; a line with no item is in pieces. | Ask for the quantity in units and the price per unit when the item has `pieces_per_unit` > 1. |
| ERP cost (`GET /v1/catalogue/erp-costs`, `ErpCostOut`; manager and MD only) | `cost_per_unit` is now per sale unit (one unit of `pieces_per_unit` pieces), not per piece. New `pieces_per_unit`. `lowest_minimum` is per unit too. | "Cost per unit (AED)" beside "Lowest minimum per unit". |
| Change requests (quantity) | `current` and `requested` read "6 units (3,000 pcs)" for a line in units. | Show them as they come. |

## What the tester can check

1. Price list of a `1*500 PCS` item: tiers from 1 to 9 units and from 10 units up, with prices per unit (the
   650 ml container: AED 60.00, then 56.35).
2. A buyer asks for "60,000 pieces" of a 1*1000 item: the deal line is "60 units (60,000 pcs)". "6,500 pieces"
   is 7 units, because part units round up.
3. The quotation (screen and PDF) shows units, the price per unit and the pieces in brackets, with no price per
   piece. The Arabic PDF reads "100 وحدة (50,000 pcs)".
4. In the chat the buyer may still say "0.10 a piece". The AI's offer comes back per unit: "AED 52.65 per unit of
   500 pcs".
5. A quote issued before 26 Dec still shows pieces (`priced_per_unit` false).
