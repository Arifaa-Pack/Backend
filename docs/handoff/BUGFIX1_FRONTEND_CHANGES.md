# Frontend changes for the 4 Dec fixes (backend branch `Bug_Fix_1`)

For the developers of the CRM screens (`Arifaa-Pack/CRM`), the CMS screens (`Arifaa-Pack/CMS`) and the website
(`Arifaa-Pack/Website`). The backend changes are done and tested on branch `Bug_Fix_1` of `Arifaa-Pack/Backend`
(plan: `docs/V1_CHANGE_PLAN.md`, "4 Dec bug report fixes"). This page lists what each frontend must change, the
endpoints, and the error `reason` codes to handle. Full schemas: `CRM_API.md`, `CMS_API.md`, `WEBSITE_API.md` and
`openapi/` in this folder (regenerated from the code).

Before testing: pull `Bug_Fix_1`, rebuild the backend, run `kx migrate` (new revisions `crm_0031`, `cms_0003`).

> **16 Dec:** Hamthan's decisions of 15–16 Dec replace some of this page. `FRONTEND_CHANGES_16DEC.md` wins where
> the two differ; its §4 lists what it replaces. In short: the contact card goes, so the "15 Dec" section below
> (the `source` of `POST /v1/public/sessions/{id}/contact`) is no longer needed (#176); the PAYMENT stage goes and a
> payment is recorded at WON (#321, #193); deleted items are shown to the manager and the MD only (#205).
> Each replaced item is still valid until its backend step is built (`docs/V1_CHANGE_PLAN.md`, "16 Dec build plan").

**Already done on branch `hamthan_fixed_bugs` (5 Dec, type-checked and linted, not yet tested in a browser):**
CRM (`ef0a560`): no MD in the role picker and the MD's role / active flag never sent (§1.3); the manager may manage
users and Admin / IT may not create deals (§1.3); the deal header "+ N more" and the Quantity card "N lines" (§1.1,
partly). Website (`07fb126`, `b586aa9`): the session in `localStorage`, renewed instead of restarted (§3.1); no fixed
"on WhatsApp" hand-over line (§3.4). Everything else on this page is still to do.

Every error is `application/problem+json`; a refused business rule is **422** with a `reason` field. Show the
`detail` text to the user, and switch on `reason` where the table says so.

---

## 1. CRM screens

### 1.1 Deal page: several product lines, and fixing a line

The deal page used only the first requirement line for the header, quantity and needed-by cards
(`components/deal/DealDetail.tsx`), and the manual quote form prefilled line 1 only (`QuotePanel.tsx`). A deal can
have several lines (one per product, or a container with its lid).

| Change | How |
|---|---|
| Header | "8325 container" for one line; "8325 container + 1 more" for several |
| Quantity | per line, in the item's unit when known: each line in `requirements[]` has `quantity` (pieces / kg, what the quote prices), and the AI's own record of the units in `spec.erp_units` (e.g. `"8"` = 8 units of `1*1000 PCS`) |
| Shipping cartons | when a line's `spec` has `cartons`, show "20 cartons of 100 (suggested / confirmed)" from `spec.cartons`, `spec.carton_pcs`, `spec.carton_plan` |
| "Change requested" badge | on the line the change request is about, not always line 1 |
| Manual quote form | prefill every line |
| Contact section | show the Telegram chat when the buyer has one (`preferred_channel` / the deal's quote channel) |

**Add a line**: `POST /v1/deals/{deal_id}/requirements`, body:

```json
{"product_sku": "8342AC-ARF-1X1000-PCS", "quantity": 6, "unit": "units", "delivery_country": "AE"}
```

`product_sku` is a catalogue item code (a website product id such as `ac-8342`, or a reference such as `8342`, is
accepted too). `unit: "units"` = the quantity is in the item's ERP unit (6 units of 1*1000 PCS = 6,000 pieces);
`"pcs"` or `"kg"` = as written. Answer: the deal (`DealDetail`). 422 `no_product` without a product.

**Edit a line** (also: pick the exact catalogue item): `PATCH /v1/deals/{deal_id}/requirements/{requirement_id}`,
same body, only the fields sent change. **Delete a line**: section 1.4.

### 1.2 "Request quote" / approving the AI's quotation: `line_not_matched`

When a line names only the website product (for example "Aluminium Container & Lid (8342)", which covers several
ERP items), the backend cannot price it. `POST /v1/deals/{id}/quotes` answers **422**:

```json
{"reason": "line_not_matched", "requirement_id": "01a2...", "candidates": ["8342AC-ARF-1X1000-PCS", "8342-03-ARF-1X1000-PCS"],
 "detail": "the line 'Aluminium Container & Lid (8342)' needs the exact catalogue item before it can be priced: pick it on the deal (or quote it by hand)"}
```

Show a picker with `candidates` (look each up in `GET /v1/products` for its name and packing), then `PATCH` the
line with the chosen `product_sku` and request the quote again. `line_no_quantity`: the line has no quantity yet
(ask for it in the same dialog). This replaces the earlier message "requirement needs a matched catalogue product",
which looked like "the product is not in the catalogue".

### 1.3 Users: exactly one MD

| Rule | Error |
|---|---|
| A second MD is refused | 422 `md_exists` |
| The MD's account: no role change, no deactivation, no delete; only the MD edits it | 422 `md_protected` |
| Nobody changes their own role, nobody deletes their own account | 403 |
| The manager now manages users too (create, edit, delete), except the admin's and the MD's accounts | 403 for those |

Screen changes: remove "MD" from the role picker (`components/settings/UsersSettings.tsx`, `ROLE_OPTIONS`); show
the MD row locked (no role, active or delete controls) for everyone but the MD; let the manager open the users
screen (`config/roles.ts` `MANAGE_USERS`: add manager).

### 1.4 Delete (always soft) and the deleted-items page

Nothing is removed for good: a deleted item disappears from every list and from the AI, and the manager or the MD
can restore it. Every delete takes an optional reason; ask for it in the confirmation dialog.

| Delete | Who | Refusals |
|---|---|---|
| `DELETE /v1/deals/{id}` | manager / MD (MFA) | 409 `has_order` (a deal with an order or a payment: cancel the order instead), 409 `already_deleted` |
| `DELETE /v1/deals/{deal_id}/requirements/{id}` | whoever may edit the deal | |
| `DELETE /v1/contacts/{id}` | manager / MD (MFA) | 409 `has_deals` (open deals: delete or close them first) |
| `DELETE /v1/companies/{id}`, `/v1/products/{id}`, `/v1/tasks/{id}` | manager / MD (MFA) | a deleted product is also switched off for quoting |
| `DELETE /v1/users/{id}` | admin, manager, MD (MFA) | 422 `md_protected`, 403 own account / the admin's account for a manager |

Body (optional): `{"reason": "duplicate enquiry"}`. Answer: `{"kind": "deal", "id": "...", "deleted": true}`.

A deleted deal: the salesperson gets 404 on it; the manager and the MD can still open it (read-only); any change
answers 409 `deleted` until it is restored.

**Deleted-items page** (manager and MD only; a new menu entry under Settings or Reports):

* `GET /v1/deleted?kind=deal&limit=200` (kind optional: deal, requirement, contact, company, product, task, user):

  ```json
  [{"kind": "deal", "id": "...", "label": "Deal D-2026-00031", "deleted_at": "2026-12-05T01:10:00Z",
    "deleted_by": "01a2...", "deleted_by_name": "Manager One", "reason": "duplicate enquiry", "how": "screen"}]
  ```

  Columns: what (`label`), type, deleted by (`deleted_by_name`, else `how` for a system job), when, reason, and a
  Restore button.
* `GET /v1/deleted/{kind}/{id}/history`: every delete and restore of the item (audit trail), for a details drawer.
* `POST /v1/deleted/{kind}/{id}/restore` (MFA): brings it back. A restored product and user are switched on
  again; a restored deal's AI is on again, its follow-ups stay paused until the salesperson resumes them.

The legal erase of a buyer's data (`POST /v1/deals/{id}/buyer/erase`, §22) is different: irreversible, and not in this
list. Keep its separate, strongly worded dialog.

### 1.5 ERP import: the CMS is updated too

`POST /v1/catalogue/erp-import` (apply) now also sends each linked website product's packings to the CMS (saved
there as a draft). The answer has a new field `cms_products_updated` (how many website products got a CMS draft).
Show it in the result: "The CMS has N product drafts with the new packings: publish them in the CMS."

### 1.6 Quote wording

The quote PDF now says "= 6 units of 1000" (was "cartons of 1000") and "per unit of 1000". If the approval screen
(CRM-03) repeats these words, use "units".

---

## 2. CMS screens

| Change | Endpoint | Who |
|---|---|---|
| Delete a document (soft; a live page first comes off the website) | `DELETE /v1/cms/collections/{collection}/{key}`, body `{"reason": "..."}` optional, 204 | every CMS editor |
| Deleted documents page | `GET /v1/cms/deleted`: `[{"collection", "key", "deleted_at", "deleted_by", "deleted_by_name", "delete_reason"}]` | manager / MD only |
| Restore a document (comes back as a DRAFT; publish to go live) | `POST /v1/cms/deleted/{collection}/{key}/restore`, 204 | manager / MD |
| Delete a media file (soft; pages that use it keep it) | `DELETE /v1/cms/media/{id}?reason=...` | every CMS editor |
| Restore a media file | `POST /v1/cms/media/{id}/restore` | manager / MD |

* Saving a document whose key belongs to a deleted document answers **409 `cms_deleted`**: tell the editor to
  restore it (or use another key).
* "Discard draft" on a document that was never published now deletes it softly (it appears in the deleted list).
* ERP packings: after an ERP import in the CRM, products show "changed" (an open draft by `system:erp-import`)
  with the new packing text in `qty`. The editor reviews and publishes.

---

## 3. Website (the assistant widget)

### 3.1 One visit keeps one session (the "replaced deal" on the website)

Each new session is a new visitor for the backend: a new contact, new deals and an empty conversation. Today the
widget starts a new session after a mic tap (voice consent), after any 401/403, and in every new tab
(`src/lib/arifaApi.ts` `ensureSession` / `withSession` / `voiceRoom`, session in `sessionStorage`).

Change:

1. Keep the session in **`localStorage`** (key `arifa-api-session`), so a new tab continues the same visit.
2. When the token has expired, or before a voice call in a session started without voice consent, call
   **`POST /v1/public/sessions/{session_id}/renew`** with the OLD token in `Authorization: Bearer ...` and body
   `{"voice_consent": true}` (or `{}`). The answer is a `SessionOut` with the **same** `session_id` and a new
   `session_token`. A token up to 24 hours past its expiry is accepted.
3. Only when renew answers 401 start a new session with `POST /v1/public/sessions` (Turnstile).

### 3.2 Join the SSE deltas exactly as sent

Each `delta` event's `text` now ends with the space or line break that follows it. Append the pieces as they arrive
(`text += data.text`) and render with `white-space: pre-line` (lists keep their lines). Do not add or trim spaces.

### 3.3 Telegram links in a reply

When the buyer asks for Telegram, the assistant writes a link like `https://t.me/<bot>?start=<token>` on its own
line. Render `https://t.me/...` links as a button ("Continue on Telegram", opens in a new tab; a QR code on desktop
is welcome). Tapping it opens the bot; the buyer's Telegram joins the same conversation (24 hours).

### 3.4 The hand-over line

`src/assistant/brain.ts` adds "you'll receive it on WhatsApp shortly" to every hand-over. The quotation goes to one
channel the backend chooses (WhatsApp, Telegram or email): remove the fixed WhatsApp wording (the assistant's own
reply already says where it goes).

---

## 4. Check-list

| # | Check | Frontend |
|---|---|---|
| 1 | A deal with two lines shows both, header "X + 1 more" | CRM |
| 2 | Request quote on a website-product line shows the item picker; after picking, the quote builds | CRM |
| 3 | No "MD" in the role picker; the MD row is locked; the manager can manage users | CRM |
| 4 | Deleting a deal asks for a reason; it appears in Deleted items with who / when / why; Restore works | CRM |
| 5 | ERP import result shows "N CMS product drafts" | CRM |
| 6 | Deleting a CMS document takes the page off the site; Deleted documents (manager) restores it as a draft | CMS |
| 7 | Typing, then the mic, keeps the same conversation (same session id in the network tab) | Website |
| 8 | Replies show spaces between sentences ("Arifa Pack. Yes, ...") | Website |
| 9 | "Can I continue on Telegram?" gives a working button | Website |

---

## 15 Dec: website chat contact details (backend WP-H7, branch `Debug_Logs`)

The backend now reads every website chat (and voice) message for the visitor's email, phone and name **before**
the AI answers, saves what is sure, and asks once ("Just to confirm, is ... your email address?") when one is
in doubt (a slip such as `gmial.com`, spelled out, several given, a number from another country). The website:

1. `src/assistant/assistant.ts` `sendPicked()`: the chat copy to `POST /sessions/{id}/contact` is no longer
   needed for email and phone (the backend ignores them in a chat copy). Send `source: "chat"` with it (name and
   company are still kept), or stop sending it.
2. A real contact card typed by the visitor: send `source: "card"` (saved exactly as typed).
3. Enquiry desk: no change. Its fields are saved as typed; a phone typed without `+` is now read with the
   desk's region answer instead of failing the whole enquiry, and a mistyped-looking email becomes the one
   question in the chat after the form (`reply` of `POST /enquiries`).
4. Optional: pre-fill the desk's email / phone from the details the visitor already gave in the chat.

