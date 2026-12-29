# Frontend changes for the 28 Dec list (backend branch `Debug_Logs`)

**Who reads what:** section 1 is for **Nishath** (the CRM), section 2 for **Rizwan** (the website), section 3 for the
**tester**. The list itself is `fix.md` in the repository root; each change names its number there and its decision
(`docs/OPEN_QUESTIONS.md` part 3, #409-#424). The exact schemas are in `CRM_API.md`. The CMS screens did not change.

**State:** built in the backend and on the CRM screens. The screens are on the branch `Hamthan_Fix` of the CRM
repository, after the commits of 27 Dec. The website needs no code change.

## 1. CRM (Nishath)

### 1.1 The quotation forms: what you see is what is saved (fix.md 17-19, 33, 38, 39; #422)

- **`GET /v1/deals/{id}/quotes/form`** gives every form its start values: the order as it is discussed now, the buyer's
  own price, what is quoted now, the date, the place, the notes, and who a waiting quotation waits for. A form asks for
  it each time it opens and never uses the page's own copy.
- **Send back two values:** `base_version_id` (= `version_id`) and `order_key`. When the buyer or a colleague changed
  something meanwhile, the server answers 409 `old_version`; load the form again and say so.
- **`…/quotes/revise/check`** and **`…/quotes/manual/check`** work out the quotation while the salesperson types: prices,
  VAT, total, and whether the manager approves first and why (`needs_manager`, `reason_text`). They save nothing.
- **Empty means empty:** a delivery place, a cover note or a buyer note sent as "" is taken away; left out, it stays.
- **Refusals to show as they come:** `no_changes`, `delivery_time_no_date`, `currency`, `no_quotation`.
- **"Make final quote"** asks for the same form with `?final=true`: it starts from the quotation the buyer has. A line
  with a `why` (no price, or the freight) blocks the button.
- **Files:** `hooks/useQuoteForm.ts`, `components/quote/QuoteEditForm.tsx`, `ManualQuoteForm.tsx`, `FinalQuoteForm.tsx`,
  `QuoteFormParts.tsx`.

### 1.2 Who approves, and who approved (fix.md 38, 44)

- A version carries its `steps` (who, when, the note) and `manager_step` (waiting, approved, corrected or refused, and
  why). The box above the quotation and the label on the deal cards ("Waiting for manager") read them.
- **Approve always answers the step of the version on the screen** (`version.steps`), never the newest approval of the
  deal. A version that waits is written again when the buyer changes the order, and gets a new approval; an old screen
  then gets a 409 and loads again.

### 1.3 Requests: one card, the same everywhere (fix.md 4-6, 14, 32; #411-#413, #418)

- **One title and one set of buttons** on the Requests page, in the Inbox and on the deal. The server says what this
  person may do (`actions`), so do not work it out on the screen.
- **`waits_for`** says who acts next: `team`, `buyer` or `approval`. The Requests page has it as a filter; the counts are
  in `GET /v1/change-requests/counts`.
- **A price below the minimum** (`type` = `price`) is answered by the manager or the MD only:
  `POST …/{id}/price` (accept, or another price and quantity) and `POST …/{id}/price/decline`. The AI tells the buyer at
  once. Refusals: 409 `ask_changed`, 422 `above_offer`, `revision_waiting`, `price_in_reason`.
- **A question** shows the AI's own answer: `POST …/{id}/confirm` ("The answer is right") or `…/answer`.
- **Payment terms and samples** have no "Revise quote": a quotation does not answer them (422 `question_needs_answer`).
- **Files:** `components/requests/RequestCard.tsx`, `components/quote/PriceAsk.tsx`, `lib/api/change-requests.ts`.

### 1.4 Same buyer, or not (fix.md 1-3, 26, 47; #409, #410)

- A visitor who typed a saved buyer's phone or email is on that buyer's page (`visitors` in `GET /v1/contacts/{id}`),
  not in the list of buyers. The typed detail proves nothing.
- **"Same buyer"** = `POST /v1/contacts/{id}/same-buyer`, **"Not the same buyer"** = `POST …/not-same-buyer`. The second
  one takes back what the first one copied.
- `same_as` on a deal says who it may be, and why.

### 1.5 Smaller things

- **Unit prices** show all their decimals: use `formatPrice` for a price of one unit, `formatMoney` for a total.
- **A page that opens** shows its stored copy and asks for the newest one at once (`lib/api/use-api.ts`).
- **The contact form** sends only what was changed, and follows the link it was opened with.
- **A product line:** a date, city, country or description sent as `null` is taken off the line.
- **After the final quotation** the Quote card has "Change the order": it takes the deal back to Negotiation. "Revise" is
  refused until then.
- **Notes:** the note for the approver and the note to the buyer are both shown, each with its name.

## 2. Website (Rizwan)

- **No code change needed.** The backend reads the visitor's name, phone and email from the chat itself, so the copy the
  site sends along is no longer used. You can take it out when it suits you.
- **The Telegram link** comes in the chat text as before. It says now who may open it, and it is offered once the visitor
  was asked for a name and a phone or email.
- **"Continue our chat"** opens the address in `KX_APP_WEBSITE_URL`.

## 3. What to test

1. Open "Revise", let the buyer change the quantity in the chat, then save: the form says that the order changed and
   shows the new one.
2. Open a deal, let the buyer change the order, then press Approve on the old page: it is refused and the page loads
   again.
3. Ask twice for a price below the minimum: one request, only for the manager and the MD. Accept, another price, decline:
   the buyer reads the answer at once.
4. Ask "can we pay in 30 days?": the card has "Answer" and "Decline", no "Revise quote".
5. Make a quotation by hand for an item without a catalogue price: the form says before sending that the manager approves
   it. After the decision the salesperson reads who decided and the note.
6. Type a saved buyer's email in the website chat: the chat shows nothing of that buyer, and the buyer's page shows the
   visitor with the two buttons.
