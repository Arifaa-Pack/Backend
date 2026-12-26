# Frontend changes for the 15-17 Dec decisions (backend branch `Debug_Logs`)

**Who reads what:** section 1 is for **Rizwan** (the website); sections 2 and 3 are for **Nishath** (the CRM and the
CMS screens). Each change says what the user sees, the decision it comes from (`docs/OPEN_QUESTIONS.md` part 3,
"#nnn"), the backend step that builds its API (`docs/V1_CHANGE_PLAN.md`, "16 Dec build plan", "Steps and hours") and a
short check.

**State on 17 Dec:** the **backend of every change below is built** (16-17 Dec, steps 2-13b of the 16 Dec build plan)
and passed the live end-to-end scenarios of 17 Dec (step 14, `docs/AI_TESTED_REPORT.md`); each change names the step
that built it, and its exact API (endpoints, fields, events) is in the regenerated `CRM_API.md`, `WEBSITE_API.md` and
`CMS_API.md` (17 Dec). What step 14 changed for the screens is in 2.14. **The screens are made too** (steps 16-17, 17
Dec), on a `Hamthan_Fix` branch in each frontend repo: section 0 says which commit has what. Rizwan and Nishath take
them over from there. **Nothing counts as done until the whole application passes the end-to-end scenarios (#316).**

## 19 Dec, evening. The frontend list and the screen fixes (#351-#355)

The frontend team's backend list is built (every item that needed no decision; the CMS `publish_at` still to come):
item by item in [FRONTEND_REQUESTS_19DEC.md](FRONTEND_REQUESTS_19DEC.md). The screen fixes of the 19 Dec
walk-through are made on `Hamthan_Fix` in each repo, on top of your latest branch (CRM and CMS `vercel_version1`,
Website `rizwan`): [improvment_frontend.md](improvment_frontend.md) section 0 lists every change and how to compare.
Three backend changes the screens must follow:

1. **CMS packing (#353):** a product's packing is `specs.pieces_per_carton` ("Pieces per unit") with
   `specs.units_per_carton` ("Units per shipping carton"); the `qty` field is gone from the product schema. The
   public product still carries a read-only `qty` copy, so the current website keeps working.
2. **CMS rich text (#354):** fields marked `"x-format": "rich-text"` hold a small Markdown (`**bold**`, `*italic*`,
   lists, `##` / `###`, links to a site path, https, mailto or tel); HTML and images are refused on save. The CMS edits
   it with a toolbar; the website draws it as React elements, never as HTML (Website `RichText.tsx`).
3. **Lists keep their shape (BE-21, BE-24):** requests and deleted items page by `offset`, and the request counts
   come from `GET /v1/change-requests/counts`.

## 19 Dec. What J1-J7 change for the screens (backend built on `Debug_Logs`, 19 Dec)

From Hamthan's 18 Dec live test (OPEN_QUESTIONS #337-#343). No new endpoint; the fields and kinds below come
through the existing APIs.

**Nishath (CRM):**

1. **Timeline, negotiation lines** (J7): a `negotiation` line now has `actor_type = "system"` and no `channel`
   ("Negotiation round: the buyer asked AED 120.00 per unit of 1,000 pcs; the CRM's answer: counter; we offered
   ..."). Show it as a grey system line, never as an AI chat bubble on the buyer's channel.
2. **Timeline, `agreement` lines** (J3): "The buyer agreed: the AI read the terms back (...) and asked the buyer to
   confirm before the final quote". A system line too; it tells the salesperson the order will lock on the
   buyer's yes.
3. **Takeover** (J2): a deal is never taken over by itself any more. The "Taken over" badge and "AI quiet" state
   show only for a channel a person took over. A buyer message on such a channel arrives as a staff notice
   ("deal D-... : the buyer wrote on Telegram, which you took over"): show it in the notifications list, linking to
   the deal.
4. **Contact, preferred channel** (J5): `preferred_channel` may now be empty for new contacts, also for buyers who
   came from Telegram or WhatsApp. Show "Not chosen yet" (not blank, not the source channel). The AI asks the
   buyer; staff may still set it.
5. **Quotation PDF preview** (J4): the PDF has an "Order reference" row (the deal number). Nothing to build if the
   preview shows the PDF.
6. **Locked order** (J3): when the final quote waits for Approval 2, the deal page can show "Order locked: waiting
   for your approval" next to the existing approval card (`DealDetail.stage` plus the pending final approval).

**Rizwan (website):** nothing to build. The Telegram link message now asks the buyer not to share the link
(J1). The waiting line names the channel only after the buyer chose it.

### 19 Dec, final live test: what changed for the screens

The final live test of 19 Dec (three full runs on email, Telegram and the website chat:
`live-test/FINAL_TEST_19DEC.md`) found three backend bugs, fixed on `Debug_Logs`. Two of them change what a screen shows:

1. **Quote lines and the quotation PDF** (3ea27c0): a line now reads `"<product> (<sku>) — <what the buyer asked
   for>"` and never shows the CRM's own working fields (`erp_units`, `cartons`, `carton_pcs`, `carton_plan` …).
   The cartons are still on the quote in their own field (#282). Nothing to build; remove any screen code
   that hid these words.
2. **A NEW deal has no salesperson yet** (e6b5cde): a salesperson who opens a NEW deal that is not theirs now gets
   `403` with `reason: "not_assigned"` ("this deal has no salesperson yet: it is assigned when it is qualified; the
   manager or the MD can open it now"); a deal of another salesperson answers `reason: "other_salesperson"`. Show
   the text, not a blank page (Nishath).
3. **Two products in one chat** (3ae500d): the buyer's second order is qualified and quoted in the same turn,
   so the pipeline shows two deals with their own reference numbers (D-…) for one buyer. The pipeline's
   buyer-first card (#180) already shows both; nothing new to build.

The frontend team's backend list of 19 Dec (BE-01 … BE-32, with a reason for each item not built) is in
[FRONTEND_REQUESTS_19DEC.md](FRONTEND_REQUESTS_19DEC.md).

## 0. Made by Claude on branch `Hamthan_Fix` (17 Dec: every item of this page)

Steps 16 and 17 of the plan, so Hamthan can test the whole product. Each repo has a branch `Hamthan_Fix` (from the
newest branch: CRM and CMS `vercel_version1`, website `rizwan`); every commit type-checks, lints and builds, and the
sample backend (`lib/demo`) follows each change. Take what is useful, change what you like.

| Repo (owner) | Commits | Done there |
|---|---|---|
| Website (Rizwan) | `9031e44`, `feb6d3d` | 1.1 `ask_contact` ignored, the chat copy sends `source: "chat"`; 1.2 Telegram on the enquiry card ("Continue on Telegram" from `telegram_url`); 1.3 thinking-step lines; 1.4 the 40-second greeting; 1.5 `visitor_key` (90 days); 1.6 `?continue=` with "Welcome back"; 1.7 the API's own error words (`detail`); 1.9 "1 unit = 1,000 pcs" and "20 units per shipping carton" on product pages; 1.10 no CMS address is logged and shown in development; 1.11 line breaks. 1.8 needs nothing in the site: it has no move rules of its own (every turn and every page move is the backend's, whose instant resolver follows `vectors/site-nav.json`). The 10 Dec Tailwind setup needs `npm ci` once. |
| CRM (Nishath) | `c5ca2b2`, `edf72d7`, `5003fa9` | 2.1 the board by buyer (the default view), what each deal is for (`products`), the link from a "Probably ..." line; 2.2 no PAYMENT, "Quotation in progress"; 2.3 ✓✓; 2.4 correcting phone / email / Telegram with "These details now belong to this buyer" and the expired details; 2.5 separate takeover buttons (the manager too) and Approve / Correct / Reject for the manager and the MD on Approval 2; 2.6 the approver's name and the sending on every version; 2.7 Add product, deleted items in full, one company; 2.8 the price-list check, preview and apply, the overlapping tier marked; 2.9 the ERP file's own columns, the import warnings, the import history, pieces per unit and units per shipping carton, a line's carton plan; 2.10 / 2.10a kill switch per channel, one-time passwords, the email-code texts; 2.11 translations, the flags' purpose and default, the boards' refusals (the text chips were there); 2.12 freight, the extra terms in English and Arabic, Quote by hand; 2.13 win-back, Telegram alerts; 2.14 the buyer's local time, the printing on the line |
| CMS (Nishath) | `5a51975`, `24699a6`, `e27c11b` | 3: the 503 texts (the API's `detail`); the sign-in note (#333); deleted documents in full (every version, `GET /v1/cms/deleted/{collection}/{key}`, 17 Dec); a new product from the CRM (an ERP item with no website page, or one the manager added) named "CRM catalogue" with "check it and publish"; a "Never published" filter on every list |

## 1. Website (Rizwan)

### 1.1 No contact card in the chat (#176, #177)

The assistant no longer shows a contact card, a form or tick boxes. It asks for the name, phone or email in plain words
and the visitor types them in the normal message box, like any chat app. Remove the inline contact card; the
`ask_contact` and `fill_enquiry_desk` site actions are no longer sent (backend: **built 16 Dec, step 3**: the
assistant has no such tools any more; old sessions may still carry one, so ignore it). The **enquiry desk page stays**
for visitors who use it on their own; the assistant never sends anyone there and never fills it in. Consent is the
visitor's own typed words ("yes, send it on WhatsApp"), kept by the backend.
When the visitor chooses WhatsApp, the assistant may give a **wa.me link** (#165, built 16 Dec, step 6): show links in assistant messages as tappable; it opens WhatsApp with a short message to send.
**Check:** ask for a quotation in the chat; no card appears; the details you type are used and never asked again.

### 1.2 Telegram on the enquiry card (#226)

The enquiry card on the page gets a **Telegram** choice beside WhatsApp and email: send `"channel": "telegram"` in
`POST /v1/public/enquiries`. The answer then carries `telegram_url`, the signed link to the bot: show it as a button
("Continue on Telegram"); it is `null` when no Telegram bot is set up (then say we will reply by phone or email).
Backend: **built 16 Dec (step 5)**.
**Check:** choose Telegram, send, tap the link: the bot opens and continues the conversation.

### 1.3 Thinking steps while the assistant works (#313)

The chat stream gets a new SSE event **`status`** with `{"step": "<key>", "text": "<line>"}` ("Looking up aluminium
containers…", "Preparing your answer…"). Show the text as a small grey line under the typing indicator; replace it
with the next status, then with the reply; never keep it in the history. The first one, "Preparing your answer…"
(`step`: `status_thinking`), comes at once; then at most one per kind of step (`status_looking_up`,
`status_checking`, `status_details`, `status_quote`). The texts are in the visitor's language (English and Arabic
first). Backend: **built 16 Dec (step 5)**. A turn never waits more than 25 seconds: past that the reply is the short
"Let me check that for you" line with a question (#243).
**Check:** ask about a product; one or two short lines appear, then the answer.

### 1.4 One greeting for a new visitor (#233, #308)

A visitor who has **not written** after about **40 seconds** gets **one** short greeting from the assistant, written for
the page they are on. The widget runs the 40-second timer (from page load, paused while the chat is open and typing)
and then sends `POST /v1/public/sessions/{id}/events` with `{"type": "greeting", "seconds": 40, "context": {...}}`; the
backend decides whether to answer (never for a returning visitor recognised by 1.5 or 1.6, never after the visitor
wrote) and `reply` is the greeting: show it like any assistant message. Once a visit. Backend: **built 16 Dec (step 5)**. **Check:** open a product page in a fresh browser and wait 40 s: one greeting; reload: none again.

### 1.5 Remember the visitor's browser for 90 days (#182)

On the first visit create a random id (16-128 letters, digits, `-` or `_`, e.g. a UUID without braces) and keep it
**90 days** in `localStorage` (key `kx_visitor_key`); send it with `POST /v1/public/sessions` as `visitor_key`. The
backend stores only its hash: a key seen before means a returning visitor (no greeting). On the first message of a
visit from such a browser, the salesperson gets a "probably <buyer>" note on the deal when an earlier visit's deal
belongs to a saved buyer; the assistant uses nothing of that buyer's until the visitor gives one matching phone or
email. Backend: **built 16 Dec (step 5; the "probably <buyer>" note step 7)**.
**Check:** chat, give your phone and email, come back the next day in the same browser: you are not asked again.

### 1.6 The "continue the chat" link (#299)

The quotation message and the Requirement Summary email carry a link `<website>/?continue=<token>` (valid 30 days;
the WhatsApp summary template gets it once Meta approves the new template). When the site opens with `continue`, pass
the token to `POST /v1/public/sessions` as `continue_token` and open the chat; the answer's `continued: true` means
it continues as that buyer, on their deal (show "Welcome back"); `false` (an old or broken link) is an ordinary visit.
Backend: **built 16 Dec (step 5)**. **Check:** open the link on another device: the chat
knows you.

### 1.7 Show the real error, not "I'm not available right now" (#224, #312)

When the API refuses a request (4xx with `application/problem+json`), show the visitor the problem's `detail` text
(it is written for people: what is wrong and how to fix it, e.g. "That phone number is missing the country code").
Keep the generic "I'm not available right now" only for a network failure. A 5xx or a stream `error` event now
carries a `message` written for the visitor too (e.g. "Sorry, something went wrong on our side while answering.
Please send your message again in a moment."; the day's limit: "Our online assistant has reached its limit for
today. Please send your enquiry with the form on this page and our sales team will reply."): show it. Backend:
**website texts built 16 Dec (step 5)**; #231 built 16 Dec (step 9): a phone or email the visitor typed that cannot
be read (identify, the enquiry form) answers `422` with `reason` `invalid`, `field` (`phone` / `email`) and `detail`
"That phone number does not look right: write it with the country code, for example +971 50 123 4567." (or the
email's own line): show `detail` next to the field. When the MD or the manager switches the website assistant off
(#278, step 10), a message answers `503` with "Our online assistant is paused just now. Please send your enquiry with
the form on this page and our sales team will reply.": show it and the form.

### 1.8 The page follows the product named (#293, #296, #305)

> **Changed 26 Dec (#379):** only a **product number** moves the page at once. A family, a page and the factory film are
> moved by the assistant a little later, so the check below now shows the containers page after some seconds, not at
> once. The website needs no change; a layer 0 of your own follows the `expect` of `vectors/site-nav.json`.

The assistant moves the page when a product or a family is named, without "show me": a code opens that product, a
family name opens the family page and the reply lists up to five products. The website's own copy of the move rules
(layer 0) must follow `docs/handoff/vectors/site-nav.json` (backend: **built 16 Dec, step 5**; the new vector: "do you
have aluminium containers for biryani takeaway?" opens the containers family: a family name moves the page at any
length, without a "show me" word). **Check:** type "do you have aluminium containers?": the containers page opens.

### 1.9 Units and cartons (#282, #284)

A **unit** is the ERP pack (e.g. 1 unit = 1,000 pcs); quantities and prices are per unit; a **carton** is only the
shipping carton (units per carton, set per product). Product pages show the packing as "1 unit = 1,000 pcs" and, when
set, "20 units per shipping carton". **Built 16 Dec (step 12):** the CMS product's specs carry `units_per_carton`
(from the CRM product, for example "20") beside `pieces_per_carton` (the pieces in one unit); show "20 units per
shipping carton" when it is set. The assistant says quantities as "20 units (20,000 pcs)" and asks when a quantity is
unclear (#331).

### 1.10 A visible warning when the CMS address is missing (#254)

If the site is built without the CMS base URL, show a clear warning in development (and log it), never silent
built-in text; every section reads the CMS (`/v1/content/*`).

### 1.11 Line breaks in the assistant's replies (#179)

Some replies have line breaks: the contact check ("Just to check the details we have for you:" then one line each
for the name, email, phone and country, then "Is everything correct?") and the links the assistant puts on their own
line. Show them as line breaks in the chat bubble (CSS `white-space: pre-line`); the `delta` events keep each break.
The visitor answers in the normal message box (no buttons). Backend: **built 16 Dec (step 7)**.
**Check:** give your name, email, phone and country in the chat: the next reply lists them on separate lines.

## 2. CRM screens (Nishath)

### 2.1 The pipeline shows the buyer first (#180)

One card per **buyer** (name, company, phone and email with ✓✓ when confirmed, see 2.3) holding the buyer's deals (one
per product, each with its stage); an unidentified website visitor's deals sit on a "Website visitor (not identified)"
card and move under the buyer's card once the visitor is identified. Backend: **built 16 Dec (step 7)**:

- `GET /v1/deals/buyers`: the board by buyer, a page of cards `{contact_id, name, company {id, name}, phone, email,
  confirmed, identified, last_activity_at, deals: [deal rows]}`, newest activity first; the same filters as
  `GET /v1/deals` (`stage`, `owner_user_id`, `contact_id`, `country`, ...); `limit` counts cards, `next_cursor` as
  usual. `identified: false` = show "Website visitor (not identified)". A salesperson gets only the buyers of their
  own deals.
- Every deal row (`GET /v1/deals` items, `GET /v1/deals/{id}`) now has `contact_id`, `buyer_name`,
  `buyer_confirmed` (✓✓) and `buyer_identified`; `GET /v1/deals?contact_id=...` lists one buyer's deals.
  **17 Dec:** and `products`: what the deal is for (each line's product name, else the buyer's words, in line
  order), so a card reads at a glance.
- A deal whose visitor wrote from a browser that came before may show a timeline line of kind `probable_buyer`
  ("Probably Fatima: the same browser as their earlier website visit (deal D-...)"; `ref_type` `contact`, `ref_id`
  the saved buyer's id, for a link: on `GET /v1/deals/{id}/timeline` since 17 Dec) (#182). Nothing moves until the
  visitor's phone or email matches.

**Check:** open the board by buyer: one card per buyer with their deals; a new website visitor shows as not
identified.

### 2.2 Stages without PAYMENT; "Quotation in progress" (#319, #320, #321, #193, #327)

- Remove the **PAYMENT** stage everywhere (columns, filters, dashboards): **WON** comes straight from READY_TO_CLOSE.
  The stage lists in the API no longer contain `PAYMENT`.
- **Mark WON** (`POST /v1/deals/{id}/won`) takes the advance in the same call, optional: `{"expected_reorder_date":
  ..., "advance": {"amount": "5000", "currency": "AED", "method": "bank transfer", "paid_on": "2026-12-20"}}` (every
  field optional, as the payment form). `POST /v1/deals/{id}/payments` now works in READY_TO_CLOSE and on a WON deal
  (a later balance); it never moves the stage. `POST /v1/deals/{id}/stage` with `WON` answers 422 `own_action`.
- A QUALIFIED deal whose quote waits for Approval 1 shows a **"Quotation in progress"** badge (field
  `quotation_in_progress` on `GET /v1/deals` items and `GET /v1/deals/{id}`); the deal moves to QUOTATION only when
  the approved quote is **sent**, and to NEGOTIATION when the buyer replies. A revised quote keeps the deal in
  NEGOTIATION, with the badge until it is sent. A refused move says why in `reason`: `needs_quote_sent`,
  `needs_final_quote`.
Backend: **built 16 Dec (step 4)**. **Check:** a full enquiry (with the delivery date) drafts a quote by itself; the
badge shows; approve: the stage moves when the quote is sent; the buyer replies: NEGOTIATION.

### 2.3 Contact confirmed by the buyer: ✓✓ (#179)

Show a double tick beside the buyer's contact details when `confirmed` is true: on the contact (`GET /v1/contacts`,
`GET /v1/contacts/{id}`: `confirmed`, `confirmed_at`), on the deal page (`contact.confirmed`) and on the board
(`buyer_confirmed`, a card's `confirmed`). It means the buyer confirmed, in the chat, the name, phone and email we
hold now; a detail that changes loses the tick until the buyer confirms it again (the assistant shows only that
detail). The deal timeline says what the buyer confirmed (kind `contact`). The quotation never waits for it.
Backend: **built 16 Dec (step 7)**. **Check:** a buyer who answers "yes" to the check gets ✓✓; change their phone:
the tick goes.

### 2.4 Correcting a buyer's phone, email or Telegram (#216, #217, #297)

Staff (the deal's salesperson, the manager, the MD) can edit a buyer's phone, email or Telegram id; a value that
belongs to another buyer is refused with a clear reason. One action **"These details now belong to a new buyer"** (a
note is required) marks them expired on the old buyer (kept in its history) and gives them to the new one. Backend:
**built 16 Dec (step 7)**:

- `PATCH /v1/contacts/{id}` also takes `phone`, `email`, `telegram_chat_id` (null clears one) and an optional `note`
  (why; kept with the old value). A value another buyer holds: **409** with the reason in `detail` ("This phone
  already belongs to another buyer in the CRM. If it really is this buyer's now, use 'these details now belong to a
  new buyer' with a short note."); show it and offer the action below. Admin / IT accounts get 403.
- `POST /v1/contacts/{id}/claim-details` with `{"phone": ..., "email": ..., "telegram_chat_id": ..., "note": "..."}`
  (at least one detail; `note` required, 3-500 characters): "these details now belong to this buyer". Each detail is
  taken off the buyer who held it, kept there as an expired detail with the note, and given to this buyer; their deals
  stay where they are. Answers the contact as `GET /v1/contacts/{id}`.
- `GET /v1/contacts/{id}` (and the two calls above) now include `expired_details`: `[{kind, value, note,
  new_contact_id, by_user_id, at}]`, newest first. Show them on the contact page as history ("expired").

**Check:** type another buyer's phone on a contact: the reason shows; use the action with a note: the old buyer shows
the number as expired with your note.

### 2.5 Buttons (#215, #220, #168)

- MD **and manager**: "Take over" / "Hand back" (backend: exists today, `POST /v1/deals/{id}/takeover` and
  `/handback`; the manager's right comes in step 10).
- Salesperson: "Take over chat" / "Give back to AI" (backend: exists today, `POST /v1/deals/{id}/channels/takeover` and
  `/channels/release`).
- The **final quotation** gets the same approval screen as Approval 1: Approve / Correct / Reject, with MFA (backend:
  exists today, the "final" approval through `POST /v1/approvals/{id}/decision`).

### 2.6 Quotes page, approver names (#218, #214)

The deal's quotes page shows every version side by side with its lines, the approval result, who decided and when it
was sent; approvals show the approver's **name**, not an id. Backend: **built 16 Dec (step 11)**:

- `GET /v1/deals/{id}/quotes` (newest first) and `GET /v1/quote-versions/{id}`: each version has `lines` (as the PDF
  prints them; `line_type` is `product` or `freight`), `approval` (`kind`, `status`, `decided_by`, `decided_by_name`,
  `decided_at`, `decision_note`; null before any approval), `sent_at` (null until sent) and `sent_channels` (for
  example `["whatsapp", "email"]`).
- `GET /v1/approvals` and `POST /v1/approvals/{id}/decision`: `assigned_user_name`, `approver_name` and
  `decided_by_name` beside the ids ("Approved by Sara").
- Check: approve and send a quote, open the deal's quotes page: "Approved by Sara, sent 16 Dec 14:05 on WhatsApp".

### 2.7 Create, edit and delete almost every field (#317, #318, #205, #199)

- Staff can create, edit and soft-delete almost every field; **five records stay read-only** (a sent quotation: revise
  it instead; approvals given; the audit history; consent proofs; the messages).
- **Add product** (one product at a time). Backend **built 16 Dec (step 12)**: `POST /v1/products` (manager / MD,
  MFA) with the product workbook's columns (`code`, `name`, `category_code`, optional `category_name` for a new
  category, `unit`, `moq`, `carton_qty`, `lead_min`, `lead_max`, `custom_printing`, `active`, `website`, and the
  website texts `shortDescription`, `descriptionText`, `material`, `capacity`, `dimensions`, `thickness`,
  `colours`, `lidOptions`); 409 `product_exists` (the code exists: edit that product), 422 `product_invalid` with
  `errors` (field, error), for example a price in a website text. Its text goes to the CMS as a draft.
- **Deleted items** for the manager and the MD only: each deleted record in full, who deleted it, when, why, its
  history timeline, and Restore. Backend **built 16 Dec (step 12)**: `GET /v1/deleted` (the list, as before),
  `GET /v1/deleted/{kind}/{id}` (`details`: every field of the record; `history`: every change, oldest first, with
  `action`, `at`, `actor_name`, `before`, `after`), `POST /v1/deleted/{kind}/{id}/restore`.
- **One company** (#211): `GET /v1/companies/{id}` (built 16 Dec).

### 2.8 Price list upload (#210, #212)

A file with bad rows answers **422** with every bad row and what is wrong; show them. A **preview** step shows every
tier with its old and new price and the open quotes that would expire; then **Apply**; a price that moves more than a
set percentage needs an extra confirm. Backend: **built 16 Dec (step 11)**:

- Upload the file to `POST /v1/price-list/import?dry_run=true` first: nothing is saved. The answer lists `tiers`
  (each uploaded tier: `sku`, `min_qty`, `max_qty`, `old_price`, `new_price`, `old_min_price`, `new_min_price`,
  `move_pct`, `big`), `errors` (the bad rows), `expiring_quotes` (`deal_number`, `version_no`, `changed_lines`,
  `direction`, `negotiated`: a negotiated one keeps its own end date) and `needs_confirm`.
- **Apply** sends the same file to `POST /v1/price-list/import`, with `confirm=true` when `needs_confirm` was true.
  Bad rows answer 422 `price_list_rows` with `errors` (row, field, error); a big move without the confirm answers 422
  `price_list_big_change` with `big_changes`. The percentage is the setting `pricing.big_change_pct` (30).
- A price tier edit that overlaps another tier answers 422 `tier_overlap` naming it ("overlaps the tier 10,000 -
  49,999 units") with its `tier_id`: show the text and highlight that tier. Tier quantities are in the item's units.
- Check: a file with one bad row lists that row and changes nothing; a price 40 % higher shows the confirm step.

### 2.9 ERP screen, import history, units (#287, #283, #288, #282, #284)

- The ERP items screen shows the **Excel's own column names and values**: Part No, Item Description, Brand, Unit,
  Quantity, and the new **Category**; the import report warns about rows with an empty category.
- An **import history** list: every ERP import and product workbook upload, when, who, the file, rows, created,
  updated, errors.
- "Carton" labels that meant pieces per unit become **"Pieces per unit"**; a product field **units per shipping
  carton**; a deal line can change its carton plan.

Backend, **built 16 Dec (step 12, part 1)**:
- `GET /v1/catalogue/erp-items`: each item has `category` and `excel`, the row exactly as the file wrote it (its
  own headers: `PartNo`, `Item Description`, `Brand`, `Unit`, `Quantity`, `Category`); show `excel` unchanged.
- `POST /v1/catalogue/erp-import` answers `no_category` (rows with an empty Category) and `no_category_rows` (the
  first 100, "line 12: 8325-01 ARF 1*1000 PCS (...)"): show them as a warning.
- `GET /v1/products/{id}` adds `erp_category` and `packing_items` (the ERP packing items whose description names
  the product's model: outer cartons, lids; `sku`, `description`, `brand`, `packing`, `category`).
- `GET /v1/catalogue/imports`: the import history (`kind` erp / workbook / price_list, `at`, `by_name`,
  `file_name`, `rows`, `created`, `updated`, `errors`, `cms_drafts`). Send the file's name as `file_name` on
  `POST /v1/catalogue/erp-import`, `POST /v1/catalogue/workbook/apply` and `POST /v1/price-list/import`.
- **Built 16 Dec (step 12, part 2):** the product has `pieces_per_unit` (label "Pieces per unit"; the old
  `carton_qty` still works) and `units_per_carton` ("Units per shipping carton"), on `GET`/`PATCH /v1/products/{id}`
  and `POST /v1/products`; a quote line adds `pieces_per_unit`, `units`, `unit_pack_price` (label them as units,
  not cartons). On a deal line the salesperson sets "Units per carton" with `units_per_carton` on
  `PATCH /v1/deals/{id}/requirements/{line}`: the cartons are recounted and the plan is confirmed.
- The ERP import answers `cms_new_products` (for-sale items sent to the CMS as draft products) and
  `website_not_in_erp` (published website products no ERP item has: a warning to show).

### 2.10 Kill switch, rights, sign-in (#278, #168, #274, #277, #280, #270)

- The kill switch gets **one switch per channel** (WhatsApp, email, Telegram, calls, website chat, website voice) next
  to the levels, for the MD **and the manager**; the manager also manages channel accounts. Backend: **built 16 Dec
  (step 10)**: `GET /v1/admin/kill-switch` now has `channels` (`{whatsapp, email, telegram, phone, web_chat, voice}`:
  `true` = switched off); `PUT /v1/admin/kill-switch/channels/{channel}` with `{"off": true|false}` (admin, manager,
  MD, with the authenticator; answers the whole state); the level stays `PUT /v1/admin/kill-switch`, now also for the
  manager. The channel accounts (`/v1/admin/channel-accounts`) and **Take over / Hand back** on a deal (`POST
  /v1/deals/{id}/takeover`, `/handback`) are open to the manager too; hand-back is for the person who took it over,
  or the MD.
- A buyer who asked for their data to be deleted and confirmed it (#303) is hidden at once with their deals; they
  appear in **Deleted items** with the reason "The buyer asked for their data to be deleted (#303)", and the deal
  timeline says the erase date. Restoring the buyer before that date (`POST /v1/deleted/contact/{id}/restore`) also
  brings back the deals hidden with them and cancels the erase; the manager gets a reminder the day before.
- Settings: the **lock-out** attempts and minutes; a locked sign-in shows "try again in N minutes" (`Retry-After`).
- Users: a one-time password works **24 hours**; a **Re-issue** action (the admin, manager and MD at any time, #334,
  17 Dec); an authenticator code refused says why (code reused, phone clock off, scan the newest QR).
Backend: **sign-in built 16 Dec (step 9)**; the kill switch per channel and the manager's rights in step 10:

- **Settings** (`GET /v1/settings`, `PUT /v1/settings/{key}`, manager / MD / admin with the authenticator): three new
  rows `auth.max_failed_attempts` (5: wrong tries from one PC), `auth.account_lock_failures` (50: from all PCs, never
  below the first) and `auth.lockout_minutes` (15). A value that breaks the rule gets `422` with the reason.
- **Sign-in screen:** a lock-out is `429` with `detail` "too many failed attempts; try again in N minutes" and a
  `Retry-After` header (seconds): show the text, and you may count down. A one-time password used after 24 hours:
  `401` "your one-time password has expired: ask your manager for a new one". A refused authenticator code: show
  `detail` as it is ("this code was already used: wait for the next code ...", "... your phone's clock seems off
  ...", "this code comes from an older QR code ... scan the newest QR code"); the same on `POST
  /v1/auth/totp/confirm` while setting up.
- **Users screen:** each user has `temp_password_expires_at` (a one-time password waiting, until then; null: none).
  **New one-time password**: `POST /v1/users/{id}/one-time-password` gives `{temporary_password, expires_at}` (show
  it once); the admin, the manager and the MD at any time (#334, 17 Dec; the old admin `403` "a one-time password is
  still valid" is gone); nobody for themselves (they use Change password, or **Forgot password?** on the sign-in
  screen: `POST /v1/auth/password/reset/start`, then `/finish` with the emailed code); the MD's own only through the
  server; the manager not for the admin account. **Locked PCs**: `GET /v1/users/{id}/lockouts` gives
  `{account_locked_until, pcs: [{ip, failures, locked, seconds_left}]}` (locked ones first); **Unlock** (`POST
  /v1/users/{id}/unlock`) clears the account and every PC.
- **The MD changes** (#169): no screen; IT runs `kx md transfer --to <email>` (or `kx md reset-mfa` for a lost
  authenticator) on the server; both are in the audit.

**Check:** set the attempts to 3 in Settings, type a wrong password 3 times: the wait shows; the Users screen lists
the PC; Unlock clears it. Switch **website chat** off: the website's assistant answers with the form message; switch it
on again.

### 2.10a Sign-in with the email code is enough; the delivery asked once (17 Dec: #333, #335)

Backend: **built 17 Dec (step 13b)**.

- **Either second step (#333):** a sign-in with the **email code** now has the same rights as one with the
  authenticator app (approvals, prices, settings, users, by role): the tokens say `mfa: true` with `amr: ["pwd",
  "email"]`. Remove any banner or disabled button that asks an email-code user to "sign in with the authenticator to
  approve". Only two places still want the authenticator: replacing an **active** authenticator (`POST
  /v1/auth/totp/enrol` answers `403` from an email-code session: show "sign in with your authenticator app to replace
  it"), and the break-glass admin account (offered only the authenticator at sign-in). A `403` with `detail` "sign in
  again with the authenticator code or the email code to do this" now only means an old session: send the person to
  the sign-in screen.
- **Delivery asked once (#335):** a quote the CRM drafts again keeps the delivery time and place of the deal's last
  version, so **Approve** no longer waits for the salesperson to type them every time. Keep the "Select a delivery
  time" hint only for a deal whose first quote has none (a product without a default lead time); Revise stays the
  place to change it (it already opens with the current text).

**Check:** sign in with the email code as a salesperson and approve a quote; request a quote again on a deal whose
last version had a delivery time: the new version shows it and Approve is enabled.

### 2.11 Other languages, feature flags, message texts, errors (#323, #264, #271, #312)

- Beside a buyer message or AI reply that is not in English, show its **English translation**. Backend **built 16 Dec
  (step 13)**: each line of `GET /v1/deals/{id}/timeline` has `summary_en` (null for an English line, or for a few
  seconds while the AI writes it: show the original only, and the English when it is there); a buyer message in
  `GET /v1/inbox` has `title_en`. The original (`summary`, `title`) stays as written; show both, the English
  marked "Translated". Staff messages in another language get one too.
- Feature flags show each switch's purpose and default: `GET /v1/feature-flags` gives `purpose` and `default`
  (built 16 Dec, step 12; the four unused switches are gone).
- Message texts: the placeholders (`{hours}`, `{name}` …) shown as chips that must be kept (backend: exists today,
  `GET /v1/texts` lists them; **built 16 Dec, step 13**: an edit without one answers 422 "keep {hours} and {name} in
  the text: they carry the real values", #271).
- Dashboards and reports (#257, **built 16 Dec, step 13**): a query parameter the route does not know answers 422
  `unknown_parameter` with `fields` naming it (a misspelt `date_form`); show the detail.
- Errors: show the API's `detail` text plainly (backend: clearer texts in step 9).

### 2.12 Quotes: freight, terms, failures, the email copy (#322, #219, #206, #148, #209, #151)

Backend: **built 16 Dec (step 11)**.

- **Freight line (#322):** "Revise quote" gets a Freight amount (in the quote currency) and an optional description:
  `freight`, `freight_description` on `POST /v1/deals/{id}/quotes/revise` (and on the change request's revise); 0
  removes it, no value keeps it. The quote's lines show it with `line_type: "freight"`. With delivery, pick the
  Incoterm too (for example DAP).
- **Terms (#219):** Settings > Message texts lists `buyer.quote_terms_validity`, `buyer.quote_terms_delivery` and
  `buyer.quote_terms_exw` (the validity line prints only on a quotation that has an end date); Settings shows
  `quote.extra_terms` (an English and an Arabic text printed last; no amounts). Bank details: Settings > Company
  (`PATCH /v1/company`). Until the real ones are typed the quotation prints the mock ones, and production refuses to
  send a quote: 422 `letterhead_incomplete` with `fields`.
- **A quote that cannot be made (#206):** "Request quote" (`POST /v1/deals/{id}/quotes`) answers 422 with the line and
  the cause (`reason`: line_not_matched, line_no_quantity, priced_by_hand, price_missing, below_moq, outside_tiers;
  `requirement_id`, `sku`, `detail`): show the detail and a **Quote by hand** button
  (`POST /v1/deals/{id}/quotes/manual`).
- **Hand prices (#209):** a manual quotation at or above the minimum goes straight to the salesperson's approval;
  below it, or with no minimum known, to the manager first. No screen change.
- **"Here and by email" (#148):** no screen change. The deal's timeline says the same quotation goes to the buyer's
  email, and the quotes page's `sent_channels` lists both.
- **Two decimals (#151):** the AI's offers have 2 decimals per unit. No screen change.

### 2.13 Win-back message after LOST, staff alerts on Telegram (#232, #149, #258)

Backend: **built 16 Dec (step 13)**.

- **Win-back (#232):** three days after a deal goes LOST, the salesperson's inbox gets an item of kind `winback`
  (`ref_id` = the task). Open the deal's win-back panel: `GET /v1/deals/{id}/winback` gives `{task_id, status,
  channel, draft, sent, lost_at, created_at}`; `status` is `drafting` (the AI is writing it: "the AI is writing the
  message…"), `ready` (show `draft` in an editable box), `write` (the AI could not write it: an empty box), `sent` or
  `skipped`. Buttons **Send** (`POST /v1/deals/{id}/winback` `{"action": "send", "text": <the edited text, or omit
  for the draft as it is>}`) and **Skip** (`{"action": "skip"}`). Show refusals' `detail`: 422 `unapproved_price`
  (no price, discount or percentage), `drafting`, `empty`, `opt_out`, `template` (WhatsApp's 24-hour window is
  closed and the win-back template is not approved yet), `no_address`, `kill_switch`; 404 when no win-back waits.
  The inbox item's **Done** answers 422 `closes_itself`: use Send or Skip. The deal stays LOST. Settings shows
  `winback.enabled` (off = no win-back messages) and `winback.template`.
- **Telegram alerts for staff (#149):** on the user's own profile, a **Get alerts on Telegram** button: `GET
  /v1/auth/me/telegram-link` gives `{url, linked}` (the link is valid 24 hours; 503 `telegram_unset` while the bot is
  not set up); open the `url` (t.me) and press Start in Telegram; the CRM tells them there, and `GET /v1/auth/me` then shows
  `telegram_linked: true`. Email alerts are now on for everyone by default (each may turn them off in their alert
  channels).
- **The user list (#258):** admin, manager and MD may read it (no screen change).

**Check:** mark a test deal LOST, run the daily check (or wait for 09:13): the inbox shows the win-back item; edit
the text, add "AED 5": Send is refused; remove it and Send: the timeline shows the message out.

### 2.14 From the live end-to-end test (17 Dec, step 14)

Backend: **built 17 Dec (step 14)**. Small screen changes only.

- **Two new message texts (#243):** Settings > Message texts (`GET /v1/texts`) lists `ai.offer_per_unit` ("Our offer is
  {currency} {amount} per unit of {pieces} pcs.") and `ai.offer_per_piece` ("Our offer is {currency} {amount} per
  piece."), English and Arabic. The AI says this line when its own reply left the offer out, or when a website reply
  would take longer than 25 seconds. Show `{currency}`, `{amount}` and `{pieces}` as chips that must be kept (an edit
  without them answers 422, as for every text).
- **The buyer's time zone:** a new buyer's `timezone` (on `GET /v1/contacts/{id}` and the deal's contact) now comes
  from their phone number's country, or from the delivery country when only an email is known (a Saudi buyer:
  Asia/Riyadh); follow-ups and every message keep to the buyer's own hours. Show it on the contact panel ("Buyer's
  local time: 14:05, Asia/Riyadh") with the edit staff already have (`PATCH /v1/contacts/{id}` `timezone`).
- **Printing before the first quote (§23 scenario 5):** a printed item the buyer asks for before the first quotation
  is saved on the requirement (`spec.printing` with the buyer's words) and its quotation becomes a **Pricing needed**
  task for the salesperson; it is never quoted at the plain item's list price. Show `spec.printing` on the
  requirement line ("Printing: our logo in 2 colours").
- **Offers per ERP unit (#151):** the AI's offers are worked out and said per ERP unit with two decimals ("AED 54.50 per
  unit of 500 pcs"). The quotation itself is unchanged. No screen change.
- **Approval reminders (§16):** the reminders and the manager's escalation of an unanswered approval now really
  arrive (they were dropped before). They are the existing inbox and alert items; no screen change.

**Check:** a website chat asks for "plastic containers with our logo printed": the deal's requirement shows the
printing and the inbox a Pricing needed task; Settings > Message texts lists the two offer lines.

## 3. CMS screens (Nishath)

- **Preview and media** (#275, #276): when the preview address or the media storage is not set, the API answers a clear
  message; show it (backend: **built 16 Dec, step 13**: 503 with `detail` "the website preview address is not set",
  "media storage is not set" or "media storage cannot be reached").
- **ERP items as draft products** (#173): for-sale ERP items with no website page arrive as **draft** products for the
  manager to check and publish; a warning lists website products that are not in the ERP (backend: steps 12-13).
- **Deleted items** as in 2.7: `GET /v1/cms/deleted/{collection}/{key}` (manager / MD, built 17 Dec) gives a deleted
  document in full, every version newest first with its content, who saved or published it and when.

## 4. What these decisions replace in the older hand-off

- `BUGFIX1_FRONTEND_CHANGES.md`, "15 Dec" section: the chat's `source` on `POST /v1/public/sessions/{id}/contact`
  (card or chat copy) is no longer needed once the card is gone (#176).
- `FRONTEND_GUIDE.md` step 5 (the contact card and the nudges): the contact card goes (#176); the nudges gain the
  greeting for new visitors (#233, #308).
- `WEBSITE_API.md`: the `ask_contact` action is retired with WP-H8.
