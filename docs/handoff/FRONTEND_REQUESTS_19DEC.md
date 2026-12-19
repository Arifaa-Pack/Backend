# The frontend team's backend requests ("CRM and CMS backend bugs", 19 Dec): what we build and why

**For:** Hamthan, and Nishath (CRM / CMS) and Rizwan (website).
**Source:** the frontend team's PDF *CRM and CMS backend bugs*: CRM BE-01 … BE-32, 18 CMS rows, N-01 and N-02.
**Hamthan's rule (19 Dec):** this document is only for usability. It changes no product flow, AI chat, AI tool, agent, guard or restriction. Every item that is not built gives its reason.

**Decision key:**
- **Build**: a field, filter, list or document change; no rule changes.
- **Done**: already in the backend; the frontend team saw an older build or the API document.
- **Answer**: no code; the answer is below.
- **Not built**: with the reason.
- **Hamthan / Arifa**: a decision only they can take.

State on 19 Dec, 07:30 IST: after the final live test, the screens of Nishath's `vercel_version1` and Rizwan's `rizwan` were walked through against this backend; what the screens should change is in [improvment_frontend.md](improvment_frontend.md) / `.docx` (with screenshots), and the refused items are repeated there with their reasons. Before that, at 04:30 IST: BE-11, BE-13 (company_id), BE-15, BE-23, BE-26 and BE-32 are built (`buyer_confirmed` too); BE-01, BE-02, BE-16 and most of BE-11 were already done. Everything else marked Build is queued for the next session, in the order of the table. Each built item updates CRM_API.md / CMS_API.md, the OpenAPI file and Postman (`make handoff`).

## CRM

| # | Request | Decision | Why / what exactly |
|---|---|---|---|
| BE-01 | Refuse Negotiation without a sent quote | **Done** (WP-E28, #198, #319) | `POST /v1/deals/{id}/stage` to NEGOTIATION answers **422 `rule_violation`, `reason: needs_quote_sent`** unless a quote version of the deal has status **`sent`**; that status is "sent to the buyer". The other gates are QUALIFIED (`needs_qualified`), QUOTATION (`needs_quote_sent`), READY_TO_CLOSE and WON (`needs_final_quote`: the latest version is the final one, approved and sent), and LOST (`needs_lost_reason`). The wrong "§5" link in CRM_API.md is fixed, and the stage table is written there. |
| BE-02 | `GET /v1/companies/{id}` | **Done** (#211, 16 Dec) | It exists and is in the 17 Dec CRM_API.md: CompanyRow, with the list's visibility (404 when unknown, deleted or not visible). Please take the 17 Dec API documents and Postman collections. |
| BE-03 | Delete a product | **Build, as a soft delete** | Every delete in the system is a soft delete (SRS §3, 5 Dec): `DELETE /v1/products/{id}` (manager / MD, two-step sign-in) hides the product everywhere and lists it in Deleted items, where it can be restored. It is refused with 409 while the product is on an open deal or quote. Old quotes and orders keep showing it. "Active off" stays for a product that is only paused. |
| BE-04 | A locked account gets "email only" | **Check, no rule change** | The documented rule stays: a locked account or IP is refused with 429 and `Retry-After` (#274). The next session reproduces the case (a DB test with the authenticator set up). If the email-only answer comes from a separate authenticator lock, that rule is written in CRM_API.md §3; if it is a bug, it is fixed to 429. The lock itself is a security restriction and is not loosened. |
| BE-05 | Price list preview before saving | **Build** | `POST /v1/price-list/import?dry_run=true`: the same checks, nothing saved. Per row it returns the SKU, tier, old → new list price, old → new minimum and the errors. It is shown to the roles that may import (manager / MD). |
| BE-06 | Add one product with a form | **Not built** | The catalogue's source is the ERP list, and the product workbook is the way to add an item by hand (D61, #173, #283). A one-product form would make items with no ERP link: no stock, and no website variant match. Add new items in the ERP export or the workbook. |
| BE-07 | Orders: customer, product, quantity, value, dates; rules | **Build 1-2; answer 3-6** | OrderRow gains `buyer_name`, `company_name`, `product` (+ number of more lines), `quantity` + `unit`, `value` + `currency` (the final quote's total) and `expected_reorder_date`. (3) No expected delivery date is tracked in v1: the dated steps are what the system knows. (4)-(6) Undo, buyer messages and cancel: the rules in the code are written in CRM_API.md (PATCH /v1/deals/orders/{id}). Any change to those rules is Hamthan's decision, not part of this document. |
| BE-08 | List price on the product list; website products to pick from | **Build 1; answer 2** | (1) `list_price_from` + `currency` (the lowest approved list price, never the minimum or the cost). (2) The CRM must not read the CMS database (one database per package, CLAUDE.md). The website products already come from the CMS API (`GET /v1/content/...`, or `/v1/cms/collections/products` for staff); the CRM screen can search that list. |
| BE-09 | Stock: material name, updated at / by, history, minimum | **Build 1-3; 4 not built** | (1) `material_name`, (2) `updated_at` / `updated_by`, (3) `GET /v1/stock/{id}/history` from the audit log. (4) Not built: no per-item minimum exists, and Arifa has given none. It needs Arifa's levels first (part 1.10). |
| BE-10 | Dashboards: the previous period | **Build** | `compare=previous` returns a `previous` object with the same fields, for the period of the same length just before. |
| BE-11 | Pipeline: buyer, company, product, amount, search | **Done + built 19 Dec** | Done before (#180, 17 Dec): `contact_id`, `buyer_name`, `buyer_confirmed`, `buyer_identified`, `products`. Built 19 Dec: `company_name`, `value` + `value_currency` (the current quotation's total, null before one), `created_at` (BE-26), and `q` (at least 2 letters: deal number, buyer name, phone, WhatsApp, email, company, product words, catalogue name or SKU; case-insensitive), with the same visibility. |
| BE-12 | Sales choose who covers them | **Built 19 Dec** | `GET /v1/users/backups`: the active salespeople and managers who can cover the caller's deals (the rule the availability endpoint checks), never the caller; `id`, `full_name`, `role` only; for any signed-in staff member, so the salesperson's screens no longer need `GET /v1/users` (improvment_frontend 2.5). The availability endpoint already accepts `backup_user_id` from sales. |
| BE-13 | A contact's deals | **Done + built 19 Dec** | `contact_id` existed (#180); `company_id` was added on 19 Dec. Both apply the same access rules. |
| BE-14 | Negotiate in the stock unit; check against stock | **Not built here** | This is the AI's negotiation, which Hamthan excluded from this document. It is also already decided: quantities and prices are talked per unit (the ERP pack) with 2 decimals (#151, #282). The buyer never hears stock levels, only "we can supply it" or "made to order" (#91), so the AI does not check the asked quantity against stock. Answer to (3): show `unit` with `unit_label` / `pieces_per_unit` from the requirement and quote line. |
| BE-15 | Opening an email link gives an MFA error | **Built (19 Dec)** | The refusal is `403` with **`reason: "mfa_required"`** in the JSON. Send the person to the two-step sign-in, then back to the link's page. |
| BE-16 | Revise asks for the delivery date again | **Done** (#335, 17 Dec) | Every new version, the revised and the final, keeps the delivery time the salesperson set; it is asked only when empty. If it still happens, send the deal number: that would be a bug. |
| BE-17 | AI loops | **Not built here** | AI behaviour, excluded by Hamthan's rule. Already covered: a detail is asked once (#183); holding lines vary and end with a question (#113, #150). The final live test of 19 Dec checks for repeats across three runs. |
| BE-18 | Review the AI conversation log | **Not built here** | Same reason. The final live test checks that every buyer and AI message is in the deal timeline, in order, with its channel and time. |
| BE-19 | AI extraction fields | **Not built here** | AI tools and agents are excluded. There is also no agreed list of new fields; if one is needed, it is Hamthan's decision. |
| BE-20 | Categories | **Build 3, and the import part of 1** | (3) `category_code` in PATCH /v1/products (manager / MD). (1) The ERP import reads a Category column when the export has one (#283). (2) Existing items are corrected in the CRM or by re-import. The one agreed category list is Arifa's (part 1.10). |
| BE-21 | Requests: paging and counts | **Build** | `cursor` / `next_cursor` as on deals, plus `counts: {open, closed}` in the answer. |
| BE-22 | Requests: filters | **Built 19 Dec** | `GET /v1/change-requests` takes `type`, `assigned_to`, `escalated` (`true`: escalated to the manager, `false`: not) and `q` (the buyer's words or their English translation, any case), with the same visibility; the answer is still the list, so the current screen keeps working. Paging and counts (BE-21) change the answer's shape, so they come in one step agreed with Nishath. |
| BE-23 | Requests and Inbox: buyer name | **Built 19 Dec** | `buyer_name`, `buyer_identified` and `company_name` on ChangeRequestOut and InboxItemOut. |
| BE-24 | Deleted items: paging, search, dates | **Build** | `cursor` / `next_cursor`, `q` (label and reason), `from` / `to`. |
| BE-25 | MD board additions | **Build, except page visitors** | Build `won_deals`, `best_sellers`, `sales_by_hour` / `_day` / `_month` and `escalated_count`. For `website`: build `{website_deals, became_buyers}` from CRM data. Page visitors are not counted anywhere in the system: there is no web analytics in v1. |
| BE-26 | `created_at` on deals | **Built 19 Dec** | On DealSummary and DealDetail. |
| BE-27 | Setting labels and units; text titles | **Build** | SettingOut gains `label` and `unit` (and a label for each part of business hours); TextOut gains `title`. |
| BE-28 | Hide the minimum and FX for sales | **Hamthan** | This is a restriction, so this document does not change it. The AI never sees the minimum price, whatever is decided. If Hamthan decides sales must not see them, the backend leaves `min_price`, `fx_rate` and `total_aed` out of the answers for the sales role. |
| BE-29 | Internal notes on a deal | **Build** | `POST /v1/deals/{id}/notes {text}` (sales on their own deals, manager, MD). It shows in the timeline as kind `note`, with the author and time. It is never sent to the buyer and is never part of what the AI receives. |
| BE-30 | Attachments | **Answer: none in v1** | The backend has no deal attachments: only the quotation PDFs and the CMS media library. Adding them is a new feature (file limits, storage, retention, scanning), so it is Hamthan's decision. |
| BE-31 | What `before` means in notifications | **Answer** | `before` is a **time**: the `created_at` of the oldest notification shown, in ISO format. Not its id. **The CRM sends the id today: change it to the time.** |
| BE-32 | Mark several tasks done | **Built 19 Dec** | `POST /v1/tasks/done {ids}` with the same permission per task. It answers `done` and `refused` (with the reason). |

## CMS

| Request | Decision | Why / what exactly |
|---|---|---|
| `POST /v1/cms/preview-token` gives a backend error | **Check and fix** | Reproduce on the test stack. If it is a missing setting (preview secret or website address), answer a clear configuration error and write the setting in CMS_API.md; otherwise fix the bug. |
| `POST /v1/cms/media/uploads` gives a backend error | **Check and fix** | The same check, for the storage settings (R2) and the upload. |
| List of deleted media | **Build** | `GET /v1/cms/media/deleted`, restorable as today. |
| `title` in `/v1/cms/deleted` | **Build** | Taken from the last version. |
| Where a media file is used | **Build** | `GET /v1/cms/media/{id}/usage`: the documents and fields that use it. |
| One field for packing | **Hamthan** | It touches the units rule (#282, #284): units per carton per product, and pieces per unit from the ERP. Proposal: keep those two and drop `qty`. It is not changed before he decides. |
| `x-admin` marker on technical fields | **Build** | A schema annotation only; who may edit does not change. |
| Bulk publish / unpublish / delete | **Build** | `POST /v1/cms/collections/{c}/bulk {action, keys}`: the same rules per item, answering done and refused. DocumentSummary gains `created_by`, so ERP-import drafts can be told apart. |
| Formats: colour, path, time, date | **Build** | Patterns and formats in the JSON Schema, refused as `cms_invalid`. |
| Search inside content | **Build** | `GET /v1/cms/search?q=`. |
| `thumbnail` in DocumentSummary | **Build** | The first image's URL. |
| `missing_arabic` in DocumentSummary | **Build** | Worked out on save. |
| A version's content | **Build** | `GET /v1/cms/collections/{c}/{key}/versions/{n}`. |
| Rich text | **Hamthan + Rizwan** | It needs one agreed format, checked by the backend and drawn by the website. Not built before that decision. |
| Publish at a set time | **Build (last)** | `publish_at` on publish, run by the backend's job table (`kx.core.jobs`), with the same publish rules and checks. |
| Rename a media file | **Build** | `PATCH /v1/cms/media/{id} {filename}`. |
| Reorder a list in one call | **Build** | `PUT /v1/cms/collections/{c}/order {keys}`: one change, not one draft per item. |
| `updated_by` in DocumentSummary | **Build** | |

## Not bugs (N-01, N-02)

- **N-01 (MD dashboards):** no change. The MD is the master user and holds every role (D70), so the MD seeing every board is right. Keep the MD page as it is.
- **N-02 ("Failed to load response data"):** agreed, this is a DevTools display limit, and the frontend's timeout fix is right. A slow file download would be a backend item; none is known.
