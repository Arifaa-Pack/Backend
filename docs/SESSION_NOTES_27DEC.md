# Session notes, 27 Dec 2026: the live-test list and its decisions

A running local note, updated every 10-15 minutes while the work goes on, so a new session can continue from
here. Not committed yet. When a point is built it also goes to `V1_PROGRESS.md` and `OPEN_QUESTIONS.md`.

## State

- Branch `Debug_Logs`, last commit ca301fa. Everything below is built but NOT committed (last saved after the CRM screens, 27 Dec).
- DONE (tests pass): 1-6 price moves inside the range without a person (#5-#7); whole fils, never above the
  buyer's ask; AED / USD only (#2, backend); the Claude "Schema is too complex" fault; no inner notes of the AI
  in a buyer message; the AI's own safe words instead of "our team will confirm" when a draft is refused; a price
  back in range closes the special-price request; a new quotation closes what the AI held the buyer for; the
  "Buyer agreed: finalize D-..." alert and full details in every alert email / Telegram / CRM notification with
  the deal link (KX_AUTO_CRM_URL); 4 seconds merge (#18). Migration crm_0052.
- DONE (tests pass, not committed): (a) Zara on every channel, her tone, 1-2 emojis, suggestions, lid at most
  twice, reference from the 3rd reply, Telegram link after the details, foil in kg (prompt version builtin-3;
  tests in test_zara_27dec.py). (b) CRM so far: stock down at WON and back on cancel (orders/service.py), no
  tracking number needed, signed-in staff see who they are / what is needed / how to fix (core/auth.py,
  core/errors.py); every chat gets its salesperson at the first message without an alert, told once there is a
  name, product or contact (assignment/service.py `assign_quietly`, `alert_when_known`, `settle_at_qualification`;
  column deals.owner_alerted_at in crm_0052; Visitors = GET /v1/deals?visits=true); questions and "the AI needs
  help" go to the salesperson first, the manager after 120 minutes or with POST /v1/change-requests/{id}/ask-manager;
  a quantity above the price list tells both at once; Answer is refused on a price / quantity request
  (`needs_revision`) and when it names an item not for sale (`not_in_catalogue`, catalogue/named_items.py);
  a deal line refuses items not for sale (`not_for_sale`, `unknown_item`); GET /v1/products?for_sale=true for pickers.
- DONE after that (tests pass, not committed): the price list warns beside a tier (`PriceTierOut.warning`: a
  bigger order that costs more, quantities without a price); the quotation message says "12 units (1,200 pcs) of
  ..." in plain words; a dollar price of 1 or more is in whole cents (per piece it keeps its places); a chat
  quotation is also emailed to an email the buyer typed (`deals.email_given`; replaces the 19 Dec "only once
  confirmed"); a reply never says "our team approved" on its own (`guard/promises.py` `without_approval_claim`).
  All DB suites run again after it: CRM, automation, CMS, agents, core.
- DONE after that (tests pass, not committed): a website reply no longer waits for the AI's two internal summaries
  (they are written after it, `runtime/service.py` `_summaries` / `settled`); the Visitors rows carry the last
  message, its time and the number of messages; a deal moved to Qualified by hand crashed (missing export
  `settle_at_qualification`), fixed; API pages in docs/handoff made again.
- DONE, CRM screens (frontend/CRM, branch Hamthan_Fix, not committed; types and lint clean): "Buyer agreed" pop-up
  with sound and "Open the deal"; "What to do" with every error; Visitors view in Leads (replaces "Chats without a
  product"); a price / quantity request has Revise as its main button and no Answer; "Ask the manager" for the
  salesperson; warnings beside the price tiers; packing items off the product page; tracking shown only when there is
  a number; only the dollar rate in Settings; pickers list only items for sale; sample data in AED.
- DONE: the screens looked at in a browser with sample data (laptop and phone); amounts no longer break in the middle;
  docs: OPEN_QUESTIONS #384-#407 and 1.12, V1_PROGRESS, CONTRACTS, CLAUDE.md (staff see the reason), DEPLOYMENT,
  `docs/handoff/FRONTEND_CHANGES_27DEC.md` section 4. `make test` could not start since 9de9f20 (two files named
  `test_not_delivered_db.py`): the agents' one is now `test_not_delivered_agents_db.py`.
- DONE: the last full test run (all database test files, all tests without a database, lint, types, imports, CRM build);
  `kx map` works without Redis again; `docs/FEATURE_MAP.md` refreshed. The five test databases and the test copy of the
  CRM are stopped / removed.
- DONE (evening): the live check with the real AI on a throwaway copy ("kxcheck", $0.57 of $2); everything it found is
  fixed (V1_PROGRESS, #406, #408); the SRS lines (tenth permission); deleted deals hidden from the inbox, the request
  list, the counts and the dashboards; the import rule (the emoji pattern now lives in `kx.core.visible_text`).
- DONE (evening, last): every test passes (the vector search and start-up tests on Linux); Hamthan's `kxlocal` runs the
  final image (`kairox/app:local`; the old one is kept as `kairox/app:before-27dec`), database at crm_0052, Telegram
  connected through the tunnel. The throwaway copy and the test databases are gone. After a restart of the
  tunnel, run `live-test\scripts\telegram_tunnel.ps1` again.
- WAITS FOR HAMTHAN: commit (and push) of Debug_Logs and Hamthan_Fix (CRM); the points in OPEN_QUESTIONS 1.12.
- DB tests run without Docker: throwaway Postgres clusters in the session scratchpad (ports 55432-55436), a
  pytest plugin that stands in for the PDF engine, KX_DDL_DIR with a copy of db/ddl without pgvector. Not
  runnable there: the vector search tests, tests/integration/test_app_smoke.py (psycopg pool on Windows).
- Deals used in the test: D-2026-00082, 00083, 00084 (00084 is a test: leave it).

## Decided by the user (27 Dec)

| # | Topic | Decision | Replaces |
| --- | --- | --- | --- |
| 1 | Merge up to 5 products in one quotation (main deal, sub-deals) | V2. V1 keeps one deal and one quotation per product | - |
| 2 | Currency | Only AED (standard) and USD (when the buyer asks for another currency, the AI offers USD). INR and all others removed | #6 (the buyer's country currency) |
| 3 | New website chats | Every chat shows from its first message in a separate Visitors list; it moves to the board once there is a name, a product or a contact detail | #367 (hidden until a product) |
| 4 | Assignment | Salesperson assigned silently at the first message; alerted once the buyer gives a name, a product or a contact detail | §9 (at QUALIFIED) |
| 5 | Price moves | No fixed 3 steps: 1 to 6 moves, chosen by the AI from the conversation, like a good salesperson. Inside the catalogue range no person is involved | §12.1 (3 steps) |
| 6 | First ask already inside the range | Counter at least once with a reason, then agree if the buyer holds firm | - |
| 7 | Below the minimum, or above the largest quantity | Only then: alert the salesperson and the manager | - |
| 8 | Recommendations | The AI suggests by itself from the product details and the buyer's use. No new CMS field | "never choose a product for the buyer" |
| 9 | Emojis | 1-2 in most chat messages, price talk too; none when the buyer is angry, none in emails or PDFs | #295 (max one, none in price messages) |
| 10 | Telegram link | Only after name, product, quantity and phone or email. Refused once: give the link anyway | - |
| 11 | AI name | Zara, on every channel; still says it is an AI assistant (#229) | - |
| 12 | Foil | Kg only, in chat, CRM and quotation. No units, no pieces, no rolls | #363 (rolls with kg) |
| 13 | Staff answer names something not in the catalogue | Blocked until the item is in the catalogue | - |
| 14 | Foil prices in the CRM | Test prices; the user corrects them. Add a warning for a higher price at a bigger quantity and for a missing quantity range | - |
| 15 | Stock | Reduced at WON, given back on cancel; the next ERP import replaces the number | - |
| 16 | Buyer questions | Salesperson first; manager only when the salesperson asks, or after 2 working hours without an answer | - |
| 17 | Packing items | Removed from the CRM product page (the ERP data stays) | #283 |
| 18 | Waiting for more messages | 4 seconds instead of 8 | KX_APP_REPLY_MERGE_SECONDS=8 |
| 19 | Error messages | Signed-in staff see the full reason (who they are, what is needed, why, how to fix); visitors and failed logins a simple one | CLAUDE.md "cause / fix go to the log only" |
| 20 | Salesperson's work number | Shared whenever it helps, without asking for details first; never a private mobile | - |

## Asked for in the list, clear without a question

- Shipped needs no tracking number (`orders/service.py`, reason `tracking_ref`; SRS §15.3 says it does).
- The enquiry reference ID is told only after the 3rd or 4th message.
- Containers: ask about the matching lid, at most twice.
- Follow-up questions about the buyer's use, and similar products after one is confirmed. No "anything else about the 73365?".
- Never "I don't know / can't / won't", never "our product information doesn't say". Still no invented facts.
- Say "I alerted our team" only after the alert really went out; ask for a contact detail with it.
- Never ask for something already given (Harry's email).
- No internal notes in replies (`graphs/hold.py` `with_question`), no unwanted sentences.
- Claude 400 "Schema is too complex" (`BuyerAsk` in `graphs/deal.py`).
- A plain number is a price in the quotation's currency; "unit" on a kg line; a bigger quantity just given counts as given.
- Quotation to Telegram first, then a copy by email.
- "Agree": the terms are read back, one yes, then the final quotation for approval, even with an old "AI needs the team" request open.
- Alert "Buyer agreed: finalize D-…" with a pop-up, a sound and a button to the deal.
- Answer must not close a price or quantity request; Revise is the main action.
- The product picker lists only items for sale; an unknown or inactive code is refused with a clear message.

## Found on the way

- 12 units were written as "12 pcs" in the quotation message (D-2026-00082); prices with 5 decimals in the read-back.
- The continue link shows `host.docker.internal:3000` on the local stack.
