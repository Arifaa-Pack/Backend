# Session notes, 28 Dec 2026: building `fix.md`

A running note, updated every 10-15 minutes while the work goes on, so a new session can continue from here.
The list and every decision: `fix.md` ("Your decisions (28 Dec, evening)").

## State

- Branch `Debug_Logs` (backend) and `Hamthan_Fix` (`frontend/CRM`). Local commits while the work goes on.
- **LAST TASK (the user, 29 Dec, 22:55, before going home until 10 AM or later): once ALL tasks are finished and the
  tests pass, commit and push to `Debug_Logs`.** Never a force push. A trial push worked without a password; nobody
  else had pushed (10 commits ahead, 0 behind). The frontend repositories: committed, **not** pushed (the user named
  only `Debug_Logs`; they can write "push the screens too").
- "Take as much time as you want and test as much as you want" (the user, 29 Dec): the full way, live chats repeated.
- An automatic message continues the work at 3:50 AM (30 Dec), another one every day at about 1 PM.
- Committed: the 27 Dec CRM screens (`6d17cf8`), the reference ID in the quotation message (`e9dcbc9`), `fix.md`
  with the decisions (`98464b0`).
- Not mine, left as they are: `.github/workflows/image.yml` in `frontend/CRM` and `frontend/CMS`.
- Test database: container `kxtest28-pg` (port 55432, throwaway). `KX_TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:55432/postgres`.

## Order of the build

| Step | Problems | State |
| --- | --- | --- |
| A Telegram link and identity | 1, 2, 3, 26, 25, 27, 30, 47 | **built, all tests pass**, with the two buttons on the buyers page |
| B Requests, Inbox, alerts | 4, 5, 6, 7, 32, 34, 8, 9, 10, 11, 12 | **built, all tests pass**, with the screens |
| C AI chat | 13, 14, 15, 16, 29, 35, 37, 42 | **built, all tests pass** (29 Dec, night) |
| C AI chat | 31, 45, 46 | **built, all tests pass** (29 Dec) |
| D Quotation forms | 33, 36, 38, 39, 44, 17, 18, 19 | **built, all tests pass**, with the screens (`frontend/CRM` 4d7e418) |
| E Small things | 20, 21, 22, 40, 41, 43 | **built, all tests pass** (29 Dec) |
| F Order summary flow | 28 | **backend built, all tests pass** (29 Dec, night) |
| Check 1 | five reviews by helper agents (read only), every finding checked in the code before it is fixed | **done** (30 Dec, 0:10): about 50 weak points fixed with tests: `091ea41`, `0853631`, `52b9b7b`, `69708dc`, `a6c7e2c`, screens `056edb4`. Full run: 3,237 passed, 0 failed |
| Check 2 | real AI on the throwaway copy `kxcheck29` ($0.104 of $5 spent) | update rehearsal on a fresh copy passed (5 s, only 090's price wish changed); image being built again; next: the scenarios in `copy/tools/sc.py`, repeated |
| End | SRS lines, OPEN_QUESTIONS #409-#424 and part 1.13, architecture, hand-off for the screens: **done** (`84b1754`, `a6c7e2c`). Open: kxlocal backed up and updated, 091 separated from Sophina, tester pack, progress log, the final full check, then the push | half |

## Live round 2 (30 Dec, 0:34-0:45, 23 scenarios, all chats read; $2.61 of $5 spent in all)

Works: Sophina's chat (one price request, the manager's 305, the final quotation), Eddie / Marcus / the name-only
visitor on her Telegram account, the forwarded link, flow 28 end to end, two products, a price by hand (rejected,
approved, both steps by the manager), an expired quotation, all nine answers to the delivery question, each deal
moves once whatever detail comes last, three enquiries and a change of channel, a stranger with a saved email.

Fixed, each with a test (commit `6e52a14`):

1. A buyer deleted in the CRM could never write again (every message refused)
2. "8325 container" saved as the 8325 LID; "8325 container" not matched, so no quotation: the CRM picks the item when
   the words fit exactly one of our items
3. "send everything on telegram" / "can we talk on telegram": the link came, the channel was not saved, quotations
   went by email
4. A reply held 4 s by the per-buyer limit waited up to 60 s for the next sweep
5. "5% VAT" counted as a forbidden percentage; "22, 25, 29 cm" and "minus 40" as prices
6. "container with its matching lid" passed the lid check
7. A yes to our own question ("12 instead of 10?" "ok") not saved before the quotation
8. Two questions in one message; the name asked twice; a leftover sentence behind a removed question; the question
   on the link's line
9. "No date needed! ... By when do you need it?"
10. "an aluminium container" went to the team instead of "which one?"
11. A yes on Telegram to the summary shown on the website was asked again
12. After the quotation was sent: "your quotation will reach you"; "the order summary shown below" with none below
13. The same thing said twice in one reply (food safety, payment)
14. Requirement Summary: "304 34 ALU POT ROUND" instead of "4 units (304 pcs) of 34 ALU POT ROUND"
15. "Which city and country?" when the country is known; "Country: Qatar. Is everything correct?" alone
16. "10 pots" -> "1 unit (76 pcs)" without a word why
17. "why 305, I asked for 300", right after the manager's answer, started a second request
18. "I'm keeping your target in mind" without a target; "I already have your name saved"
19. Small: "AED 4248.00" without the comma, "16.50 kg", "him" for a colleague

## Live round 3 (30 Dec, 1:13-1:22, 17 scenarios, all chats read; $3.89 of $5 spent in all)

Works now: the item found in one step, "which one?", Telegram kept as the channel, back to email, the salesperson's
answer reaches the buyer, "why 305" explained, only the city asked for Qatar, a declined price told at once with the
reason, VAT answered, Arabic and Chinese, the name asked once.

Found, and fixed with tests (30 Dec, 3:50-4:30):

1. A deleted enquiry was continued, so the buyer got no answer (also in Hamthan's own data on 27 Dec).
2. "15 containers and 15 of its lid": the lid was saved over the container, then lost.
3. "standard round", said on the website, was not known on Telegram.
4. "per piece" for a line in units; "4 Aluminium Pot & Lid" for 4 units; "AED 354.00 per" in an Arabic sentence.
5. "30 cm foil njm" and "8325 lid (matching lid of ...)" not matched, and asked about twice.
6. "the address shown below" when none was shown; two questions in one message.
7. The salesperson named three times in one reply, and as "him"; "our best offer"; one sentence in three replies.
8. "why not?" after the manager's no became a new request.
9. "we order every month", written before our 336 had arrived, made the AI give 300 at once.
10. "Your final quotation is being prepared" above the question for a yes; nothing said that our salesperson had made
    it 14 units instead of 13.
11. After "no, go on" (to our question about stopping) the AI asked about a lid; now the open order is shown again.
12. An Arabic buyer got the summary, the quotation and its message in English.
13. "I've noted your target price", and it was nowhere: now a note on the deal.

**Then three read-only reviewers** read exactly these changes (30 Dec, 4:30-5:40) and found 40 more weak points; all
fixed, each with a test. The main ones: what our team changed is said on every way to the summary, by the history of
each line (`negotiation/our_changes.py`), never the buyer's own change and never the wrong product; the manager's
answer counts only for the product, quantity and price they looked at; a held reply counts from the time it leaves;
our colleague's name never stands for the buyer's own manager; the channel is saved after the rest of the message;
an Arabic buyer who types an address in English stays an Arabic buyer. While testing: a size we do not have ("foil
47 cm") was taken for our 30 cm; a picture's random id was read as a price in the CMS (#437).

Whole suite as GitHub runs it: 3,534 passed, 5 skipped, 0 failed. Commit `28ce379`.

## Live round 4 (30 Dec, 5:40-5:46, six chats and a short seventh, all read)

**The money:** the counter I had used adds the website part twice; counted right, rounds 1-3 cost about $2.6 and
round 4 about $1.9. Until round 3 Claude still had some credit (cheap); now every call goes to Gemini, about 3 cents
a message. In all about $4.5 of the $5, so no further rounds.

Works now: what our team changed is named before every yes (14, then 15 units), a second message lowers no price,
container and lid on one quotation, Rizu's date, pots, Qatar and city, an Arabic buyer end to end, a buyer deleted in
the CRM who writes again, the lid question beside the payment, "no, go on".

Found, and fixed with tests:

1. "standard round" was refused as a choice in four messages running (the check saw only the code "34POT-01"), so the
   AI searched the catalogue again each time: up to 38 s for a reply. It now sees the names of our items.
2. The product search did not know the family by the name our own answer lists ("Aluminium Pots").
3. A yes in the seconds between the salesperson's approval and the sending brought the first summary back, with a
   price in it.
4. Every step of every reply first asked Claude, which has no credit: after three refusals in a minute it is left out
   for five minutes (#438).
5. The enquiry list on Telegram: "Dubai, AE" and, in Arabic, "10 units (10,000 pcs)".

**The CRM screens with the copy as their backend** (30 Dec, 6:10): Requests, Inbox, three deal pages, the revise and
the final form, the manager's price request, the contact pages. All show what the chats said. Two corrections in the
backend: the note for the approver of a final quotation says "Different from the last quotation" (it said "The buyer
changed", also when a colleague had), and the AI's note on the deal page is new when our team has something to do (it
said 15 units while 20 waited for approval).

**The real Telegram** (6:17, silently, only the user's own account): five messages and the quotation PDF, all taken by
Telegram (200). The visitor who opened the link from that account saw nothing of the buyer saved on it.

The whole-app test (`tests/integration/test_whole_app_flow.py`, never in CI) showed one more AI call for nothing: "How
many units of the 8357 container do you need?" counted as a new figure to say yes to. A model number is none now.

## Part A as built (the rules, for the review and the live test)

* A website visitor is never joined to a saved buyer on a guess. `contacts.same_as_id` / `same_as_why`: **typed**
  (they typed the buyer's phone or email: staff read the visitor under that buyer, the chat says nothing),
  **asked** (their link was opened from the buyer's Telegram account and they gave nothing: the bot asks "Have you
  ordered with us before?", once), **joined** (a yes, a message from the typed address, or a colleague).
  Another name **and** another contact: a separate buyer at once, a note on both deals.
* Each website chat sees only the enquiries it asked for (`deal_visits`, `CrmGateway.for_visit`). On a saved buyer's
  enquiry it is a guest: no name, contact, other enquiry or price of the buyer; it cannot change where quotations
  go; a stop or a deletion asked there goes to the salesperson and the manager to check with the buyer.
* The Telegram list: the enquiry of the link, and up to five earlier ones (only for the proven buyer).
* Before the link the system (not the AI) asks for the name and a phone or email, once, and once more for the rest.
  Product and quantity no longer hold the link back.
* The AI always knows the number of its own enquiry; a product is saved the moment it is named; a quantity or a date
  without a product is refused by the CRM (`no_product`) and saved together with the product named in the chat.
* One memory per buyer and chat (`<chat>#<buyer>`), so two buyers on one Telegram account never read each other.
* Staff: `GET /v1/contacts/{id}` has `same_as` and `visitors`; `POST /v1/contacts/{id}/same-buyer` and
  `.../not-same-buyer`.

## 45, 46 and 31 as built (29 Dec)

* **The system moves the deal** (`deals/qualify.py`): every save (AI, contact reader, Telegram link, a colleague, two
  records joined, an enquiry restored) looks at the whole list of `rules.missing_fields` for **all** open NEW deals of
  the buyer; the last detail moves the deal and starts the draft. A city, or "we collect", is enough as the place.
  Every save says what is still missing. Nothing starts after a stop. The old tools `try_qualify` and `request_quote`
  are gone for the AI; it only reports an order that cannot be completed (`price_by_hand`), and our salesperson gets
  "Pricing needed" with the reason and what is missing. If the detail comes after all, the draft is made by itself.
* **One channel per buyer** (`deals/contact_via.py`): the choice is on the contact, so all their deals have it; each open
  deal's history says "Contact via: Telegram -> Email. The buyer said: ...". A save that would change a chosen channel is
  read once more (`agents/tools/channel.py`). Follow-ups ask the CRM for the channel and address when they go out
  (`CrmGateway.buyer_address`), the Requirement Summary PDF follows the choice, two joined records keep the later one.
* **The AI's own notes** (`agents/memory/notes.py`) hold no date, quantity, place or price; the summary on the deal page
  takes what the buyer wants from the saved order.
* Not done on purpose: deals that were already complete before (097) move at the next save, or by hand.

## Part D as built (the server; the CRM screens follow)

* **What a form starts with:** `GET /v1/deals/{id}/quotes/form` (`quotes/form.py`): the order as discussed now beside
  the newest quotation, our price for that quantity, "Buyer asked", the date, the place ("Murzuk, Qatar"), the
  Incoterm, the freight, `check_delivery` (the quotation says collection and the buyer wants delivery), who a waiting
  quotation waits for, and the price talk for the Special price form.
* **What it shows is what is saved:** `POST .../quotes/revise/check` and `.../quotes/manual/check` work the quotation
  out by the code that makes it and save nothing: the price of a new quantity, and whether the manager approves it
  first and why.
* **Sent twice or from an old copy** (`quotes/repeats.py`): the same content as the waiting version makes nothing new
  (`unchanged`); nothing different from what the buyer has, or from what was sent back, is refused (`no_changes`; a
  sent-back one may go again with a note); an old `base_version_id` is refused (409 `old_version`).
* **Why the manager** (`approvals.reason`, `crm_0055`): `below_minimum` or `no_catalogue_price`, in the alert, the
  Inbox, the history and the box. A hand price approved once needs no second approval at the same or a higher price for
  the same or a larger quantity; any other one goes to the manager.
* **The box on the deal page** (`QuoteVersionOut.manager_step`: waiting, approved, sent, correction, rejected) is the
  same for the salesperson, the manager and the MD; `DealSummary.manager_approval` is the label on the Leads card. The
  salesperson hears a correction, a refusal and an approval by somebody else, with the note.
* A manual quotation has its Incoterm, delivery place and freight. A delivery time without a date or a number is
  refused (`delivery_time_no_date`). A rejected quotation can be revised again.

## Part E as built (29 Dec)

- **40, names:** the website posts its own guess of a name after the reply; the fixed rule could not tell where a
  name ends. `website/names.py`: a message that may hold a name (the rule found one, our last reply asked for it, or
  the record is no name) is read once by the stronger model (#186), with our question. Only words the visitor wrote
  are saved, at most six. "My name is ..." replaces a name only when the one on record is no name or they call it
  wrong; a second real name stays a note (#380). On a call, and when the reading fails, the fixed rules fill only an
  empty name. What the website posts as a copy of the chat saves nothing. 087 and 096 keep their wrong names until
  somebody corrects them by hand.
- **41, a price is no quantity:** `price_guard.only_money` (written with a currency or "per unit" and nowhere else)
  is refused as a quantity when saving (`tools/service.py`), when a message about a quotation is read
  (`graphs/reading._one_meaning`: a number written once is the price or the quantity, never both) and in our reply
  (`guard/specs.prices_as_counts`: written again, else the sentence goes).
- **43, what one unit holds:** the figure came from an example in our own instructions; those examples are gone. The
  facts now say it per item ("sold by the kg: 1 unit is 1 kg", "1 unit = 4*50 PCS (200 pcs)"), and the guard lets a
  reply say it only when a tool, the order, the buyer or our earlier checked reply gave it. Cling film is asked for
  in kg like foil, also before its item is matched.
- **21:** `telegram_tunnel.ps1` takes the newest address of the log and waits until the product answers at it.
- **22:** `KX_APP_WEBSITE_INTERNAL_URL` (new, optional): where the worker inside Docker reaches the website;
  `KX_APP_WEBSITE_URL` is only what a browser opens. `.env` and `frontend/Website/.env.local` on this PC corrected.

## Parts B, C13 and F: the design (one piece, because they share one record)

**One order.** The enquiry's lines are the order **as discussed now**; the lines of the last quotation the buyer
has are the order **as quoted**. A change the buyer says (quantity, date, place, collect or deliver, product) is
saved on the enquiry at once; the difference between the two is "what changed". Every agent, check, alert, summary
and the final quotation read the same record (`quotes/order.py`).

**One price rule** (same file), for a quantity Q of a quoted line: the lowest of today's list price for Q, the
quoted price (when Q is not less than quoted, or in the quoted step of the list) and our lowest offer made for Q or
less. Below the MOQ, outside the list, priced by hand with another quantity, or with a freight line: a person.

**One summary.** The system writes the layout, the AI only the friendly first line. A yes counts only for the
summary shown last (`deals.order_check.key`); the final quotation is made from exactly that order.

**One open card per deal** for everything that changes the quotation, plus single cards for the price below the
minimum, a question and payment terms (`change_requests`). `waits_for`: `buyer` (shown, no alert), `team` (alert and
reminders), `approval` (a quotation waits; the approval's own reminders, the manager only when late).

**Locked after the yes.** Only a clear change opens it again: the waiting quotation is stopped, or the deal goes back
to NEGOTIATION when the final one was sent. Price talk after the yes goes to the salesperson (safest reading).

Database: `crm_0054`. `deals.pending_change` and `deals.terms_read_back_version_id` stay in the database, unused
(rollback rule: gone one release later).

## Where things are (parts B, C, F as built)

* CRM: `quotes/order.py` (the order now, its price), `negotiation/enquiry.py` (a change is saved),
  `negotiation/order_changes.py` (what the AI hears), `negotiation/summary.py` (shown, confirmed, agreed),
  `negotiation/locks.py`, `change_requests/{cards,changes,prices,service,views}.py`.
* AI: `graphs/reading.py` (what a message means, checked against the buyer's words), `graphs/deal.py` (what it does in
  the CRM, then the words), `runtime/order_summary.py` (the fixed layout, 6 languages), `runtime/questions.py` (only a
  question that is needed), `runtime/team_news.py` (what our team decided), `runtime/service.py` `_finished` (the end
  of a turn: summary, question, contact check).
* Tests of the new parts: `test_order_summary`, `test_order_shown`, `test_message_read`, `test_order_facts`,
  `test_team_news` (AI), `test_requests_28dec_db`, `test_buyer_changes_db` (CRM), the ten SRS scenarios
  (`tests/scenarios`) on the new flow.
* `tests/integration/test_whole_app_flow.py` runs only with `KX_TEST_REDIS_URL` (never in CI): run it by hand; passed
  29 Dec.
