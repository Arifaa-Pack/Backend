# Session notes, 28 Dec 2026: building `fix.md`

A running note, updated every 10-15 minutes while the work goes on, so a new session can continue from here.
The list and every decision: `fix.md` ("Your decisions (28 Dec, evening)").

## State

- Branch `Debug_Logs` (backend) and `Hamthan_Fix` (`frontend/CRM`). Local commits only, **no push**.
- Committed: the 27 Dec CRM screens (`6d17cf8`), the reference ID in the quotation message (`e9dcbc9`), `fix.md`
  with the decisions (`98464b0`).
- Not mine, left as they are: `.github/workflows/image.yml` in `frontend/CRM` and `frontend/CMS`.
- Test database: container `kxtest28-pg` (port 55432, throwaway). `KX_TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:55432/postgres`.

## Order of the build

| Step | Problems | State |
| --- | --- | --- |
| A Telegram link and identity | 1, 2, 3, 26, 25, 27, 30, 47 | **built, all tests pass** (28 Dec, night); the two buttons on the CRM's buyers page are still to do |
| B Requests, Inbox, alerts | 4, 5, 6, 7, 32, 34, 8, 9, 10, 11, 12 | open |
| C AI chat | 13, 14, 15, 16, 29, 31, 35, 37, 42, 45, 46 | open |
| D Quotation forms | 33, 36, 38, 39, 44, 17, 18, 19 | open |
| E Small things | 20, 21, 22, 40, 41, 43 | open |
| F Order summary flow | 28 | open |
| Check | review by a few agents, full tests, real AI on a throwaway copy ($5 at most) | open |
| End | kxlocal backed up and updated, 091 separated from Sophina, SRS lines, docs | open |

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
