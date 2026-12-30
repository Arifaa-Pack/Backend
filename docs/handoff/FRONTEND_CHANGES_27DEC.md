# Frontend changes for the 26 and 27 Dec decisions (backend branch `Debug_Logs`)

**Who reads what:** section 1 is for **Rizwan** (the website), sections 2 and 4 for **Nishath** (the CRM), section 3 and
4.3 for the **tester**. Section 4 is new: Hamthan's live-test list of 27 Dec (#384-#407). It is on `Hamthan_Fix` too,
after the commits below. The CMS screens did not change. Each change names its decision (`docs/OPEN_QUESTIONS.md` part 3, "#nnn"),
the API behind it and a short check. The exact schemas are in `CRM_API.md` and `WEBSITE_API.md`.

**State on 27 Dec:** everything below is built, in the backend and on the screens. The screens are on the
`Hamthan_Fix` branch of each frontend repo, on top of your own latest work:

| Repo | Your work it starts from | The screens on `Hamthan_Fix` |
|---|---|---|
| Website | `rizwan` 1b0e349 | 785c7c4 (9 files) |
| CRM | `Nishath` 9af7a15 | 372fb64 (47 files) |
| CMS | not touched | no change |

**What we need from you:** look through your part, tell us what you would do differently, and carry on from this
branch. Nothing counts as done until the whole application passes the end-to-end scenarios (#316).

## 1. Website (Rizwan)

### 1.1 The visitor picks the phone's country (#369)

- **What the visitor sees:** a button with the flag and the code, then a box for the local number only. The list
  opens with the UAE, India, the USA and China, then every other country, with a search in English and Arabic. The
  enquiry desk and the phone version of the form share one choice.
- **Typing help:** a number that is typed, pasted or filled in by the browser with `+91` or `0091` picks its country
  by itself.
- **Who checks the number:** the backend checks the whole number. Its reason ("too short for the UAE, for example …")
  now shows under the field.
- **Files:** `src/lib/phone.ts`, `src/sections/contact/phoneCountry.ts`, `enquiryDeskClient.ts`, `src/i18n/ar-client.ts`,
  `src/styles/contact.css`, `fonts.css`, `site/mobile.css`, and a small flag font with its licence. Windows draws no
  flag emoji, so the font is loaded there only (Twemoji art, CC BY 4.0).
- **Check:** pick India, type `98765 43210`, send: the request holds `+919876543210`. Type `123`: the reason shows
  under the field.

### 1.2 Four faults of the form fixed on the way

1. After sending on a phone, the confirmation comes into view (it stayed above the screen).
2. The unseen "Sealed" stamp no longer covers "Reply by", so that choice can be tapped.
3. The phone form can no longer be pushed sideways.
4. A refused number shows the backend's reason (see 1.1), not only "please check".

### 1.3 Nothing to build

- **Page moves (#379):** only a product number moves the page at once. A family or a page name goes through the AI, a
  little later. The move still comes in the backend's reply, so your code stays as it is. The cases are in
  `vectors/site-nav.json` (`expect` = at once, `later` = the AI).
- **"Enquiry reference ID" (#374)** and **the Telegram link (#365)**: only the backend's texts changed.

## 2. CRM (Nishath)

### 2.1 Units everywhere, the pieces beside them (#362, #363)

- **The rule** and every field are in [UNITS_STANDARD_26DEC.md](UNITS_STANDARD_26DEC.md). In short: read
  `pieces_per_unit` on each row. Above 1, the row is in units and priced per unit. 1 means pieces or kg.
- **Where:** price tiers, deal lines, quote lines, the revise and manual quote forms, the version compare, the change
  history and the ERP cost screen. `src/lib/units.ts` holds the words, so please use it for every new screen.
- **Manual quote:** each line has "Pieces per unit" (empty = pieces).
- **Foil:** the quantity and the price stay in kg. The rolls the buyer named are said beside the kg.
- **Fixed on the way:** the wide quote table had lost its units in the 22 Dec merge. The Catalog list shows the item's
  own MOQ first.

### 2.2 A quantity always goes with what it counts (#362)

A number sent alone is read as **units**. Every form that sends a quantity must send `unit` with it.

- **New deal:** `POST /v1/deals` has a new field `unit` (`pcs`, `units` or `kg`). The form has "Quantity" and "Counted
  in", and starts on pieces. Before, 5,000 pieces became 5,000 units of 500.
- **Product line:** a line in cartons or rolls keeps its own word in "Counted in". An item sold by kg switches to kg
  when it is picked.
- **Quantity on a quotation:** when a salesperson changes it on a revision, the deal's product line follows by
  itself.

### 2.3 The special price says what it is for (#362)

"Price per unit of 500 pcs (AED)", "Price per kg" or "Price per piece", with "Quoted now: AED 56.35 per unit of 500
pcs" above it and "= AED 0.1127 a piece" under the box. Before, `0.10` meant per piece went out as AED 0.10 a unit.

### 2.4 The price list's start date can be changed (#364)

- `PATCH /v1/price-tiers/{id}` takes `valid_from`. Send it only when the user changed it, as
  `YYYY-MM-DDT00:00:00+04:00` (Dubai).
- All quantity tiers of that price list move together, and the form says so.
- Refusals to show as they come: `price_list_gap` (the item would have no price until that date), `price_list_order`
  (it would jump over another list) and `price_list_units` (the item's pieces per unit changed, so a new tier needs a
  start date of its own).

### 2.5 The buyer's delivery date (#368)

- A quotation has `delivery_requested_date`, `delivery_from_buyer` and `delivery_warning`.
- Show `delivery_warning` above the approve buttons, as it comes: "Customer-requested timing: verify it, and update it
  if we can't meet the delivery date the customer asked for."
- The date is filled in on the revise form. The salesperson checks it and approves, or changes it.
- The buyer's changes in the chat now make **one** revision, after the buyer said yes. There is no new card for every
  mention.

### 2.6 A buyer's question is answered on its card (#376)

- A change request can have the type `question`. Its first button is "Answer", and it has no "Revise".
- `POST /v1/change-requests/{id}/answer` with `{answer, tell_buyer}`. The box "The AI sends it to the buyer" is
  `tell_buyer`.
- 422 `price_in_answer`: a price goes on a quotation, never in an answer.
- **Revise on the deal page leaves questions out.** If one is sent anyway, the backend refuses it (422
  `question_needs_answer`), also on "Resolve". Before, approving any revision closed the buyer's question with no
  answer.

### 2.7 Smaller changes

| Change | API | Where |
|---|---|---|
| Phone country picker on the new deal, contact and user forms (#369) | the full number, as before | `PhoneField.tsx`, `src/lib/phone.ts` |
| Empty enquiries are hidden. The button "Chats without a product" shows them (#367) | `visits=true` on `GET /v1/deals` and `/v1/deals/buyers` | pipeline toolbar |
| A reminder the buyer asked for is a task, "Contact the buyer" (#378) | task kind `callback` | Inbox |
| Priced items the website does not show, with a form to link them (#381; manager and admin) | `website_warning` on the product (`not_linked`, `not_published`), `PUT /v1/catalogue/products/{sku}/website-link` | Products |
| A new editable text, "Asking whether to revise the quotation" (gone again since 28 Dec: the order summary asks for the yes) | `ai.change_read_back` in the texts list | Message texts, by itself |

A message that never reached the buyer is now a task for the salesperson, with the reason (#382). It uses the existing
inbox, so there is nothing to build.

## 3. What the tester can check on the screens

1. **New deal by hand:** product "foil container", 5,000, "Pieces". Open the deal, pick an item of 500 pieces a unit:
   the line reads "10 units (5,000 pcs)".
2. **Special price:** on a deal with a sent quotation, press "Special price". The box says what the price is for, and
   the price of one piece changes while you type.
3. **A question:** ask the AI something it cannot know ("What is your monthly capacity?"). The deal shows a question
   card. Press Revise on the deal for another reason and approve: the question is still open. Answer it on its card:
   the buyer gets the answer.
4. **Cartons:** on a line of 10 cartons with no catalogue item, change 10 to 12: it stays cartons.
5. **Start date:** change one tier's date: all tiers of that list move.
6. **Phone:** pick a country, type the local number, save, and open the contact again: the full number is there.

The chat flows of the same decisions are in `TESTER_HELPER.docx`.

## 4. CRM: Hamthan's live-test list of 27 Dec (Nishath, and the tester)

All of it is built on the screens. The website and the CMS need no change.

### 4.1 What changed

| Screen | Change | API | Where |
|---|---|---|---|
| Everywhere | "Buyer agreed: finalize D-..." opens a pop-up with a sound, "Open the deal" and "Later" (#403) | notification kind `buyer_agreed`, `deal_id` | `BuyerAgreedAlert.tsx`; the bell now asks every 10 seconds, also in a hidden tab |
| Everywhere | An error says why and what to do (#400) | `detail`, `cause`, `fix`, `signed_in_as` in the error answer | `lib/api/client.ts` adds "What to do: ..." |
| Leads | A fourth view, **Visitors**, replaces the button "Chats without a product" (#386) | `GET /v1/deals?visits=true`; rows carry `last_message`, `last_message_at`, `messages` (the visitor's own) | `VisitorsList.tsx` |
| Requests, deal page | A price, quantity or product request has **Revise quote** as its main button and no "Answer" (#404) | `/answer` refuses it: 422 `needs_revision` | `RequestCard.tsx`, `needsNewQuote()` |
| Requests, deal page | A salesperson can press **Ask the manager**, with an optional note (#397) | `POST /v1/change-requests/{id}/ask-manager` `{note}`; 409 `already_escalated`, 422 `is_manager` | `RequestCard.tsx` |
| Catalog > Prices | A warning under a price tier that looks wrong (#395) | `warning` on the price tier | `PriceTiers.tsx` |
| Catalog | The packing items are off the product page (#398) | `packing_items` is still sent; do not show it | `ProductPanel.tsx` |
| Deal page | The item picker lists only what may be sold (#394) | `GET /v1/products?for_sale=true` | `useProductsForSale` |
| Orders | The tracking number shows only when there is one; "Shipped" does not need it (#402) | `tracking_ref` is optional | `DealOrder.tsx`, `OrdersScreen.tsx` |
| Settings > Prices | Only the dollar rate; the currency box and the country filter are gone (#385) | `GET` / `POST /v1/fx-rates` take only USD | `PricesSettings.tsx` |

After the live check of 27 Dec (nothing to build):

- A request made because our price list has no price for a quantity says so in `ai_notes`; the card already shows it.
- The timeline has a new kind, `quote_telegram_copy`: the quotation sent on Telegram after the buyer opened the link.
- A deleted deal's requests, tasks and counts are gone from every list and dashboard; restoring it brings them back.

### 4.2 For your next screens

- A picker that adds an item to a deal or a quotation uses `for_sale=true`. Any other code answers 422 `not_for_sale`.
- Show `fix` with every error. It is there only for signed-in staff.
- An amount never breaks in the middle: `whitespace-nowrap` on it.

### 4.3 What the tester can check

1. **Visitor:** open the website chat and write only "hi". Leads > Visitors shows the chat with a salesperson. Give a
   name: it moves to the board, and the salesperson is alerted.
2. **Agreement:** agree on a price in the chat and confirm the terms. The salesperson's CRM shows the pop-up with a
   sound within about ten seconds; "Open the deal" goes to that deal.
3. **Price request:** ask for a price below the minimum. The card has "Revise quote" and no "Answer".
4. **Stock:** mark a deal won: the item's stock goes down. Cancel the order: it comes back.
5. **Shipped:** mark an order shipped without a tracking number.
