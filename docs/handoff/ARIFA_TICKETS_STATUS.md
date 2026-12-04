# Arifaa API bug tickets (Postman run of 2 Dec): status on 4 Dec

Answers to "Arifaa API — Bug Tickets (Postman run 2 Dec 2026)" (Fathima Nishath). The business rules decide
(the SRS and the decisions in `docs/OPEN_QUESTIONS.md`); where a ticket expects something the rules do not ask
for, the test needs updating, not the code. Branch `Hamthan_Dev`; re-test after pulling and rebuilding.

| Ticket | Status | What changed / why | Test |
|---|---|---|---|
| ARIFA-001 Arabic / emoji search 500 | **Fixed** (WP-E33) | The search text (and a product id in the path) goes into the `ETag` header as a short hash; headers carry Latin-1 only | `kx-cms/tests/test_cms_db.py` |
| ARIFA-002 Overlapping price tiers accepted | **Fixed** | In the 2 Dec build each added tier became its own price-list version, so the database's no-overlap rule never saw two tiers together; fixed 3 Dec (WP-E4). Now also refused up front: **422 `reason: "tier_overlap"`** naming the tier it overlaps, nothing saved | `test_arifa_tickets_api_db.py` |
| ARIFA-003 Salesperson can change order status | **Not a bug** | SRS §15.3: "The salesperson updates them by hand"; §3: the salesperson "handles ... order updates". The deal's salesperson (or the colleague covering) may; another salesperson and Admin get 403; cancelling stays with the manager / MD. Update test 08 B40 / 92 to expect 200 for the deal's own salesperson | `test_order_status_api_db.py` |
| ARIFA-004 Payment on a WON deal | **Fixed** (WP-E28) | A payment is recorded only in READY_TO_CLOSE or PAYMENT (**422 `reason: "stage"`**); an unknown field such as `received_on` is now **422** (the date field is `paid_on`) | `test_stage_gates_api_db.py`, `test_arifa_tickets_api_db.py` |
| ARIFA-005 QUALIFIED without required fields | **Fixed** (WP-E28) | **422 `reason: "needs_qualified"`** with `fields`. The required fields are decision #103 (1–2 Dec): a product and one way to reach the buyer (the name only while no channel is verified); country, city and quantity are not required to qualify (quantity is needed for the automatic quotation). Update test 07 A10's expected list | `test_stage_gates_api_db.py` |
| ARIFA-006 Lead time min > max 500 | **Fixed** | **422 `reason: "lead_days"`** at once | `test_arifa_tickets_api_db.py` |
| ARIFA-007 Website chat AI loops / 500 | **Fixed** | The step limit was raised and the conversation agent hands over (3 Dec, WP-E2); now every graph that loops hands over with the safe reply, never a 500. Speed without a Claude key depends on the standby model: the 10 s target needs the real key | `test_step_limit_handover.py` |
| ARIFA-008 Email sign-in code hangs > 30 s | **Fixed** | Each mail vendor gets 8 s; an unreachable mail server answers **503** in seconds | — (needs a dead mail server; see the code) |
| ARIFA-009 Dashboard end before start | **Fixed** | **422 `reason: "period"`** on every dashboard / report that takes a period | `test_arifa_tickets_api_db.py` |
| ARIFA-010 Unknown product 200 [] | **Fixed** | `GET /v1/products/{id}/price-tiers` and `/history` answer **404** for an unknown product | `test_arifa_tickets_api_db.py` |
| ARIFA-011 Login 429 right after unlock | **Fixed** | The 429 was the per-account sign-in rate limit (10, then 2 a minute), which a test run that signs in many times uses up; the admin unlock now refills it too | `test_auth_db.py` |
| ARIFA-012 MD / manager pass "admin-only" checks | **Not a bug** | Decision #105 (1 Dec): the MD is the master user and may do every admin action; #34: the manager, MD and admin edit settings and message templates. The current `docs/handoff/CRM_API.md` already says "admin, md" (users) and "manager, md, admin" (templates); suite 92 used an older doc | — |
| ARIFA-013 In-range manual quote goes to the manager | **Not a bug** | Client decision D-5 (18 Nov): every price typed by hand goes to the manager first, then to the salesperson (after a live test where a hand price on a catalogue product skipped the minimum). The overlapping tier of ARIFA-002 is no longer possible either | `test_hand_priced_db.py` |
| Lock-out test expects an account-wide lock | Not a bug (as the ticket says) | 5 wrong passwords lock that IP only; the account-wide lock comes later | — |
