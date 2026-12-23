# Live Telegram test, 3 Dec 2026

The first test on a real platform after Hamthan's 3 Dec answers (#127: Telegram first). Nothing was simulated
on the buyer's side.

| Who | Role | How |
|---|---|---|
| A colleague of Hamthan | the **buyer** | his own Telegram, writing to **@ArifaPackbot** |
| Claude, for Hamthan | the **salesperson** (`e2esales`, phone `LIVE_SALESPERSON_PHONE`) | the CRM API with the real MFA (`live-test/scripts/telegram_live_3dec.py`), approving exactly as the CRM screen does |
| `e2emanager` | the **sales manager** | special-price approvals |

Stack: `kxlive` (`live.yml` + `frontends.yml` + `claude.yml` with the real Claude model, `telegram.yml` with the
real bot), `telegram_forward.py` passing the bot's updates to `/webhooks/telegram` with the secret header
(runbook `RUN_FROM_SCRATCH.md` §8). WhatsApp is still the stand-in, so staff notices did not reach a real phone
(#149). Test prices only (the 73365 container had no price in the CRM: it was priced by hand at AED 1.20 and its
lid at AED 0.40).

## Part 1: first conversation (deal D-2026-00022), 15:11 – 15:23

| Step | Result | |
|---|---|---|
| Welcome on the first message | AI welcome, plain text, says it is an AI assistant | ✓ |
| "list the product and there pricer" | no price in the chat; asks what is needed | ✓ |
| "foil details" | **listed 8 aluminium containers as "foil-based products"** | ✗ F2 |
| "where is aluminum foils" | apologised; knew the foil rolls from the knowledge base but could not find them in the catalogue | ✗ F2 |
| "Aluminium Container, ref 73365 … send quotation here and in the email please" + email | email saved, product saved | ✓ |
| "500pcs" | qualified (full), assigned round robin to the test salesperson | ✓ |
| | **the matching lid was added (500 pcs) though the buyer never asked for it** | ✗ F3 |
| | **told the buyer the quotation "will go to <email> and follow up here"**; the CRM sends it once, on Telegram | ✗ F4 |
| | the buyer's e-mail consent was recorded as given in the "website chat" | ✗ F4 |
| | Requirement Summary sent to the buyer's e-mail (no prices) | ✓ (§8.2) |
| #126: no CRM price for 73365 | "Pricing needed" task for the salesperson, notice to the manager and the MD | ✓ |
| "1st send quotation later i will share this details" | **every model failed (Claude 400: empty user message)**; the buyer got only "Let me check with our sales team." and an ai_review item was opened | ✗ F6 |
| hand-priced quote AED 840 | special price → manager approved (MFA) → salesperson's Approval 1 (MFA) → sent to the buyer's Telegram with the PDF | ✓ |
| #133 / rule A | message starts "Hello," (no name); hand-priced → "valid until 2026-12-10" (7 days) | ✓ |

### Defects and fixes (WP-E23, built and deployed 3 Dec)

| # | Defect | Fix | Test |
|---|---|---|---|
| F2 | "foil" is also a container synonym ("foil container"); 30+ containers tied with the 4 foil rolls, which sort last (retail packs) and fell off the list of 8 | a word in the product's own name / reference / packing counts twice a family synonym (`tools/site.py` `_score`) | `test_a_word_in_the_product_name_beats_a_family_synonym` |
| F3 | the prompt said "a container with its matching lid is two lines" | save only what the buyer asked for; a lid may be asked about once, never added (`roles/registry.py`, `describe_variants`) | prompt; checked live in part 2 |
| F4 | the tool said only "Quotation requested"; the AI guessed the channel. `consent_via` came from the model | `request_quote` names the one channel the quote goes to (`quote_destination`, the CRM's rule) and forbids a second; `set_contact` records consent on the conversation's channel | `test_the_quote_request_says_the_one_channel_the_quotation_goes_to`, `test_a_consent_is_recorded_on_the_channel_the_buyer_said_yes_on` |
| F6 | a message the system starts (quote cover note, hand-over, reply after an approval) had an empty user turn; Claude and Gemini refuse it | the turn carries a plain prompt (`graphs/compose.py` `NO_BUYER_TEXT`) | `test_a_message_the_system_starts_never_sends_the_model_an_empty_buyer_turn` |

Not defects, noted: F1 (a general "list the products" gets a question back, not the product families: acceptable,
the AI asks what is needed); F5 (the Requirement Summary went by e-mail only: by design, it confirms the address
the buyer gave, §8.2). New questions for Hamthan: #148 (quote "here and by email"), #149 (staff alerts while
WhatsApp is not live).

## Part 2: the whole flow with a scripted buyer (16:00 – 16:47)

The colleague was not available, so the same stack was switched to its **fake Bot API** for an hour and a
scripted buyer (`live-test/scripts/telegram_sim_buyer.py`) wrote through the **real webhook** (secret header, the
real CRM, the real Claude model, every guard and the outbound service); only the last hop to Telegram's servers was
the stand-in. Claude acted as the salesperson and the manager through the CRM API with the real MFA. Each defect
was fixed, tested, deployed, and the conversation run again from the start (five buyers, deals D-2026-00023 …
00027). Part 1 already proved the real Telegram hop (welcome, replies and quote PDFs delivered).

### Final run: every step, as the buyer read it

| Buyer | Bot (abridged) | Verdict |
|---|---|---|
| "hi" | welcome, says it is the AI assistant, names the range, asks what they need | ✓ |
| "list the product and there pricer" | "Here is our range: Aluminium Containers, Aluminium Foil, … Cling Film. I can't quote prices here, but they come on the quotation … Which of these do you need, and roughly how many?" | ✓ (was: no list) |
| "packaging" | "Packaging covers several of our lines. Which one is closest …" (the range again) | ✓ (was: "I couldn't find a match for the general word 'packaging'") |
| "foil details" | the 30 cm and 45 cm foil rolls, plain and Blue Line; asks which and how many | ✓ (was: containers) |
| "I need the 8325 container, 5000 pcs. Send the quotation here please" | only the container saved (item code matched), no lid added; asks for a phone or email (a Telegram buyer needs one to be quoted, SRS §19 Telegram row) | ✓ |
| "my number is +971…" | qualified (full); "A salesperson reviews every quotation, and it will be sent once, here in this chat." | ✓ (was: "by email") |
| — salesperson approves (MFA) | quote PDF in the chat: "Hello, … AED 2,205.00, at our prices of 2026-12-03" | ✓ #133, rule A (no end date) |
| "the price is too high, can you do better?" | restates the quoted figures, asks for the target price and volume; no discount on its own | ✓ |
| "my target is 0.38 per piece for the 5000" | one ladder step: "AED 0.4067 per piece. Would that work for you?" | ✓ (4 decimals: #151) |
| "no. I can only pay half of that, 0.20 per piece" | the same offer again ("AED 0.406700" before the fix), asks about quantity | ✓ after fix (was 6 decimals) |
| "I insist, 0.20 per piece or I buy from another supplier" | CRM: needs manager → open special-price request with a deadline; the holding line of the SRS | ✓ (its "sample or the lid option" wording: #150) |
| — salesperson revises to AED 0.30; manager approves the special price; salesperson approves (MFA) | v2 PDF in the chat: "AED 1,575.00, valid until 2026-12-10" | ✓ special price = 7 days (rule A) |
| "ok, I accept the offer" | confirms product, 5,000 pcs, AED 0.30, **total before VAT** AED 1,500.00, delivery, EXW; final quotation follows | ✓ (was "Total" beside a VAT-inclusive quote) |
| — salesperson's Approval 2 (MFA) | final quotation PDF in the chat; deal **READY_TO_CLOSE** | ✓ |
| "/stop" | "You're unsubscribed from Arifaa Pack messages on this channel …"; opt-out log scope `telegram` only | ✓ #147 |

A second run checked the case that had failed: a buyer writing "my mobile +971…" (the AI set the preference
"phone") now hears "it will be sent once, right here in this Telegram chat", and the quote and the final quote both
left on Telegram (`automation.outbound_messages`: `telegram quote sent`, `telegram final_quote sent`). Before the
fix the same quote went to WhatsApp and was blocked (window closed): the buyer got nothing.

### Defects found in part 2 and fixed (WP-E23, continued)

| # | Defect | Fix |
|---|---|---|
| F7 | "list the products": no list (the fast model knew nothing of the range) | the range from the CMS site map in every turn's facts |
| F8 | the AI described its searches ("couldn't find a match for …") | a no-match search returns the range; base rule: never talk about tools |
| F9 | "Hello again"; phone / email asked in every reply | "already greeted" fact; contact asked at most once every three replies, every channel |
| F10 | "AED 0.406700" | `kx.core.money.plain` wherever an amount enters a prompt |
| F11 | "Total" without "before VAT" | the agreed terms say "total before VAT" |
| F12 | a Telegram buyer's quote sent to WhatsApp and blocked | Telegram before WhatsApp without a written preference (quote and order update); the AI told the CRM's real channel (`quote_channel`); a preference only when the buyer states one |

Seen, not changed (by the rules or for Hamthan): the quote message and the agreed terms show the item code
(the CRM's quote text); the special-price holding line (#150); four-decimal steps (#151); a deal at
READY_TO_CLOSE is the salesperson's, so the AI does not answer there (#128).

## Part 3: the real buyer after the fixes

The stack is back on the real bot with every fix; the forwarder and the watcher run. Steps for the colleague:
`RUN_FROM_SCRATCH.md` §8 (foil rolls, the 8325 container 5,000 pcs, a better price, a much lower price, accept,
`/stop`). *(To be filled in when the colleague has written.)*
