# CRM API: frontend hand-off

For the developer building the **CRM screens** (staff web app, desktop and mobile) against a mock first, then
the real API. Everything below is taken from the code (the slice routers under `packages/kx-core-crm/src/kx/crm/`,
`kx/automation/admin/router.py`) and the business flow (SRS §3, §7A, §14, §15, §20, §21). The endpoint reference
in the second half is **generated from the code** (FastAPI OpenAPI), so names, types and limits are exact.

Companion files in this folder:

* `openapi-crm.json`: the OpenAPI 3.1 document of every CRM endpoint (import into Postman, or mock it, below).
* `WEBSITE_API.md`: the public website API. `CMS_API.md`: the content side (the CMS).

---

> **16 Dec decisions (built 16-17 Dec on branch `Debug_Logs`, owner of the screens: Nishath):** the buyer-first pipeline, no
> PAYMENT stage (a payment is recorded at WON), the "Quotation in progress" badge, ✓✓ for a contact the buyer
> confirmed, staff corrections of a buyer's details, separate take-over buttons, create / edit / delete on almost every
> field, the import history, the kill switch, rights and sign-in changes: see `FRONTEND_CHANGES_16DEC.md` §2. Each item
> says the backend step it waits for; the endpoints below show what is built today.
>
> **4 Dec fixes (branch `Bug_Fix_1`):** deal lines (add / edit / delete, item picker on `line_not_matched`), exactly one MD (`md_exists`, `md_protected`), soft delete with the deleted-items page (`GET /v1/deleted`, restore), ERP import `cms_products_updated`: see `BUGFIX1_FRONTEND_CHANGES.md` §1.

## 1. Working against a mock

```bash
# any OpenAPI mock server works; for example Prism:
npx @stoplight/prism-cli mock docs/handoff/openapi/openapi-crm.json --port 4010
# then point the app at http://localhost:4010 (the paths below start with /v1)
```

The mock returns example data shaped exactly like the real responses. Two things a mock cannot reproduce:
the login cookie (section 3) and the business refusals (section 6); build those screens from this document.

Real API locally: `make up && kx migrate && kx api` (see `README.md`), base URL `http://localhost:8000`.
Create the first user with `kx create-user --role admin --email you@example.com --name "You"`.

Realistic data (#259): the authentic local stack (`live-test/RUN_FROM_SCRATCH.md` sections 1-4: the server's own
image, project `kxlocal`, base URL `http://localhost:38000`) is filled in one command from the repo root,
`powershell -ExecutionPolicy Bypass -File data\load_data.ps1 -Project kxlocal` (macOS / Linux:
`pwsh data/load_data.ps1 -Project kxlocal`): the website content in the CMS, Arifa's ERP stock list (no costs, so
the manager's cost view stays empty), made-up test prices (every for-sale item quotable), test channel accounts
and message templates. Safe to run again; `data/README.md` says what each file is.

---

## 2. What the CRM is (core design)

The CRM is where Arifa's team works the deals the AI starts. The AI talks to buyers on WhatsApp, email (Telegram too from WP-D16, #116) and the
website; **the backend builds every quote** (§11.1) and **a person approves it** before anything priced goes
out. The screens never compute prices: they show what the API returns and send decisions back.

| Role (`role` in the token) | What they do (SRS §3) |
|---|---|
| `sales` | Owns assigned deals. Approves 1st, revised and final quotes on their deals. Handles change requests, payment, PO, order updates. Records WON / LOST. Sees **only their own deals** (and those of an away colleague they cover; from WP-D8 an away salesperson's deals are reassigned to the backup for good, #23). |
| `manager` | Price list and catalogue, assigns / reassigns, below-minimum decisions, sees everything. |
| `md` | Sees everything, dashboards, can take over any deal. **The MD passes every check that allows `manager`.** From WP-D8 the MD is the master user and can do anything (#105). |
| `admin` | Users, roles, settings, channels (WhatsApp numbers, templates), kill switch. |
| `content_editor` | Edits and publishes the website content in the CMS (`/v1/cms/*`, see `CMS_API.md`); **no CRM access**. |

Screens (SRS §20) and the endpoints behind them:

| Screen | Endpoints |
|---|---|
| 1 Login (two-step) | `POST /v1/auth/login`, `/v1/auth/mfa/totp`, `/v1/auth/mfa/email/send`, `/v1/auth/mfa/email/verify`, `/v1/auth/refresh`, `/v1/auth/logout`, `GET /v1/auth/me`, TOTP enrolment `/v1/auth/totp/*`, password `/v1/auth/password*` |
| 2 My inbox (SLA timers) | `GET /v1/inbox` (everyone's own items); managers also `GET /v1/approvals` |
| 3 Deals board | `GET /v1/deals` (filters: `stage`, `owner_user_id`, `country`, `product_id`, `sku`, `min_value_aed` / `max_value_aed`, `opted_out`, `unassigned`, `escalated`; cursor pages) |
| 4 Deal page | `GET /v1/deals/{id}` (with `ai_summary` at the top, §7A.2), `/timeline`, `/quotes`, `POST /stage`, `/reopen`, `/ai`, `/offer` (manager's special price, §12), `/reassign`, `/takeover`, `/handback`, `/messages` (reply to the buyer), `/call` (click-to-call), `/opt-out` (record a stop, §8.1), `/payments`, `/won`, `/personal-contact-shared`, `PATCH /v1/deals/orders/{id}` |
| 5 Quote approval (§11.3) | `GET /v1/quote-versions/{id}`, `POST /v1/approvals/{id}/decision`, `POST /v1/deals/{id}/quotes`, `/quotes/revise`, `/quotes/manual` |
| Change requests (§13) | `GET /v1/change-requests`, `/{id}`, `POST /{id}/start`, `/revise`, `/resolve`, `/decline` |
| 6 Contacts and companies | `GET/PATCH /v1/contacts…`, `GET/POST/PATCH /v1/companies…` |
| 7 Catalogue and price list | **Product workbook** (main way, §5.1): `GET /v1/catalogue/workbook`, `POST /v1/catalogue/workbook/preview`, `POST /v1/catalogue/workbook/apply`. Single edits: `GET /v1/products`, `PATCH /v1/products/{id}`, price tiers `/v1/products/{id}/price-tiers`, `/v1/price-tiers/{id}`, history `/v1/products/{id}/history`, `/v1/price-list/history`. Older price-only Excel: `POST /v1/price-list/import`, `GET /v1/price-list/export`. ERP items as variants (D61): `POST /v1/catalogue/erp-import` (`?dry_run=true` to check), `PUT /v1/catalogue/products/{sku}/website-link`, `GET /v1/catalogue/website-products/{cms_product_id}/variants` |
| 8 Stock | `GET/PUT /v1/stock` |
| 9 Orders | `GET /v1/orders`, `PATCH /v1/deals/orders/{id}` |
| 10 Dashboards (§21) | `GET /v1/dashboards/salesperson`, `/manager`, `/md`, `GET /v1/dashboard/summary` |
| 11 Settings | `GET/PUT /v1/settings…`, `PUT /v1/feature-flags/{key}`, FX `GET/POST /v1/fx-rates`, users `/v1/users…`, availability `PUT /v1/users/{id}/availability`, WhatsApp numbers `/v1/admin/channel-accounts`, templates `/v1/admin/message-templates`, kill switch `/v1/admin/kill-switch`, material prices `/v1/price-proposals…`, `/v1/materials/freshness` |
| 11b Message texts (§5.2) | `GET /v1/texts`, `PUT /v1/texts/{key}`, `POST /v1/texts/{key}/reset`, `GET /v1/texts/{key}/history`, `POST /v1/texts/translate-missing`; WhatsApp / email templates with versions `GET/PUT /v1/admin/message-templates`, `POST /v1/admin/message-templates/{id}/status` |
| 11c Company details (§5.3) | `GET /v1/company`, `PATCH /v1/company`, `PUT /v1/company/logo`, `DELETE /v1/company/logo` |
| 12 Exports | `GET /v1/exports/{deals|contacts|companies|orders|products}?format=csv|xlsx` |

Deal stages (`stage`): `NEW`, `QUALIFIED`, `QUOTATION`, `NEGOTIATION`, `READY_TO_CLOSE`, `PAYMENT`, `WON`, `LOST`.
LOST reasons (`reason` when moving to LOST): `price_too_high`, `delivery_not_suitable`, `bought_competitor`,
`product_unavailable`, `no_response_postponed`, `budget`, `duplicate`, `other`, `opted_out`.

Rules the screens must respect:

* **Approvals, price-list edits, settings, payments, WON, reopen** need the two-step sign-in (`mfa=true` in the
  login answer): since 17 Dec (#333) the authenticator app or the email code. Only the break-glass admin account
  needs its authenticator, and replacing an authenticator that already works needs a sign-in with it (`403`
  "sign in with your authenticator app to replace it ..."). A session without it gets `403` "multi-factor
  authentication required": show "sign in again to approve".
* **No cost or margin on the v1 screens** (§3: "See cost and margin data: not in v1"). The endpoint
  `GET /v1/quote-versions/{id}/costs` exists for the MD only; leave it out of v1 screens unless asked. (Decided 1 Dec, #112, WP-D12: the ERP cost and a below-cost warning become visible to the manager and the MD.)
* **Opted out** (`opted_out_at` set on the deal): show the badge; the API refuses messages to that buyer.
* **Optimistic concurrency**: stage moves send the `expected_version` they displayed; `409` = someone changed
  the deal, reload it.
* **Stage buttons (WP-E28, 4 Dec)**: show only the stages in the deal's `next_stages` (`GET /v1/deals/{id}`).
  A stage needs what it stands for, whoever moves it, so any other move answers `422` with a `reason`:
  `needs_qualified` (QUALIFIED needs a product and one way to reach the buyer; `fields` lists what is missing:
  show it), `needs_quote_waiting` (QUOTATION comes by itself when a quote is requested or revised),
  `needs_quote_issued` (NEGOTIATION needs a quote approved and sent), `needs_final_quote` (READY_TO_CLOSE comes
  with Approval 2), `own_action` (PAYMENT is the payment form `POST /payments`, WON is "Mark WON"
  `POST /won`). Moving to QUALIFIED by hand sends the Requirement Summary to the buyer, like the AI's step.
* **After the final quote** the quote is not revised (`POST /quotes/revise` answers `422 reason: "stage"`)
  until the salesperson moves the deal back to NEGOTIATION (the buyer reopened the price); the revision then
  goes to Approval 1. A payment is recorded only in READY_TO_CLOSE or PAYMENT; an order goes to Shipped only
  with its `tracking_ref` (a tracking number or the shipping document's reference).
* **After hand-over (§14)** the salesperson replies from the deal page on the same company number:
  `POST /v1/deals/{id}/messages` with a `client_key` (a UUID you generate per message, so a double tap sends
  once). A `422` with `reason: "window_closed"` means WhatsApp's 24-hour window has closed: offer the button
  "Send the re-open message" which resends with `reopen_template: true`. A `422` with
  `reason: "unapproved_price"` means the text names a price that is not in an approved quote (`amounts` lists
  them): tell the salesperson to revise the quote instead.
* **Click-to-call** (`POST /v1/deals/{id}/call` with a `client_key` too) rings the salesperson's own phone
  first, then the buyer, from the company number. Needs the salesperson's phone in their profile
  (`422 no_staff_phone`) and a buyer phone (`422 no_address`); refused if the buyer said "don't call me"
  (`422 opt_out`).

### 1 Dec decisions the CRM screens need

Hamthan answered every open question on 1 Dec (`docs/OPEN_QUESTIONS.md` part 3; work packages WP-D1 … WP-D16 in
`docs/V1_CHANGE_PLAN.md`). WP-D1 … WP-D14 are built (2 Dec): the endpoints are named below and listed in this
document; WP-D15, WP-D16 and one deal per product (D6b) are still to come.

* **Notifications (#2, WP-D9, built):** every user gets in-app notifications (`GET /notifications`, `POST
  /notifications/read`) and browser notifications (Web Push with VAPID: `GET /push/public-key`, `POST
  /push/subscriptions`, `POST /push/subscriptions/remove`; the CRM's service worker is yours), plus WhatsApp; email
  can be added.
* **Deal page, AI and channels (#113, #7, WP-D4):** the AI is never silent. A request it cannot decide (below the
  minimum, special price, change request) is an **open request** shown on the deal with the holding line the buyer
  got. "Take over" / "Pause AI" (the same thing, 2 Dec) works per channel or on all channels, never on the website chat (2 Dec); on a
  taken-over channel the AI answers again only if no staff reply within 12 working hours (setting
  `takeover.ai_fallback_hours`). The deal's
  salesperson, the manager or the MD resumes. READY_TO_CLOSE takes over the buyer's channel automatically. Built:
  `POST /deals/{id}/channels/takeover` and `/channels/release`; the deal shows `open_request` and
  `taken_over_channels`.
* **Follow-ups (#98, #32, WP-D1, WP-D2, built):** "Pause follow-ups" / "Resume follow-ups" on the deal (salesperson,
  manager, MD: `POST /deals/{id}/followups/pause` and `/resume`; the deal shows `followups_paused_at`); follow-ups
  on days 2, 5, 10, 17 and 24 are fixed in code (no settings screen for them).
* **Quote expiry (#100, WP-D3, built):** on expiry the catalogue price is checked; a changed price gives a re-quote
  that arrives as a quote to approve (with the approval reminders), an unchanged price keeps the same quote. After
  a price-list change the manager gets a "quotes with outdated prices" list (`GET /quotes/outdated`) and re-prices
  and re-sends them with one click (`POST /quotes/outdated/reprice`, MFA; a quote whose item or brand would change,
  or whose price would rise, is skipped with the reason). A per-deal "keep refreshing this quote" switch for the
  manager or the MD (`PUT /deals/{id}/quote-refresh`, off by default).
* **Special price (#14, #101, WP-D4, WP-D8):** only the manager or the MD sets, approves or declines a special price; a
  salesperson may propose one. The manager and the MD are both alerted. Below-minimum alerts: 0 min salesperson and
  manager, 30 min the salesperson on their **preferred channel** (WhatsApp or email, a profile field), 60 min a call,
  120 min the manager. A decline is told to the buyer by the salesperson. Built: `POST /deals/{id}/offer` (the
  manager's or MD's special price) and `POST /deals/{id}/offer/decline`.
* **Quote approval screen (#6, #8, #104, #109, #112, #114, WP-D6, WP-D10, WP-D12):** the quote in the buyer's country
  currency with the AED amount once for reference; an internal warning when the AED reference and the AED list total
  differ by fils; quantities in pieces with cartons ("50,000 pcs = 100 cartons of 500") and the carton price; the
  brand on each line; a below-cost warning for the manager and the MD only (a notice; the figures are on `GET
  /catalogue/erp-costs`, manager / MD with MFA); the quote's date, "prices valid on that date" and the team's mobile
  number (#125). The final quote's Approval 2 comes before READY_TO_CLOSE.
* **ERP items (#80, #92, #110, #112, WP-D12, built):** the import report (`POST /catalogue/erp-import`) names every
  for-sale item with no website link and every link to confirm; `GET /catalogue/erp-items` (link, link warning,
  for-sale state, stock in the ERP unit) is the catalogue screen; the manager's for-sale switch is `PUT
  /catalogue/products/{sku}/for-sale`; the admin or the manager sets or removes a link with `PUT
  /catalogue/products/{sku}/website-link` (that confirms it, and imports leave it alone).
* **Which catalogue endpoint for what (#200, #201, #202, #203; 16 Dec):**
  * **Products** (`GET /v1/products`, `POST /v1/products`, `PATCH /v1/products/{id}`) carry the product itself:
    name, SKU, MOQ, delivery days, units per carton, the for-sale state. They change rarely.
  * **Price tiers** (`/v1/products/{id}/price-tiers`, `/v1/price-tiers/{id}`, the history on
    `/v1/products/{id}/history` and `/v1/price-list/history`) carry the prices per quantity band and their
    history; use them for every price change. A tier's `list_price` is the price per piece the quote uses for
    that quantity band (the AI says it per ERP unit, for example per unit of 500 pcs); `min_price` is the floor
    the AI never goes below and is never shown to a buyer. Example: a tier of 1,000 to 49,999 pcs with
    `list_price` 0.25 and `min_price` 0.23: a buyer of 20,000 pcs is quoted 0.25 a piece; in negotiation the
    AI may come down in up to 3 steps to 0.23, never lower; below that only the manager's special price.
  * **Stock** (`GET/PUT /v1/stock`) is kept apart from the product because it changes with every ERP import
    (daily) while the product rarely does.
  * **Website link** (`PUT /v1/catalogue/products/{sku}/website-link`) links an ERP item to its website product
    page; the admin or the manager sets or removes it, and imports leave a link set this way alone.
* **Qualification (#103, WP-D6):** a basic deal (a basic product description and one verified channel; the name is
  optional, 2 Dec) arrives as "Pricing needed" for a manual quote; show clearly what is known and what is missing.
  A staff "new manual deal" form needs only those.
* **Several deals per buyer (#115, D6b, still to come):** one deal per product; a buyer's other deals are listed on
  the contact. Until then several products are lines of one deal (`POST /deals` creates a deal by hand).
* **Roles and audit (#105, #23, WP-D8):** the MD is the master user and can do anything; every stock, catalogue and
  ERP-import change records who, when, the old and the new value, with a history view. An "Away" salesperson's deals
  are reassigned to the backup for good (the manager can reassign them later).
* **Payment (#7, WP-D7):** nothing about payment or the advance in quotes or AI messages; recording the advance amount
  is optional in v1 (required in v2).
* **Channels (#116, WP-D16, still to come):** Telegram is a fourth buyer channel; the inbox and the deal timeline
  show it. A Telegram buyer gives a phone number or an email before a quote (2 Dec).
* **Deleting a buyer's data (#124, WP-D11, built):** a deletion request stops every channel and alerts the manager;
  "Delete this buyer's data" is `POST /deals/{id}/buyer/erase` (manager or MD, MFA).
* **Data (#73, #106, #124):** nothing is deleted or anonymised for now, except a buyer's own request to delete
  their data: the manager is alerted and uses a "Delete this buyer's data" action (MFA); the opt-out record stays.

---

## 3. Sign-in, tokens, sessions (D26)

1. `POST /v1/auth/login {email, password}` -> `{challenge_token, methods, totp_enrolled, expires_at}`.
   `methods` is `["totp","email"]` once the authenticator is set up, `["email"]` before.
2. Second step, either:
   * `POST /v1/auth/mfa/totp {challenge_token, code}` -> tokens with `mfa: true`; or
   * `POST /v1/auth/mfa/email/send {challenge_token}` (204; a 6-digit code goes to the work email, valid
     10 minutes), then `POST /v1/auth/mfa/email/verify {challenge_token, code}` -> tokens with `mfa: true`
     (17 Dec, #333: either second step is the two-step sign-in; only the break-glass admin gets `mfa: false`
     with the email code, and replacing an active authenticator needs an authenticator sign-in).
3. Answer (`TokenOut`): `access_token` (RS256 JWT, 15 minutes), `expires_in`, `mfa`, `amr`,
   `must_change_password`, `totp_enrolled`, `user`. Send `Authorization: Bearer <access_token>` on every call.
4. The refresh token (22 Dec, #358):
   * **Where it comes from.** Only the second step (`/v1/auth/mfa/totp` or `/v1/auth/mfa/email/verify`) and
     every refresh set it, as an **HttpOnly cookie `kx_refresh`** (path `/v1/auth`, SameSite=Strict, Secure in
     production) in the `Set-Cookie` header. It is never in the JSON answer, and page scripts cannot read it.
     The browser sends it by itself to `/v1/auth/*` (use `credentials: "include"`); all tabs share it.
   * **When to refresh.** `POST /v1/auth/refresh` works at any time until the session ends, **12 hours after
     the sign-in** (signed in 14:00, ends 02:00 however often it is refreshed); the access token may already
     have expired. Best: refresh about a minute before `expires_in` runs out, and also once after a `401` on a
     normal call, then repeat that call once.
   * **How.** No body and **no `Authorization` header** (an old one is ignored since #358; in Postman the
     request's Auth is "No Auth"). Each refresh **rotates** the token: the old one stops working and the new
     cookie ends with the session (its `Max-Age` is the time the session has left).
   * **One refresh at a time.** A refresh token used twice ends **every** session of that user (it looks like a
     stolen token): `401` "you were signed out to keep your account safe: this sign-in was renewed twice (two
     open tabs, or a lost connection). Sign in again with your email and password". So in one tab, calls that
     need a new token share one refresh; across tabs, hold a Web Lock (`navigator.locks.request("kx-refresh",
     ...)`) around the refresh, first check whether another tab already sent a fresh token, and pass the new
     access token to the other tabs with a `BroadcastChannel` ("kx-auth"), also to sign every tab out together.
     Keep the access token in memory, never in `localStorage`.
   * **On `401` from refresh**, whatever the text: show the `detail` and go to the login screen. The answer
     also clears the cookie (#359), so a reload does not send the refused token again.
   * **Signing out** (#359, 22 Dec): `POST /v1/auth/logout` with `credentials: "include"`; the access token may
     be sent too. It **always** answers `204` (an expired, broken or missing access token, an ended session or a
     switched-off account never make it fail) and clears the cookie. It ends the session of the refresh cookie
     (also when the browser still holds an older cookie because a refresh answer was lost: the newest session
     of that sign-in ends) and the one a **still valid** access token names. An expired access token alone
     ends nothing, so after a long idle time the cookie is what signs out. Then drop the access token from
     memory and tell the other tabs (`BroadcastChannel` "kx-auth", `logout`).
   * Non-browser clients (Postman with cookies off, scripts) may send `{"refresh_token": ...}` in the body of
     `/v1/auth/refresh` and `/v1/auth/logout` instead: read the value from the `Set-Cookie` header of the
     second step and of each refresh, and keep the newest one.
   Security review M2 (19 Nov): every `/v1/auth/*` call from a browser must come from a CRM origin
   (`KX_APP_CORS_ORIGINS`, or `KX_AUTH__CRM_ORIGINS` when set); any other `Origin` gets `403`. CORS with
   credentials is given only to these CRM origins. The public website's origin belongs in
   `KX_APP_CORS_PUBLIC_ORIGINS`: it may call `/v1/public/*` without credentials and nothing else, so never
   list the website in `KX_APP_CORS_ORIGINS`.
5. `must_change_password: true` (a new user's one-time password): force `POST /v1/auth/password` first.
   Until then every route outside `/v1/auth/*` answers `403` "change your one-time password first" (security
   review L7, 19 Nov). Changing the password ends every other session; the one in use stays signed in.
   Security review L1: an access token works only while its sign-in lives. After sign-out, a password reset,
   an MFA reset or a role change, calls answer `401` "your session has ended; sign in again" within about 10
   seconds: send the user to the login screen. 22 Dec (#357): a deactivated account answers `401` "this
   account is deactivated: ask your manager or an admin to activate it again" and a deleted one "this account
   was deleted: ask your manager to restore it" (calls, `/v1/auth/refresh`, and the sign-in after the right
   password): show the text on the login screen. Sign-in refusals name the problem ("there is no account with
   this email address", "the password is not correct"); `PATCH /v1/users/{id}` with your own id and
   `is_active: false` answers `403`. A session ends 12 hours after sign-in however often it is refreshed (#358).
   `totp_enrolled: false`: offer `POST /v1/auth/totp/enrol` (returns `secret` + `otpauth_uri` to show as a QR
   code), then `POST /v1/auth/totp/confirm {code}`; the next sign-in can use the authenticator.
6. 5 wrong passwords or codes from one IP lock that IP out of the account for 15 minutes (`429`); 50 from all
   IPs together lock the account (security review M3, 19 Nov). 16 Dec (#274 / #277): the three numbers are CRM
   settings the manager, the MD or the admin change (`PUT /v1/settings/auth.max_failed_attempts`,
   `auth.account_lock_failures`, `auth.lockout_minutes`), and a lock-out answers `429` with "too many failed
   attempts; try again in N minutes" and a `Retry-After` header (seconds): show the wait. `GET
   /v1/users/{id}/lockouts` lists the PCs (IP addresses) locked out of an account; `POST /v1/users/{id}/unlock`
   clears them all. Sign-in, the email code and password recovery are rate limited per IP and per typed
   address (`429`, the same for unknown addresses). Forgotten password: `POST /v1/auth/password/reset/start
   {email}` (`202`; at most 3 an hour per address), then `/reset/finish {email, code, new_password}`. Only the
   newest code works; 5 wrong codes lock recovery for the lock-out minutes. Rate limits:
   `KX_AUTH__RESET_MAX_WRONG_CODES`, `KX_AUTH__RATE_<ROUTE>__BURST` / `__PER_MINUTE`
   (`kx.core.settings.AuthSettings`).
7. 16 Dec (#280): a one-time password works 24 hours (`temp_password_expires_at` on `GET /v1/users`); after
   that the sign-in answers `401` "your one-time password has expired: ask your manager for a new one".
   `POST /v1/users/{id}/one-time-password` issues a new one (shown once, with `expires_at`): the admin, the
   manager or the MD at any time (#334, 17 Dec), never for their own account (`403` "use 'change password' for
   your own account"). #270: a refused
   authenticator code says why in `detail`: "this code was already used ...", "... your phone's clock seems
   off ...", "this code comes from an older QR code ... scan the newest QR code" (show it as it is).

Public key for verifying tokens elsewhere: `GET /.well-known/jwks.json`.

---

### Working in Postman (no re-login every 15 minutes)

Import `docs/handoff/postman/Kairox-CRM-quickstart.postman_collection.json`, set `base_url`, `email` and `password` in the
collection variables, then sign in **once**: "1 Sign in", then "2a Send email code" + "2b Verify email code"
(code into `mfa_code`), or "2c Authenticator code" (needed for approvals). From then on a collection
pre-request script renews the 15-minute access token automatically before any request that needs it (it sends
the refresh token in the body, which non-browser clients may do, and keeps the rotated one). Sign in again only
when the session ends: 12 hours after sign-in, or after "Sign out" / a password change.

## 4. Conventions

* Base path `/v1`; JSON in and out; UTF-8. IDs are UUIDs. Times are ISO 8601 in UTC (`...Z` / `+00:00`);
  show them in the user's time zone (Arifa: Asia/Dubai). Dates are `YYYY-MM-DD`.
* **Money is a decimal string** (`"12500.00"`), never a float; keep it as a string or use a decimal library.
  Currency codes are ISO 4217 (`AED`, `USD`, `SAR` ...).
* Lists that can grow are **cursor pages**: `{items: [...], next_cursor: "..." | null}`; pass `cursor` and
  `limit` (1-100) to get the next page. Smaller lists are plain arrays.
* There is no push channel to the CRM today (in-app and browser notifications come with WP-D9, #2, see §2): refresh the inbox and the open deal by polling (for example every
  30 seconds while visible). Staff also get WhatsApp / email alerts (§16).
* **Unverified emails** (security review M8, 19 Nov): an inbound email whose sender failed SPF / DKIM / DMARC
  is shown on the deal its address claims as timeline kind `message_in_unverified` (summary starts
  "Sender not verified:", no contact attached) and in `GET /v1/inbox` as kind `unverified_email` for 7 days.
  Show it with a clear "sender not verified" warning. The AI did not answer it and nothing changed
  automatically (no opt-out, no contact update); the manager and the deal's salesperson got an alert.

---

## 5. Exports and files

* `GET /v1/exports/{list}?format=csv|xlsx` returns the file (`Content-Disposition: attachment`).
* `GET /v1/price-list/export` returns the price list as `.xlsx`. `POST /v1/price-list/import` takes the
  `.xlsx` file itself as the request body (columns `sku, min_qty, max_qty, list_price, min_price, currency`).
  All rows are checked first: any error saves nothing and the answer lists the row errors (§10).
* Quote PDFs are produced and sent by the backend; the deal page shows them through the quote versions.

### 5.1 Product workbook: one Excel file for products, prices and website details (18 Nov)

Client decision: staff keep the whole catalogue in **one workbook**. One upload updates the CRM (prices, tiers,
MOQ, delivery days) **and** the CMS (product details as **drafts**; a manager previews and publishes them in the
CMS, then the website changes). Prices never go to the CMS. Who: **manager, MD, admin**, with the two-step
sign-in (the authenticator app or the email code, #333; `403` otherwise).

Screen "Product workbook" (under Catalogue), three buttons and one result panel:

1. **Download current catalogue**: `GET /v1/catalogue/workbook` returns `product-workbook.xlsx` with the sheets
   *How to fill*, *Products*, *Price tiers*, *Categories*, already filled with today's data. Staff change
   cells; they never start from an empty sheet.
2. **Upload**: `POST /v1/catalogue/workbook/preview` with the `.xlsx` file itself as the request body
   (`Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, max 10 MB). **Saves
   nothing.** Show the answer:
   * `summary`: new / updated / unchanged products, price lists changed, categories changed, website drafts.
   * `errors[]` (`sheet`, `row`, `column`, `message`): a table "Sheet / Row / Column / Problem". If `ok` is
     false, the Apply button stays disabled: staff fix the file and upload again.
   * `warnings[]`: show, but Apply is allowed (e.g. "BOX-1 has no price tiers: it cannot be quoted yet").
   * `products[]`: per product `code`, `is_new`, `changes[]` (`field`, `before`, `after`) and `website_draft`
     (this product's details will be saved in the CMS as a draft). Show old -> new side by side.
   * `price_lists[]`: per product the tiers `before` and `after` as rows `[from qty, to qty, list price,
     minimum price]` (strings, exact; `null` = no upper limit / no minimum).
   * `categories[]`.
3. **Apply**: `POST /v1/catalogue/workbook/apply?token=<token from the preview>` with **the same file** as the
   body. Saves everything or nothing and answers the counts. `409` = the catalogue changed since the preview
   (someone else saved, or another file was sent): upload again to get a new preview. `422` = the file has
   errors.

After Apply show: "Saved. N product(s) were sent to the website as drafts: open the CMS, preview and publish
them." Keep the uploaded file in browser memory between preview and apply (do not ask the user to pick it
twice).

Rules the screen can repeat to staff (they are also in the *How to fill* sheet): a blank cell keeps the current
value and `-` clears it; never change a code; a product missing from the file is kept (Active = No stops
selling it); in *Price tiers* list all tiers of a product, a product not in that sheet keeps its prices; no
prices in text columns; photos and videos are added in the CMS.

History: every workbook upload is in `GET /v1/price-list/history` (action `catalogue.workbook_applied`) and each
product's changes in `GET /v1/products/{id}/history` (actions `product.created`, `product.updated`,
`price_tier.created`). The MD reads these on the price-list history screen.


### 5.2 Message texts and templates: editable by the manager and the MD (18 Nov)

Client decisions: the **manager** edits the wording of the AI's fixed phrases, the buyer messages that carry
quotes and summaries, and the staff alerts; the **MD** may edit too and sees every change; staff write
**English only** and the AI translates the buyer and AI texts into Arabic, Hindi, Tamil, Chinese and Sinhala.
Legal and opt-out wording is not editable and not listed.

Screen "Message texts" (Settings), grouped by `group`: `ai` (what the AI says in fixed situations), `buyer`
(quote and summary messages), `staff` (alerts, English only).

* `GET /v1/texts` (manager, MD, admin): per text `key`, `note` (where it is used: show it), `en` (in use),
  `builtin_en`, `placeholders` and `languages[]` with `status`: `built-in`, `edited`, `translated`,
  `outdated` (the AI has not translated the new English yet: the previous text is still sent) or `missing`
  (English is sent in that language).
* **Edit** (manager / MD, authenticator sign-in): `PUT /v1/texts/{key}` `{"text": "..."}`. Live within 30
  seconds. Show the placeholders as chips the user must keep, e.g. `{name}`, `{hours}`; a `422` with
  `reason: "invalid_text"` lists the problem in `detail` (a placeholder missing or unknown, or an amount with a
  currency: prices only ever come from the approved quote). After saving buyer / AI texts show "Translating
  into 5 languages..." and refresh the list a minute later.
* **Undo**: `POST /v1/texts/{key}/reset` brings back the built-in wording; or open the history and save an
  older text again.
* **History** (the MD's view): `GET /v1/texts/{key}/history`: who, when, old and new text, translations.
* "Translate all missing languages" button: `POST /v1/texts/translate-missing` (manager / MD).

**WhatsApp / email templates** (`/v1/admin/message-templates`, manager, MD, admin with the two-step sign-in):
every edit is a version. Editing the **live** WhatsApp template creates a new version (`provider_status:
submitted`, `provider_name` e.g. `quote_ready_v2`, the name to submit to Meta); the live version (`live: true`)
keeps being sent until Meta approves the new one, then record Meta's decision with `POST
/v1/admin/message-templates/{id}/status` `{"provider_status": "approved"}`: it becomes live and the previous
one `superseded`. A version not yet approved is changed in place. Email templates go live at once. List with
`?current_only=true` for the main table and without it for the version history.


### 5.3 Company details: letterhead, logo and bank details on quotes (18 Nov)

Client decision: **admin, MD and manager** change the company details printed on quotes and Requirement
Summaries (authenticator sign-in to save). New documents use them within 30 seconds; quotes already sent keep
their PDF.

* `GET /v1/company`: `saved` (what staff set; an empty field means "use the default from company.yaml"),
  `printed` (what quotes print now) and `has_logo`. Show `printed` as a live preview next to the form.
* `PATCH /v1/company` with only the changed fields: `name`, `address`, `trn`, `phone`, `email` and `bank`
  {`account_name`, `bank_name`, `iban`, `swift`}. `""` clears a field. `422` with `reason: "invalid_company"`
  and `errors[]` (field + message): TRN must have 15 digits, the IBAN is checked (checksum), SWIFT 8 or 11
  characters, email and phone format. Show each message under its field.
* Logo: `PUT /v1/company/logo` with the PNG or JPEG file itself as the body (`Content-Type: image/png` or
  `image/jpeg`, max 200 KB); `DELETE /v1/company/logo` removes it.
* **Bank details:** changing any bank field sends an alert to the MD and the manager (payment-fraud
  protection). Before saving, show a confirmation: "Buyers will pay to this account. The MD and manager will be
  notified." Every change is in the settings history.


### 5.4 FX rates are automatic (18 Nov)

A daily job (06:05 Dubai) stores the rate of each quote currency (`source` = `auto:open-er-api`). The FX
screen (`GET /v1/fx-rates`) shows `source` and `as_of`; label automatic rates "automatic" and manual ones
"entered by manager". `POST /v1/fx-rates` still sets the manager's rate for a day, and an automatic update never
replaces it. If a rate moves more than 10 % in a day it is not stored and the manager gets an alert; quotes
then use the last rate (its date is printed on the quote).

---

## 6. Errors

Business errors are RFC 9457 `application/problem+json`:

```json
{
  "type": "https://errors.kairox.ai/rule_violation",
  "title": "Business rule violated",
  "status": 422,
  "detail": "a price that is not in an approved quote cannot be sent; revise the quote instead",
  "instance": "/v1/deals/0190.../messages",
  "reason": "unapproved_price",
  "amounts": ["AED 9.50"]
}
```

| Status | `type` ends with | Meaning for the screen |
|---|---|---|
| 401 | `unauthorized` | Not signed in / token expired: refresh, else go to login |
| 403 | `forbidden` | Wrong role, someone else's deal, MFA needed, or the MD has taken the deal over |
| 404 | `not_found` | Gone or not visible to this user |
| 409 | `conflict` | Changed by someone else: reload |
| 422 | `rule_violation` | A business rule refused it: show `detail`; switch on `reason` where listed above |
| 429 | `too_many_requests` | Locked out / rate-limited: wait |
| 503 | `unavailable` | A dependency (email, calls) is down: try again later |

Request-shape errors (a missing or wrong field) come from the framework as `422` with
`{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}`: show them next to the fields.

---

## CRM endpoint reference

### admin

#### `GET /v1/settings`

§20.11 business settings (timers, follow-up days, VAT, Incoterm, validity, hours, opt-out rules ...).

**Who:** admin, manager, md

**Response 200:** list of `SettingOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "key": "<key>",
    "value": "<value>",
    "description": "<description>",
    "updated_at": "2026-12-15T09:00:00+04:00",
    "label": "<label>",
    "unit": "<unit>",
    "parts": {}
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/settings/{key}`

Manager / admin (MFA): change one business setting (validated; logged).

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `key` | path | string | yes |  |

**Request body** (`application/json`): `SettingIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `value` | any | yes |  |

<details><summary>Example request</summary>

```json
{
  "value": "<value>"
}
```

</details>

**Response 200:** `SettingOut`

<details><summary>Example response 200</summary>

```json
{
  "key": "<key>",
  "value": "<value>",
  "description": "<description>",
  "updated_at": "2026-12-15T09:00:00+04:00",
  "label": "<label>",
  "unit": "<unit>",
  "parts": {}
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/feature-flags`

§20.11 the feature switches and whether each is on (API test 2 Dec: the screen could switch one but not show its state).

**Who:** admin, manager, md

**Response 200:** list of `FlagOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "key": "<key>",
    "enabled": false,
    "updated_at": "2026-12-15T09:00:00+04:00",
    "purpose": "",
    "default": false
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/feature-flags/{key}`

Manager / admin (MFA): switch a feature on or off (v2 features stay off in v1, D14).

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `key` | path | string | yes |  |

**Request body** (`application/json`): `FlagIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `enabled` | boolean | yes |  |

<details><summary>Example request</summary>

```json
{
  "enabled": false
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `PUT /v1/users/{user_id}/availability`

§9.3: away / holiday with a backup (the manager, an admin, or the user themself).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `user_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `AvailabilityIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `is_away` | boolean | yes |  |
| `backup_user_id` | string (uuid) or null | no |  |

<details><summary>Example request</summary>

```json
{
  "is_away": false,
  "backup_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
}
```

</details>

**Response 200:** `UserOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "full_name": "<full_name>",
  "role": "<role>",
  "is_active": false,
  "is_away": false,
  "backup_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "languages": [
    "en"
  ],
  "countries": [
    "<countries>"
  ],
  "category_codes": [
    "<category_codes>"
  ],
  "alert_channels": [
    "<alert_channels>"
  ]
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/dashboard/summary`

Compact pipeline summary: deals by stage, open pipeline value, approvals pending / overdue, open tasks. #207 (16 Dec): the material-rate list only with the v2 cost pricing.

**Who:** manager, md

**Response 200:** `DashboardSummary`

<details><summary>Example response 200</summary>

```json
{
  "deals_by_stage": {},
  "open_pipeline_aed": "<open_pipeline_aed>",
  "approvals_pending": 1,
  "approvals_overdue": 1,
  "open_tasks": 1,
  "ai_paused_deals": 1,
  "materials": [
    {
      "material_code": "<material_code>",
      "days_since_approval": null,
      "level": "ok"
    }
  ]
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/admin/kill-switch`

D35 kill switch: the current level, what it stops, and (#278) each channel's own switch.

**Who:** admin, manager, md

**Response 200:** `KillSwitchOut`

<details><summary>Example response 200</summary>

```json
{
  "level": "off",
  "marketing_stopped": false,
  "calls_stopped": false,
  "voice_stopped": false,
  "all_held": false,
  "channels": {}
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/admin/kill-switch`

Admin, manager or MD (MFA): set the kill-switch level (off, marketing, calls, text_only, hold); logged.

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `KillSwitchIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `level` | `off` \| `marketing` \| `calls` \| `text_only` \| `hold` | yes |  |

<details><summary>Example request</summary>

```json
{
  "level": "off"
}
```

</details>

**Response 200:** `KillSwitchOut`

<details><summary>Example response 200</summary>

```json
{
  "level": "off",
  "marketing_stopped": false,
  "calls_stopped": false,
  "voice_stopped": false,
  "all_held": false,
  "channels": {}
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/admin/kill-switch/channels/{channel}`

#278 (16 Dec): switch one channel off or on, whatever the level: `whatsapp`, `email`, `telegram`, `phone` (calls), `web_chat` (the website assistant) or `voice` (website voice). Logged.

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `channel` | path | `whatsapp` \| `email` \| `telegram` \| `phone` \| `web_chat` \| `voice` | yes |  |

**Request body** (`application/json`): `ChannelSwitchIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `off` | boolean | yes |  |

<details><summary>Example request</summary>

```json
{
  "off": false
}
```

</details>

**Response 200:** `KillSwitchOut`

<details><summary>Example response 200</summary>

```json
{
  "level": "off",
  "marketing_stopped": false,
  "calls_stopped": false,
  "voice_stopped": false,
  "all_held": false,
  "channels": {}
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/admin/logging/debug`

The DEBUG log window now open

**Who:** admin (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Response 200:** `DebugWindowOut`

<details><summary>Example response 200</summary>

```json
{
  "open": "<open>",
  "all_until": "<all_until>",
  "deals": {},
  "set_by": "<set_by>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/admin/logging/debug`

Open DEBUG logs for everything or one deal

**Who:** admin (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `OpenDebug`

| Field | Type | Required | Notes |
|---|---|---|---|
| `deal` | string or null | no | Deal id or number (e.g. D-2026-00042); empty = everything |
| `minutes` | integer | no | ≥ 1.0; ≤ 240.0; default `60` |

<details><summary>Example request</summary>

```json
{
  "deal": "<deal>",
  "minutes": 60
}
```

</details>

**Response 200:** `DebugWindowOut`

<details><summary>Example response 200</summary>

```json
{
  "open": "<open>",
  "all_until": "<all_until>",
  "deals": {},
  "set_by": "<set_by>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/admin/logging/debug`

Close the DEBUG window (or one deal)

**Who:** admin (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal` | query | string or null | no |  |

**Response 200:** `DebugWindowOut`

<details><summary>Example response 200</summary>

```json
{
  "open": "<open>",
  "all_until": "<all_until>",
  "deals": {},
  "set_by": "<set_by>"
}
```

</details>

**Response 4XX:** `Problem`

---

### admin: channels

#### `GET /v1/admin/channel-accounts`

§20.11 company WhatsApp numbers and email addresses, with the countries each number serves.

**Who:** admin, manager, md

**Response 200:** list of `ChannelAccountOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "channel": "<channel>",
    "provider": "<provider>",
    "external_account_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "display_name": "<display_name>",
    "address": "<address>",
    "purpose": "<purpose>",
    "status": "<status>",
    "region": "<region>",
    "countries": [
      "<countries>"
    ],
    "is_default": false,
    "created_at": "2026-12-15T09:00:00+04:00"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/admin/channel-accounts`

WP-E7 (API-01): add a company sending identity on a fresh install: a WhatsApp number (Meta's phone_number_id), the sales e-mail address or the Telegram bot. `secret_ref` names where its token is kept, never the token. The same provider account twice, or a second default for the same channel and purpose, is a 409.

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `ChannelAccountIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `channel` | `whatsapp` \| `email` \| `telegram` | yes |  |
| `provider` | `meta_cloud` \| `stalwart` \| `ses` \| `telegram_bot` | yes |  |
| `external_account_id` | string | yes | min length 1; max length 200 |
| `display_name` | string | yes | min length 1; max length 200 |
| `address` | string | yes | min length 1; max length 320 |
| `purpose` | `customer` \| `internal_alerts` | no | default `"customer"` |
| `secret_ref` | string | yes | min length 1; max length 500 |
| `status` | `active` \| `disabled` \| `pending_verification` | no | default `"active"` |
| `region` | string or null | no |  |
| `countries` | list of string | no | max items 250 |
| `is_default` | boolean | no | default `false` |

<details><summary>Example request</summary>

```json
{
  "channel": "whatsapp",
  "provider": "meta_cloud",
  "external_account_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "display_name": "<display_name>",
  "address": "<address>",
  "purpose": "customer",
  "secret_ref": "<secret_ref>",
  "status": "active",
  "region": "<region>",
  "countries": [
    "<countries>"
  ],
  "is_default": false
}
```

</details>

**Response 201:** `ChannelAccountOut`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "channel": "<channel>",
  "provider": "<provider>",
  "external_account_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "display_name": "<display_name>",
  "address": "<address>",
  "purpose": "<purpose>",
  "status": "<status>",
  "region": "<region>",
  "countries": [
    "<countries>"
  ],
  "is_default": false,
  "created_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/admin/channel-accounts/{account_id}`

Regional routing for WhatsApp numbers: which countries a number serves, the default number. A second default for the same channel and purpose is a 409 (unset the other one first).

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `account_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ChannelAccountPatch`

| Field | Type | Required | Notes |
|---|---|---|---|
| `display_name` | string or null | no |  |
| `region` | string or null | no |  |
| `countries` | list of string or null | no |  |
| `is_default` | boolean or null | no |  |
| `status` | `active` \| `disabled` or null | no |  |

<details><summary>Example request</summary>

```json
{
  "display_name": "<display_name>",
  "region": "<region>",
  "countries": [
    "<countries>"
  ],
  "is_default": false,
  "status": "active"
}
```

</details>

**Response 200:** `ChannelAccountOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "channel": "<channel>",
  "provider": "<provider>",
  "external_account_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "display_name": "<display_name>",
  "address": "<address>",
  "purpose": "<purpose>",
  "status": "<status>",
  "region": "<region>",
  "countries": [
    "<countries>"
  ],
  "is_default": false,
  "created_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/admin/message-templates`

§20.11 message templates and Meta's approval state, every version (the history), newest first; `live` marks the version being sent. `current_only=true`: the newest version of each template.

**Who:** admin, manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `current_only` | query | boolean | no | default `false` |

**Response 200:** list of `TemplateOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "channel": "<channel>",
    "name": "Aisha Khan",
    "language": "en",
    "category": "<category>",
    "provider_status": "<provider_status>",
    "subject": "<subject>",
    "body": "<body>",
    "variables": [
      "<variables>"
    ],
    "version": 1,
    "provider_name": "<provider_name>",
    "live": false,
    "created_by": "<created_by>",
    "created_at": "2026-12-15T09:00:00+04:00",
    "updated_at": "2026-12-15T09:00:00+04:00"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/admin/message-templates`

Add or change a template. Editing the live (approved) WhatsApp version creates a NEW version that waits for Meta under its own name; the approved one keeps sending until Meta approves the new one. A version not yet approved (draft, submitted, rejected) is changed in place. Email templates go live at once (no provider approval); the previous email version is kept as history.

**Who:** manager, md, admin (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `TemplateIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `channel` | `whatsapp` \| `email` | yes |  |
| `name` | string | yes | pattern `^[a-z0-9_]{1,64}$` |
| `language` | string | yes | min length 2; max length 16 |
| `category` | `utility` \| `marketing` \| `authentication` \| `internal` | no | default `"utility"` |
| `subject` | string or null | no |  |
| `body` | string | yes | min length 1; max length 4000 |
| `variables` | list of string | no | max items 20 |

<details><summary>Example request</summary>

```json
{
  "channel": "whatsapp",
  "name": "Aisha Khan",
  "language": "en",
  "category": "utility",
  "subject": "<subject>",
  "body": "<body>",
  "variables": [
    "<variables>"
  ]
}
```

</details>

**Response 200:** `TemplateOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "channel": "<channel>",
  "name": "Aisha Khan",
  "language": "en",
  "category": "<category>",
  "provider_status": "<provider_status>",
  "subject": "<subject>",
  "body": "<body>",
  "variables": [
    "<variables>"
  ],
  "version": 1,
  "provider_name": "<provider_name>",
  "live": false,
  "created_by": "<created_by>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "updated_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/admin/message-templates/{template_id}/status`

Record Meta's decision on a WhatsApp template version. Approving it makes it the one that is sent; the version sent before becomes `superseded` (kept as history).

**Who:** manager, md, admin (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `template_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `TemplateStatusIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `provider_status` | `draft` \| `submitted` \| `approved` \| `rejected` \| `paused` \| `superseded` | yes |  |

<details><summary>Example request</summary>

```json
{
  "provider_status": "draft"
}
```

</details>

**Response 200:** `TemplateOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "channel": "<channel>",
  "name": "Aisha Khan",
  "language": "en",
  "category": "<category>",
  "provider_status": "<provider_status>",
  "subject": "<subject>",
  "body": "<body>",
  "variables": [
    "<variables>"
  ],
  "version": 1,
  "provider_name": "<provider_name>",
  "live": false,
  "created_by": "<created_by>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "updated_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

### auth

#### `POST /v1/auth/login`

Step 1: email + password. Answers the second steps on offer (TOTP first; email code fallback).

**Who:** public

**Request body** (`application/json`): `LoginIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | min length 3; max length 320 |
| `password` | string | yes | min length 1; max length 256 |

<details><summary>Example request</summary>

```json
{
  "email": "qa.buyer@example.com",
  "password": "<password>"
}
```

</details>

**Response 200:** `ChallengeOut`

<details><summary>Example response 200</summary>

```json
{
  "challenge_token": "<challenge_token>",
  "methods": [
    "totp"
  ],
  "totp_enrolled": false,
  "expires_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/auth/mfa/totp`

Step 2 with the authenticator app: `mfa=true` (needed for approvals, price edits, settings).

**Who:** public

**Request body** (`application/json`): `CodeIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `challenge_token` | string | yes | min length 10; max length 200 |
| `code` | string | yes | min length 6; max length 10 |

<details><summary>Example request</summary>

```json
{
  "challenge_token": "<challenge_token>",
  "code": "<code>"
}
```

</details>

**Response 200:** `TokenOut`

<details><summary>Example response 200</summary>

```json
{
  "access_token": "<access_token>",
  "token_type": "Bearer",
  "expires_in": 1,
  "mfa": false,
  "amr": [
    "<amr>"
  ],
  "must_change_password": false,
  "totp_enrolled": false,
  "user": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "email": "qa.buyer@example.com",
    "full_name": "<full_name>",
    "role": "<role>",
    "phone_e164": "+971500000001",
    "is_active": false,
    "is_away": false,
    "languages": [
      "en"
    ],
    "countries": [
      "<countries>"
    ],
    "category_codes": [
      "<category_codes>"
    ],
    "alert_channels": [
      "<alert_channels>"
    ],
    "telegram_linked": false
  }
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/auth/mfa/email/send`

Fallback second step: a 6-digit code to the staff member's work address (valid 10 minutes). Local stack only (`log_staff_codes`, KX_ENV=local): the code is also logged, and a mail failure is not an error, so staff can sign in on a PC with no mail server.

**Who:** public

**Request body** (`application/json`): `ChallengeIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `challenge_token` | string | yes | min length 10; max length 200 |

<details><summary>Example request</summary>

```json
{
  "challenge_token": "<challenge_token>"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/auth/mfa/email/verify`

Step 2 with the email code: `mfa=true` like the authenticator (#333, 17 Dec), except the break-glass admin; replacing a working authenticator still needs an authenticator sign-in.

**Who:** public

**Request body** (`application/json`): `CodeIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `challenge_token` | string | yes | min length 10; max length 200 |
| `code` | string | yes | min length 6; max length 10 |

<details><summary>Example request</summary>

```json
{
  "challenge_token": "<challenge_token>",
  "code": "<code>"
}
```

</details>

**Response 200:** `TokenOut`

<details><summary>Example response 200</summary>

```json
{
  "access_token": "<access_token>",
  "token_type": "Bearer",
  "expires_in": 1,
  "mfa": false,
  "amr": [
    "<amr>"
  ],
  "must_change_password": false,
  "totp_enrolled": false,
  "user": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "email": "qa.buyer@example.com",
    "full_name": "<full_name>",
    "role": "<role>",
    "phone_e164": "+971500000001",
    "is_active": false,
    "is_away": false,
    "languages": [
      "en"
    ],
    "countries": [
      "<countries>"
    ],
    "category_codes": [
      "<category_codes>"
    ],
    "alert_channels": [
      "<alert_channels>"
    ],
    "telegram_linked": false
  }
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/auth/refresh`

A new access token, at any time until the session's end (12 h after the sign-in; a refresh never moves it). Send no `Authorization` header (an old one is ignored) and no body in a browser: the `kx_refresh` cookie is sent by itself (`credentials: "include"`). The refresh token rotates and the new cookie ends with the session. Only one refresh at a time: a reused old token ends every session of the user (401 "you were signed out to keep your account safe ..."). Any 401 also clears the cookie: go to sign-in.

**Who:** public

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `kx_refresh` | cookie | string or null | no |  |

**Request body** (`application/json`): `RefreshIn` or null

<details><summary>Example request</summary>

```json
{
  "refresh_token": "<refresh_token>"
}
```

</details>

**Response 200:** `TokenOut`

<details><summary>Example response 200</summary>

```json
{
  "access_token": "<access_token>",
  "token_type": "Bearer",
  "expires_in": 1,
  "mfa": false,
  "amr": [
    "<amr>"
  ],
  "must_change_password": false,
  "totp_enrolled": false,
  "user": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "email": "qa.buyer@example.com",
    "full_name": "<full_name>",
    "role": "<role>",
    "phone_e164": "+971500000001",
    "is_active": false,
    "is_away": false,
    "languages": [
      "en"
    ],
    "countries": [
      "<countries>"
    ],
    "category_codes": [
      "<category_codes>"
    ],
    "alert_channels": [
      "<alert_channels>"
    ],
    "telegram_linked": false
  }
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/auth/logout`

End this sign-in, always (#359, 22 Dec): `204`, and the `kx_refresh` cookie is cleared. Ended: the session of the refresh token (the cookie: send `credentials: "include"`; a client without cookies may send `{"refresh_token": ...}`), followed to the newest link of its chain, and the one a still-valid access token names. An expired, broken or missing access token is ignored, never refused, so signing out works after any idle time.

**Who:** public

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `kx_refresh` | cookie | string or null | no |  |

**Request body** (`application/json`): `RefreshIn` or null

<details><summary>Example request</summary>

```json
{
  "refresh_token": "<refresh_token>"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `GET /v1/auth/me`

The signed-in staff member (name, role, languages, alert channels) for the screen header.

**Who:** any signed-in staff

**Response 200:** `StaffUserOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "email": "qa.buyer@example.com",
  "full_name": "<full_name>",
  "role": "<role>",
  "phone_e164": "+971500000001",
  "is_active": false,
  "is_away": false,
  "languages": [
    "en"
  ],
  "countries": [
    "<countries>"
  ],
  "category_codes": [
    "<category_codes>"
  ],
  "alert_channels": [
    "<alert_channels>"
  ],
  "telegram_linked": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/auth/me/telegram-link`

#149 (16 Dec): the signed-in staff member's link to the company's Telegram bot (24 hours). Opening it and pressing Start once makes CRM notices (approval waiting, special price, pricing needed ...) reach their Telegram too. 503 when the bot is not set up.

**Who:** any signed-in staff

**Response 200:** `TelegramLinkOut`

<details><summary>Example response 200</summary>

```json
{
  "url": "https://www.arifapack.com/products",
  "linked": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/auth/totp/enrol`

A new authenticator seed for the signed-in user (active only after /totp/confirm). Replacing an active authenticator needs a TOTP sign-in (D4) and the user is told by email.

**Who:** any signed-in staff

**Response 200:** `TotpEnrolOut`

<details><summary>Example response 200</summary>

```json
{
  "secret": "<secret>",
  "otpauth_uri": "<otpauth_uri>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/auth/totp/confirm`

The first code from the app switches TOTP on. Sign in again to get an MFA session.

**Who:** any signed-in staff

**Request body** (`application/json`): `TotpConfirmIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `code` | string | yes | min length 6; max length 10 |

<details><summary>Example request</summary>

```json
{
  "code": "<code>"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/auth/password`

Change the password (ends every other session).

**Who:** any signed-in staff

**Request body** (`application/json`): `PasswordChangeIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `current_password` | string | yes | min length 1; max length 256 |
| `new_password` | string | yes | min length 12; max length 256 |

<details><summary>Example request</summary>

```json
{
  "current_password": "<current_password>",
  "new_password": "<new_password>"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/auth/password/reset/start`

Recovery: a code to the work address. Always 202 (nobody learns which addresses exist); 429 when the rate limit for this IP or this typed address is reached (the same for unknown addresses, M3). L6: the code is mailed after the response, so a real address answers as fast as an unknown one.

**Who:** public

**Request body** (`application/json`): `ResetStartIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | min length 3; max length 320 |

<details><summary>Example request</summary>

```json
{
  "email": "qa.buyer@example.com"
}
```

</details>

**Response 202:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/auth/password/reset/finish`

Recovery step 2: the emailed code + a new password (min 12 characters); every session ends.

**Who:** public

**Request body** (`application/json`): `ResetFinishIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | min length 3; max length 320 |
| `code` | string | yes | min length 6; max length 10 |
| `new_password` | string | yes | min length 12; max length 256 |

<details><summary>Example request</summary>

```json
{
  "email": "qa.buyer@example.com",
  "code": "<code>",
  "new_password": "<new_password>"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `GET /.well-known/jwks.json`

The public key that verifies staff access tokens (RS256, D26).

**Who:** public

**Response 200:** object

**Response 4XX:** `Problem`

---

### change-requests

#### `GET /v1/change-requests`

Open cards with SLA timers, oldest due first. A salesperson sees the cards of their own deals. 28 Dec: a price below the minimum (`type` `price`) is here too; `waits_for` says who acts next (`team`, the buyer, or the approval of `revision`) and `actions` which buttons the signed-in person has. BE-22 (19 Dec): narrowed by `type`, `assigned_to`, `escalated` (true: escalated to the manager; false: not), `waits_for` and `q` (the buyer's words or their English translation); the same visibility. BE-21: the next page is `offset` (the number of cards already shown); `GET /change-requests/counts` gives the totals. The answer stays a list.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `status` | query | `open` \| `closed` | no | default `"open"` |
| `limit` | query | integer | no | ≥ 1; ≤ 200; default `100` |
| `offset` | query | integer | no | ≥ 0; ≤ 100000; default `0` |
| `deal_id` | query | string (uuid) or null | no |  |
| `type` | query | string or null | no |  |
| `assigned_to` | query | string (uuid) or null | no |  |
| `escalated` | query | boolean or null | no |  |
| `q` | query | string or null | no |  |
| `waits_for` | query | `team` \| `buyer` \| `approval` or null | no |  |

**Response 200:** list of `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "type": "<type>",
    "buyer_text": "<buyer_text>",
    "buyer_text_en": "<buyer_text_en>",
    "fields": [
      {}
    ],
    "ai_notes": "<ai_notes>",
    "status": "<status>",
    "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "sla_due_at": "2026-12-15T09:00:00+04:00",
    "escalated_at": "2026-12-15T09:00:00+04:00",
    "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "decline_reason": "<decline_reason>",
    "answer": "<answer>",
    "created_at": "2026-12-15T09:00:00+04:00",
    "buyer_name": "<buyer_name>",
    "buyer_identified": false,
    "buyer_confirmed": false,
    "company_name": "<company_name>",
    "title": "",
    "assigned_to_name": "<assigned_to_name>",
    "deal_number": "<deal_number>",
    "waits_for": "team",
    "waits_since": "2026-12-15T09:00:00+04:00",
    "ask": {
      "currency": "AED",
      "product": null,
      "unit": "pcs",
      "pieces_per_unit": 1,
      "unit_price": null,
      "quantity": null,
      "quoted_price": null,
      "quoted_quantity": null,
      "offer_price": null,
      "offer_quantity": null
    },
    "chat_before": "<chat_before>",
    "ai_answer": "<ai_answer>",
    "asked_again": 0,
    "asked_again_at": "2026-12-15T09:00:00+04:00",
    "revision": {
      "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "version_no": 1,
      "quote_number": "<quote_number>",
      "kind": "<kind>",
      "status": "<status>",
      "approval_id": null,
      "approval_kind": null
    },
    "actions": []
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/change-requests/counts`

BE-21 (19 Dec): how many open and closed cards the list has with these filters (the same filters and visibility as the list), for the tab counts and the pager.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | query | string (uuid) or null | no |  |
| `type` | query | string or null | no |  |
| `assigned_to` | query | string (uuid) or null | no |  |
| `escalated` | query | boolean or null | no |  |
| `q` | query | string or null | no |  |
| `waits_for` | query | `team` \| `buyer` \| `approval` or null | no |  |

**Response 200:** `RequestCounts`

<details><summary>Example response 200</summary>

```json
{
  "open": 1,
  "closed": 1
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/change-requests/{cr_id}`

§13 change request card: what the buyer asked (their words), current vs requested values, SLA.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/start`

Take the change request (starts work; the SLA keeps running).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/revise`

"Revise quote": a new version with the edits; approving it resolves the card (§13.3-4). 422 `question_needs_answer`: a buyer's question is answered (`/answer`) or declined (#376). 28 Dec: the same answers and refusals as `POST /deals/{id}/quotes/revise`.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `QuoteEditsIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `lines` | list of `LineEditIn` | no | default `[]` |
| `base_version_id` | string (uuid) or null | no | The newest version when the form was opened. 409 `old_version` when another one was made since (28 Dec) |
| `order_key` | string or null | no | The `order_key` the form was opened with. 409 `old_version` when the buyer or a colleague changed the order since (29 Dec) |
| `delivery_time_text` | string or null | no | A date or a number of days (28 Dec), else 422 `delivery_time_no_date` |
| `delivery_place` | string or null | no |  |
| `incoterm` | `EXW` \| `FCA` \| `FOB` \| `CFR` \| `CIF` \| `CPT` \| `CIP` \| `DAP` \| `DDP` or null | no |  |
| `payment_terms_text` | string or null | no | Refused in v1 (#7): 422 `no_payment_terms_v1` if not empty |
| `note` | string or null | no |  |
| `buyer_note` | string or null | no | What changed, for the buyer: "Updated: delivery in 5 working days". Left out keeps the note of a version that still waits; an empty one takes it away |
| `cover_note` | string or null | no |  |
| `currency` | string or null | no |  |
| `freight` | number or string or null | no |  |
| `freight_description` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "lines": [],
  "base_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "order_key": "<order_key>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "incoterm": "EXW",
  "payment_terms_text": "<payment_terms_text>",
  "note": "<note>",
  "buyer_note": "<buyer_note>",
  "cover_note": "<cover_note>",
  "currency": "AED",
  "freight": 1,
  "freight_description": "<freight_description>"
}
```

</details>

**Response 201:** `QuoteVersionOut`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "version_no": 1,
  "kind": "<kind>",
  "status": "<status>",
  "currency": "AED",
  "subtotal": "<subtotal>",
  "vat_rate": "<vat_rate>",
  "vat_amount": "<vat_amount>",
  "total": "<total>",
  "total_aed": "<total_aed>",
  "incoterm": "<incoterm>",
  "validity_days": 1,
  "valid_until": "2026-12-15",
  "clauses": [
    "<clauses>"
  ],
  "approver_summary": "<approver_summary>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "delivery_requested_date": "2026-12-15",
  "delivery_from_buyer": false,
  "payment_terms_text": "<payment_terms_text>",
  "fx_rate": "<fx_rate>",
  "fx_rate_date": "2026-12-15",
  "cover_note": "<cover_note>",
  "change_summary": "<change_summary>",
  "pdf_s3_key": "<pdf_s3_key>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "lines": [],
  "approval": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "kind": "<kind>",
    "status": "<status>",
    "reason": "below_minimum",
    "required_role": "<required_role>",
    "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "assigned_user_name": "<assigned_user_name>",
    "submitted_at": "2026-12-15T09:00:00+04:00",
    "deadline_at": "2026-12-15T09:00:00+04:00",
    "decided_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "decided_by_name": "<decided_by_name>",
    "decided_at": "2026-12-15T09:00:00+04:00",
    "decision_note": "<decision_note>"
  },
  "sent_at": "2026-12-15T09:00:00+04:00",
  "sent_channels": [],
  "buyer_confirmed_at": "2026-12-15T09:00:00+04:00",
  "steps": [],
  "manager_step": {
    "state": "waiting",
    "made": "manual",
    "reason": "below_minimum",
    "reason_text": "<reason_text>",
    "manager_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "manager_name": "<manager_name>",
    "manager_role": "<manager_role>",
    "asked_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "asked_by_name": "<asked_by_name>",
    "at": "2026-12-15T09:00:00+04:00",
    "due_at": "2026-12-15T09:00:00+04:00",
    "note": "<note>"
  },
  "unchanged": false,
  "delivery_warning": "<delivery_warning>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/resolve`

Close the change request as done: §13.4 "Resolved (new version sent)", so `version_id` is a version approved and sent after the request (422 `no_new_version` otherwise). Approving the revision made with "Revise quote" resolves the card by itself; a request that needs no new quote is answered (`/answer`) or declined.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ResolveIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `version_id` | string (uuid) | yes |  |

<details><summary>Example request</summary>

```json
{
  "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
}
```

</details>

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/answer`

#376: answer the buyer's question (a card of type `question`, or any request that needs no new quotation). The AI passes the answer on to the buyer, unless `tell_buyer` is false, and the card is resolved. 422 `price_in_answer`: a price goes on a quotation. 422 `needs_revision` (27 Dec): a price, quantity or product request ends with "Revise quote" or "Decline". 422 `not_in_catalogue` (27 Dec): the answer names an item code that is not for sale in the catalogue (`fields`: the codes).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `AnswerIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `answer` | string | yes | min length 1; max length 1000 |
| `tell_buyer` | boolean | no | default `true` |

<details><summary>Example request</summary>

```json
{
  "answer": "<answer>",
  "tell_buyer": true
}
```

</details>

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/confirm`

28 Dec: "The answer is right": the AI answered the buyer's question at once from the product details (`ai_answer`) and the salesperson or the manager confirms it. The AI tells the buyer shortly that our team confirmed it, unless `tell_buyer` is false. 422 `no_ai_answer`: there is nothing to confirm, use `/answer`.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ConfirmAnswerIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `tell_buyer` | boolean | no | default `true` |

<details><summary>Example request</summary>

```json
{
  "tell_buyer": true
}
```

</details>

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/price`

28 Dec: the manager or the MD (two-step sign-in) answers a price request: "Accept" (`accept` true, with the figures on the screen; 409 `ask_changed` when the buyer asked for another price meanwhile) or another price, for `quantity` when it is not the one discussed. The AI tells the buyer at once. 422 `above_offer`: a special price is never above our current offer.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `PriceAnswerIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `unit_price` | number or string | yes |  |
| `quantity` | number or string or null | no |  |
| `accept` | boolean | no | default `false` |

<details><summary>Example request</summary>

```json
{
  "unit_price": 1,
  "quantity": 50000,
  "accept": false
}
```

</details>

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/price/decline`

28 Dec: the manager or the MD (two-step sign-in) declines a price request. The AI tells the buyer at once, politely, and repeats our last valid offer. 422 `price_in_reason`: the reason may not name a price (use "Set another price").

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeclineIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `reason` | string | yes | min length 1; max length 1000 |

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/ask-manager`

27 Dec: the salesperson asks the manager for help on an open request (otherwise the manager hears of it after 2 working hours without an answer). The card stays open; either of them answers, revises or declines it. 409 `already_escalated`: the manager was told already.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `AskManagerIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `note` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "note": "<note>"
}
```

</details>

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/change-requests/{cr_id}/decline`

Decline the change request with a reason the buyer is told. 28 Dec: the enquiry says again what it said before the change, and a quotation prepared with it (`revision`) is stopped. 422 `price_request`: a price request has its own answer (`/price/decline`).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cr_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeclineIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `reason` | string | yes | min length 1; max length 1000 |

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `ChangeRequestOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "type": "<type>",
  "buyer_text": "<buyer_text>",
  "buyer_text_en": "<buyer_text_en>",
  "fields": [
    {}
  ],
  "ai_notes": "<ai_notes>",
  "status": "<status>",
  "assigned_to": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sla_due_at": "2026-12-15T09:00:00+04:00",
  "escalated_at": "2026-12-15T09:00:00+04:00",
  "resolved_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decline_reason": "<decline_reason>",
  "answer": "<answer>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "buyer_name": "<buyer_name>",
  "buyer_identified": false,
  "buyer_confirmed": false,
  "company_name": "<company_name>",
  "title": "",
  "assigned_to_name": "<assigned_to_name>",
  "deal_number": "<deal_number>",
  "waits_for": "team",
  "waits_since": "2026-12-15T09:00:00+04:00",
  "ask": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  },
  "chat_before": "<chat_before>",
  "ai_answer": "<ai_answer>",
  "asked_again": 0,
  "asked_again_at": "2026-12-15T09:00:00+04:00",
  "revision": {
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "quote_number": "<quote_number>",
    "kind": "<kind>",
    "status": "<status>",
    "approval_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "approval_kind": "<approval_kind>"
  },
  "actions": []
}
```

</details>

**Response 4XX:** `Problem`

---

### company details

#### `GET /v1/company`

The company details printed on quotes and summaries, and what staff have set.

**Who:** admin, md, manager

**Response 200:** `CompanyOut`

<details><summary>Example response 200</summary>

```json
{
  "saved": {},
  "printed": {},
  "has_logo": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/company`

Admin / MD / manager (MFA): change details; live on new quotes within 30 seconds. A change of bank details alerts the MD and the manager. 422 `invalid_company` lists the fields that are wrong (TRN 15 digits, IBAN checksum, SWIFT, email, phone, team mobile).

**Who:** admin, md, manager (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `kx__crm__api__company__CompanyIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string or null | no |  |
| `address` | string or null | no |  |
| `trn` | string or null | no |  |
| `phone` | string or null | no |  |
| `team_mobile` | string or null | no |  |
| `email` | string or null | no |  |
| `bank` | `BankIn` or null | no |  |

<details><summary>Example request</summary>

```json
{
  "name": "Aisha Khan",
  "address": "<address>",
  "trn": "<trn>",
  "phone": "+971500000001",
  "team_mobile": "<team_mobile>",
  "email": "qa.buyer@example.com",
  "bank": {
    "account_name": "<account_name>",
    "bank_name": "<bank_name>",
    "iban": "<iban>",
    "swift": "<swift>"
  }
}
```

</details>

**Response 200:** `CompanyOut`

<details><summary>Example response 200</summary>

```json
{
  "saved": {},
  "printed": {},
  "has_logo": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/company/logo`

Body: the PNG or JPEG file itself (`Content-Type: image/png` or `image/jpeg`), max 200 KB.

**Who:** admin, md, manager (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Response 200:** `CompanyOut`

<details><summary>Example response 200</summary>

```json
{
  "saved": {},
  "printed": {},
  "has_logo": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/company/logo`

Remove the logo from quotes.

**Who:** admin, md, manager (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Response 200:** `CompanyOut`

<details><summary>Example response 200</summary>

```json
{
  "saved": {},
  "printed": {},
  "has_logo": false
}
```

</details>

**Response 4XX:** `Problem`

---

### dashboards

#### `GET /v1/dashboards/salesperson`

§21 salesperson: my open deals by stage, items waiting for me, response times, sent and won.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `user_id` | query | string (uuid) or null | no |  |
| `period_from` | query | string (date) or null | no |  |
| `period_to` | query | string (date) or null | no |  |
| `compare` | query | `previous` or null | no |  |

**Response 200:** `SalespersonBoard`

<details><summary>Example response 200</summary>

```json
{
  "user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "name": "Aisha Khan",
  "open_deals_by_stage": {},
  "waiting_for_me": 1,
  "avg_response_minutes": 1,
  "quotes_sent": 1,
  "deals_won": 1,
  "previous": {
    "user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "open_deals_by_stage": {},
    "waiting_for_me": 1,
    "avg_response_minutes": 1,
    "quotes_sent": 1,
    "deals_won": 1,
    "previous": null
  }
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/dashboards/manager`

§21 manager: everyone's board, below-minimum requests, change requests by type, SLA breaches, price-list changes, plus opt-outs and the buyers' own reasons (§8.1).

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `period_from` | query | string (date) or null | no |  |
| `period_to` | query | string (date) or null | no |  |
| `compare` | query | `previous` or null | no |  |

**Response 200:** `ManagerBoard`

<details><summary>Example response 200</summary>

```json
{
  "period_from": "2026-12-15",
  "period_to": "2026-12-15",
  "salespeople": [
    {
      "user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "name": "Aisha Khan",
      "open_deals_by_stage": {},
      "waiting_for_me": 1,
      "avg_response_minutes": 1,
      "quotes_sent": 1,
      "deals_won": 1,
      "previous": null
    }
  ],
  "below_minimum_requests": 1,
  "change_requests_by_type": {},
  "sla_breaches": 1,
  "price_list_changes": 1,
  "opted_out": 1,
  "opt_out_reasons": {},
  "minimum_reach": {
    "deals_negotiated": 1,
    "deals_at_minimum": 1,
    "avg_rounds_to_minimum": 1,
    "avg_hours_to_minimum": 1
  },
  "previous": {
    "period_from": "2026-12-15",
    "period_to": "2026-12-15",
    "salespeople": [
      null
    ],
    "below_minimum_requests": 1,
    "change_requests_by_type": {},
    "sla_breaches": 1,
    "price_list_changes": 1,
    "opted_out": 1,
    "opt_out_reasons": {},
    "minimum_reach": null,
    "previous": null
  }
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/dashboards/md`

§21 MD: pipeline by stage, win rate, average discount from list, deals by country / category / channel, top buyers, takeover queue; BE-25 (19 Dec): won deals, best sellers, sales by hour / day / month, escalations and what the website chat brought. BE-10: `compare=previous` adds `previous`, the same board for the period of the same length just before.

**Who:** md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `period_from` | query | string (date) or null | no |  |
| `period_to` | query | string (date) or null | no |  |
| `compare` | query | `previous` or null | no |  |

**Response 200:** `MdBoard`

<details><summary>Example response 200</summary>

```json
{
  "period_from": "2026-12-15",
  "period_to": "2026-12-15",
  "pipeline_aed_by_stage": {},
  "win_rate": 1,
  "avg_discount_from_list": 1,
  "deals_by_country": {},
  "deals_by_category": {},
  "deals_by_channel": {},
  "top_buyers": [
    {}
  ],
  "takeover_queue": [
    "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
  ],
  "won_deals": 0,
  "best_sellers": [],
  "sales_by_hour": [],
  "sales_by_day": [],
  "sales_by_month": [],
  "escalated_count": 0,
  "website": {
    "website_deals": 1,
    "became_buyers": 1
  },
  "previous": {
    "period_from": "2026-12-15",
    "period_to": "2026-12-15",
    "pipeline_aed_by_stage": {},
    "win_rate": 1,
    "avg_discount_from_list": 1,
    "deals_by_country": {},
    "deals_by_category": {},
    "deals_by_channel": {},
    "top_buyers": [
      {}
    ],
    "takeover_queue": [
      "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
    ],
    "won_deals": 0,
    "best_sellers": [],
    "sales_by_hour": [],
    "sales_by_day": [],
    "sales_by_month": [],
    "escalated_count": 0,
    "website": null,
    "previous": null
  }
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/exports/{entity}`

§20.12: a list as CSV or XLSX (a salesperson exports only their own deals and orders; Admin / IT only the product list, L4: §3 gives it users, settings and the catalogue, not customer data).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `entity` | path | `deals` \| `contacts` \| `companies` \| `orders` \| `products` | yes |  |
| `format` | query | `csv` \| `xlsx` | no | default `"csv"` |

**Response 200:** (no body)
**Response 4XX:** `Problem`

---

### deals

#### `GET /v1/deals`

§20.3 deals board: by stage, with filters for salesperson, country, product and value (the current quote's total in AED). §7A.3 team board: `unassigned=true`, `escalated=true`. A salesperson sees only their own (and covered) deals (§3). #367: a chat where nobody named a product yet is not listed (`visits=true` lists only those; a search with `q` finds them).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `stage` | query | `DealStage` or null | no |  |
| `owner_user_id` | query | string (uuid) or null | no |  |
| `contact_id` | query | string (uuid) or null | no |  |
| `company_id` | query | string (uuid) or null | no |  |
| `country` | query | string or null | no |  |
| `product_id` | query | string (uuid) or null | no |  |
| `sku` | query | string or null | no |  |
| `min_value_aed` | query | number or string or null | no |  |
| `max_value_aed` | query | number or string or null | no |  |
| `opted_out` | query | boolean or null | no |  |
| `unassigned` | query | boolean or null | no |  |
| `escalated` | query | boolean or null | no |  |
| `q` | query | string or null | no |  |
| `visits` | query | boolean | no | default `false` |
| `cursor` | query | string or null | no |  |
| `limit` | query | integer | no | ≥ 1; ≤ 100; default `50` |

**Response 200:** `Page_DealSummary_`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "number": "<number>",
      "stage": "NEW",
      "ai_enabled": false,
      "ai_paused_reason": "<ai_paused_reason>",
      "currency": "AED",
      "concessions_used": 1,
      "next_action_at": "2026-12-15T09:00:00+04:00",
      "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "opted_out_at": "2026-12-15T09:00:00+04:00",
      "version": 1,
      "updated_at": "2026-12-15T09:00:00+04:00",
      "created_at": "2026-12-15T09:00:00+04:00",
      "quotation_in_progress": false,
      "manager_approval": "waiting",
      "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "buyer_name": "<buyer_name>",
      "buyer_confirmed": false,
      "buyer_identified": false,
      "same_as": null,
      "products": [
        "<products>"
      ],
      "company_name": "<company_name>",
      "value": "<value>",
      "value_currency": "AED",
      "last_message": "<last_message>",
      "last_message_at": "2026-12-15T09:00:00+04:00",
      "messages": 1
    }
  ],
  "next_cursor": "<next_cursor>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals`

#103: a salesperson (or the manager / MD) enters a deal by hand: a product description and a phone or email are enough. It is QUALIFIED at once (basic: the salesperson prices it; full: the automatic quotation) and belongs to the salesperson who made it (the manager's goes to the usual assignment).

**Who:** sales, manager, admin, md

**Request body** (`application/json`): `ManualDealIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `product_text` | string | yes | min length 1; max length 500 |
| `phone` | string or null | no |  |
| `email` | string or null | no |  |
| `name` | string or null | no |  |
| `company` | string or null | no |  |
| `product_sku` | string or null | no | the catalogue code, if known |
| `quantity` | number or string or null | no |  |
| `unit` | string or null | no | what `quantity` counts: `pcs`, `units` (the item's packing) or `kg`; left out, it is read as the item's units (#362) |
| `delivery_country` | string or null | no |  |
| `delivery_city` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "product_text": "<product_text>",
  "phone": "+971500000001",
  "email": "qa.buyer@example.com",
  "name": "Aisha Khan",
  "company": "Gulf Kitchens LLC",
  "product_sku": "<product_sku>",
  "quantity": 50000,
  "unit": "<unit>",
  "delivery_country": "AE",
  "delivery_city": "<delivery_city>"
}
```

</details>

**Response 201:** `DealDetail`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deals/buyers`

#180 (16 Dec): the board by buyer: one card per buyer (name, company, phone, email, the ✓✓ once they confirmed their details, #179) holding their deals, one per product (#115), each with its stage. A website visitor not identified yet has `identified` false ("Website visitor (not identified)"); once identified, the deal moves under the buyer's card. 28 Dec: so does the enquiry of a visitor who typed a saved buyer's phone or email, with `same_as` on it. The same filters as the deals board; `limit` counts cards, newest activity first. A salesperson sees only the buyers of their own deals (§3).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `stage` | query | `DealStage` or null | no |  |
| `owner_user_id` | query | string (uuid) or null | no |  |
| `contact_id` | query | string (uuid) or null | no |  |
| `company_id` | query | string (uuid) or null | no |  |
| `country` | query | string or null | no |  |
| `product_id` | query | string (uuid) or null | no |  |
| `sku` | query | string or null | no |  |
| `min_value_aed` | query | number or string or null | no |  |
| `max_value_aed` | query | number or string or null | no |  |
| `opted_out` | query | boolean or null | no |  |
| `unassigned` | query | boolean or null | no |  |
| `escalated` | query | boolean or null | no |  |
| `q` | query | string or null | no |  |
| `visits` | query | boolean | no | default `false` |
| `cursor` | query | string or null | no |  |
| `limit` | query | integer | no | ≥ 1; ≤ 100; default `50` |

**Response 200:** `Page_BuyerCard_`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "name": "Aisha Khan",
      "company": null,
      "phone": "+971500000001",
      "email": "qa.buyer@example.com",
      "confirmed": false,
      "identified": false,
      "last_activity_at": "2026-12-15T09:00:00+04:00",
      "deals": [
        null
      ]
    }
  ],
  "next_cursor": "<next_cursor>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deals/{deal_id}`

§20.4 deal page: buyer, company, requirement, stage, AI state, AI summary (§7A.2), opt-out.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deals/{deal_id}/timeline`

§20.4 full timeline: every message, call transcript, stage change and AI action (newest first).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |
| `cursor` | query | string or null | no |  |
| `limit` | query | integer | no | ≥ 1; ≤ 100; default `50` |

**Response 200:** `Page_TimelineOut_`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "id": 1,
      "kind": "<kind>",
      "channel": "<channel>",
      "direction": "<direction>",
      "summary": "<summary>",
      "summary_en": "<summary_en>",
      "actor_type": "<actor_type>",
      "actor_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "at": "2026-12-15T09:00:00+04:00",
      "ref_type": "<ref_type>",
      "ref_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "actor_name": "<actor_name>"
    }
  ],
  "next_cursor": "<next_cursor>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/notes`

BE-29 (19 Dec): an internal note on the deal (the salesperson on their own deals, the manager, the MD): a timeline line of kind `note` with its author and time. Never sent to the buyer, never given to the AI (the AI does not read the timeline) and never translated. 422 `empty_note` for blank text.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `NoteIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `text` | string | yes | min length 1; max length 4000 |

<details><summary>Example request</summary>

```json
{
  "text": "Do you have 8325 containers with lids? I need 20,000 a month in Dubai."
}
```

</details>

**Response 201:** `TimelineOut`

<details><summary>Example response 201</summary>

```json
{
  "id": 1,
  "kind": "<kind>",
  "channel": "<channel>",
  "direction": "<direction>",
  "summary": "<summary>",
  "summary_en": "<summary_en>",
  "actor_type": "<actor_type>",
  "actor_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "at": "2026-12-15T09:00:00+04:00",
  "ref_type": "<ref_type>",
  "ref_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "actor_name": "<actor_name>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deals/{deal_id}/quotes`

§20.4 quote versions, newest first (the screen compares two side by side). #218 (16 Dec): each with its lines, its newest approval (who decided, when, the note) and when and where it was sent.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 200:** list of `QuoteVersionOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "quote_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "kind": "<kind>",
    "status": "<status>",
    "currency": "AED",
    "subtotal": "<subtotal>",
    "vat_rate": "<vat_rate>",
    "vat_amount": "<vat_amount>",
    "total": "<total>",
    "total_aed": "<total_aed>",
    "incoterm": "<incoterm>",
    "validity_days": 1,
    "valid_until": "2026-12-15",
    "clauses": [
      "<clauses>"
    ],
    "approver_summary": "<approver_summary>",
    "delivery_time_text": "<delivery_time_text>",
    "delivery_place": "<delivery_place>",
    "delivery_requested_date": "2026-12-15",
    "delivery_from_buyer": false,
    "payment_terms_text": "<payment_terms_text>",
    "fx_rate": "<fx_rate>",
    "fx_rate_date": "2026-12-15",
    "cover_note": "<cover_note>",
    "change_summary": "<change_summary>",
    "pdf_s3_key": "<pdf_s3_key>",
    "created_at": "2026-12-15T09:00:00+04:00",
    "lines": [],
    "approval": {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "kind": "<kind>",
      "status": "<status>",
      "reason": null,
      "required_role": "<required_role>",
      "assigned_user_id": null,
      "assigned_user_name": null,
      "submitted_at": "2026-12-15T09:00:00+04:00",
      "deadline_at": "2026-12-15T09:00:00+04:00",
      "decided_by": null,
      "decided_by_name": null,
      "decided_at": null,
      "decision_note": null
    },
    "sent_at": "2026-12-15T09:00:00+04:00",
    "sent_channels": [],
    "buyer_confirmed_at": "2026-12-15T09:00:00+04:00",
    "steps": [],
    "manager_step": {
      "state": "waiting",
      "made": "manual",
      "reason": null,
      "reason_text": null,
      "manager_id": null,
      "manager_name": "<manager_name>",
      "manager_role": "<manager_role>",
      "asked_by": null,
      "asked_by_name": null,
      "at": "2026-12-15T09:00:00+04:00",
      "due_at": null,
      "note": null
    },
    "unchanged": false,
    "delivery_warning": "<delivery_warning>"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/quotes`

Ask the backend to build the quote from the price list (§11.1). The AI never prices; staff approve before anything is sent. #206 (16 Dec): when it cannot be priced the 422 names the line and the cause (`reason`: line_not_matched, line_no_quantity, priced_by_hand, price_missing, below_moq, outside_tiers; `requirement_id`, `sku`), the salesperson can quote it by hand (POST /v1/deals/{id}/quotes/manual), and the manager and the MD are warned when the catalogue needs updating (no price, or no tier for the quantity).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 201:** `QuoteVersionOut`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "version_no": 1,
  "kind": "<kind>",
  "status": "<status>",
  "currency": "AED",
  "subtotal": "<subtotal>",
  "vat_rate": "<vat_rate>",
  "vat_amount": "<vat_amount>",
  "total": "<total>",
  "total_aed": "<total_aed>",
  "incoterm": "<incoterm>",
  "validity_days": 1,
  "valid_until": "2026-12-15",
  "clauses": [
    "<clauses>"
  ],
  "approver_summary": "<approver_summary>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "delivery_requested_date": "2026-12-15",
  "delivery_from_buyer": false,
  "payment_terms_text": "<payment_terms_text>",
  "fx_rate": "<fx_rate>",
  "fx_rate_date": "2026-12-15",
  "cover_note": "<cover_note>",
  "change_summary": "<change_summary>",
  "pdf_s3_key": "<pdf_s3_key>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "lines": [],
  "approval": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "kind": "<kind>",
    "status": "<status>",
    "reason": "below_minimum",
    "required_role": "<required_role>",
    "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "assigned_user_name": "<assigned_user_name>",
    "submitted_at": "2026-12-15T09:00:00+04:00",
    "deadline_at": "2026-12-15T09:00:00+04:00",
    "decided_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "decided_by_name": "<decided_by_name>",
    "decided_at": "2026-12-15T09:00:00+04:00",
    "decision_note": "<decision_note>"
  },
  "sent_at": "2026-12-15T09:00:00+04:00",
  "sent_channels": [],
  "buyer_confirmed_at": "2026-12-15T09:00:00+04:00",
  "steps": [],
  "manager_step": {
    "state": "waiting",
    "made": "manual",
    "reason": "below_minimum",
    "reason_text": "<reason_text>",
    "manager_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "manager_name": "<manager_name>",
    "manager_role": "<manager_role>",
    "asked_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "asked_by_name": "<asked_by_name>",
    "at": "2026-12-15T09:00:00+04:00",
    "due_at": "2026-12-15T09:00:00+04:00",
    "note": "<note>"
  },
  "unchanged": false,
  "delivery_warning": "<delivery_warning>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/stage`

Move the deal to another stage (rules in §5). A stage needs what it stands for, whoever moves it (WP-E28): QUALIFIED the product and one channel (422 `needs_qualified` with `fields`), QUOTATION a drafted quote (`needs_quote_waiting`), NEGOTIATION a quote sent to the buyer (`needs_quote_issued`), READY_TO_CLOSE the final quote approved and sent (`needs_final_quote`); LOST needs a reason. WON has its own action (`POST /won`, with any advance, #193): here 422 `own_action`. The deal page lists the moves that will work in `next_stages`. `expected_version` guards against overwriting a newer change (409).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `StageMoveIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `to` | `DealStage` | yes |  |
| `expected_version` | integer | yes |  |
| `reason` | string or null | no |  |
| `lost_reason` | `price_too_high` \| `delivery_not_suitable` \| `bought_competitor` \| `product_unavailable` \| `no_response_postponed` \| `budget` \| `duplicate` \| `other` \| `opted_out` or null | no |  |
| `lost_note` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "to": "NEW",
  "expected_version": 1,
  "reason": "<reason>",
  "lost_reason": "price_too_high",
  "lost_note": "<lost_note>"
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/requirements`

4 Dec (CRUD): staff add a product line to a deal (a product and its details). Staff may keep several products on one deal (the one-deal-per-product rule is the AI's). `product_sku` is a catalogue item code (or a website product id / reference); with `unit` "units" the quantity is in the item's unit.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `RequirementIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `product_sku` | string or null | no |  |
| `product_text` | string or null | no |  |
| `quantity` | number or string or null | no |  |
| `unit` | string or null | no |  |
| `units` | number or string or null | no |  |
| `application` | string or null | no |  |
| `delivery_country` | string or null | no |  |
| `delivery_city` | string or null | no |  |
| `needed_by` | string (date) or null | no |  |
| `delivery_terms` | `collect` \| `deliver` or null | no |  |
| `units_per_carton` | integer or null | no |  |

<details><summary>Example request</summary>

```json
{
  "product_sku": "<product_sku>",
  "product_text": "<product_text>",
  "quantity": 50000,
  "unit": "<unit>",
  "units": 1,
  "application": "<application>",
  "delivery_country": "AE",
  "delivery_city": "<delivery_city>",
  "needed_by": "2026-12-15",
  "delivery_terms": "collect",
  "units_per_carton": 1
}
```

</details>

**Response 201:** `DealDetail`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/deals/{deal_id}/requirements/{requirement_id}`

4 Dec (CRUD; the owner's "no such product in the catalogue" at approval): staff correct a line, including picking its exact catalogue item when the AI only knew the website product (422 `line_not_matched` on a quote lists the candidates). Only the fields sent change; the description, the use, the country, the city and the date sent as null are taken off the line (29 Dec). #368 (26 Dec): a quotation that still waits for approval follows the change (new figures, a fresh approval).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |
| `requirement_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `RequirementIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `product_sku` | string or null | no |  |
| `product_text` | string or null | no |  |
| `quantity` | number or string or null | no |  |
| `unit` | string or null | no |  |
| `units` | number or string or null | no |  |
| `application` | string or null | no |  |
| `delivery_country` | string or null | no |  |
| `delivery_city` | string or null | no |  |
| `needed_by` | string (date) or null | no |  |
| `delivery_terms` | `collect` \| `deliver` or null | no |  |
| `units_per_carton` | integer or null | no |  |

<details><summary>Example request</summary>

```json
{
  "product_sku": "<product_sku>",
  "product_text": "<product_text>",
  "quantity": 50000,
  "unit": "<unit>",
  "units": 1,
  "application": "<application>",
  "delivery_country": "AE",
  "delivery_city": "<delivery_city>",
  "needed_by": "2026-12-15",
  "delivery_terms": "collect",
  "units_per_carton": 1
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/quotes/revise`

§11.3 Edit then approve: a new version; below the minimum goes to the manager first (D3). 28 Dec: send `base_version_id` (the version the form shows) and every line's quantity and price as shown. `manager_step` in the answer says when the manager approves it first, and why. `unchanged`: the quotation that waits says exactly this already, nothing new was made. 409 `old_version`: another version was made since. 422 `no_changes`: nothing is different from what the buyer has, or from what was sent back (a `note` sends that again). 422 `delivery_time_no_date`.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `QuoteEditsIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `lines` | list of `LineEditIn` | no | default `[]` |
| `base_version_id` | string (uuid) or null | no | The newest version when the form was opened. 409 `old_version` when another one was made since (28 Dec) |
| `order_key` | string or null | no | The `order_key` the form was opened with. 409 `old_version` when the buyer or a colleague changed the order since (29 Dec) |
| `delivery_time_text` | string or null | no | A date or a number of days (28 Dec), else 422 `delivery_time_no_date` |
| `delivery_place` | string or null | no |  |
| `incoterm` | `EXW` \| `FCA` \| `FOB` \| `CFR` \| `CIF` \| `CPT` \| `CIP` \| `DAP` \| `DDP` or null | no |  |
| `payment_terms_text` | string or null | no | Refused in v1 (#7): 422 `no_payment_terms_v1` if not empty |
| `note` | string or null | no |  |
| `buyer_note` | string or null | no | What changed, for the buyer: "Updated: delivery in 5 working days". Left out keeps the note of a version that still waits; an empty one takes it away |
| `cover_note` | string or null | no |  |
| `currency` | string or null | no |  |
| `freight` | number or string or null | no |  |
| `freight_description` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "lines": [],
  "base_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "order_key": "<order_key>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "incoterm": "EXW",
  "payment_terms_text": "<payment_terms_text>",
  "note": "<note>",
  "buyer_note": "<buyer_note>",
  "cover_note": "<cover_note>",
  "currency": "AED",
  "freight": 1,
  "freight_description": "<freight_description>"
}
```

</details>

**Response 201:** `QuoteVersionOut`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "version_no": 1,
  "kind": "<kind>",
  "status": "<status>",
  "currency": "AED",
  "subtotal": "<subtotal>",
  "vat_rate": "<vat_rate>",
  "vat_amount": "<vat_amount>",
  "total": "<total>",
  "total_aed": "<total_aed>",
  "incoterm": "<incoterm>",
  "validity_days": 1,
  "valid_until": "2026-12-15",
  "clauses": [
    "<clauses>"
  ],
  "approver_summary": "<approver_summary>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "delivery_requested_date": "2026-12-15",
  "delivery_from_buyer": false,
  "payment_terms_text": "<payment_terms_text>",
  "fx_rate": "<fx_rate>",
  "fx_rate_date": "2026-12-15",
  "cover_note": "<cover_note>",
  "change_summary": "<change_summary>",
  "pdf_s3_key": "<pdf_s3_key>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "lines": [],
  "approval": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "kind": "<kind>",
    "status": "<status>",
    "reason": "below_minimum",
    "required_role": "<required_role>",
    "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "assigned_user_name": "<assigned_user_name>",
    "submitted_at": "2026-12-15T09:00:00+04:00",
    "deadline_at": "2026-12-15T09:00:00+04:00",
    "decided_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "decided_by_name": "<decided_by_name>",
    "decided_at": "2026-12-15T09:00:00+04:00",
    "decision_note": "<decision_note>"
  },
  "sent_at": "2026-12-15T09:00:00+04:00",
  "sent_channels": [],
  "buyer_confirmed_at": "2026-12-15T09:00:00+04:00",
  "steps": [],
  "manager_step": {
    "state": "waiting",
    "made": "manual",
    "reason": "below_minimum",
    "reason_text": "<reason_text>",
    "manager_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "manager_name": "<manager_name>",
    "manager_role": "<manager_role>",
    "asked_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "asked_by_name": "<asked_by_name>",
    "at": "2026-12-15T09:00:00+04:00",
    "due_at": "2026-12-15T09:00:00+04:00",
    "note": "<note>"
  },
  "unchanged": false,
  "delivery_warning": "<delivery_warning>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/quotes/revise/check`

28 Dec: what this revision would say, by the same code that makes it: a line with another quantity and no price gets the price our list has for it, so the form shows the price that will be saved; and whether the manager has to approve it first, and why. Nothing is saved; the same refusals.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `QuoteEditsIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `lines` | list of `LineEditIn` | no | default `[]` |
| `base_version_id` | string (uuid) or null | no | The newest version when the form was opened. 409 `old_version` when another one was made since (28 Dec) |
| `order_key` | string or null | no | The `order_key` the form was opened with. 409 `old_version` when the buyer or a colleague changed the order since (29 Dec) |
| `delivery_time_text` | string or null | no | A date or a number of days (28 Dec), else 422 `delivery_time_no_date` |
| `delivery_place` | string or null | no |  |
| `incoterm` | `EXW` \| `FCA` \| `FOB` \| `CFR` \| `CIF` \| `CPT` \| `CIP` \| `DAP` \| `DDP` or null | no |  |
| `payment_terms_text` | string or null | no | Refused in v1 (#7): 422 `no_payment_terms_v1` if not empty |
| `note` | string or null | no |  |
| `buyer_note` | string or null | no | What changed, for the buyer: "Updated: delivery in 5 working days". Left out keeps the note of a version that still waits; an empty one takes it away |
| `cover_note` | string or null | no |  |
| `currency` | string or null | no |  |
| `freight` | number or string or null | no |  |
| `freight_description` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "lines": [],
  "base_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "order_key": "<order_key>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "incoterm": "EXW",
  "payment_terms_text": "<payment_terms_text>",
  "note": "<note>",
  "buyer_note": "<buyer_note>",
  "cover_note": "<cover_note>",
  "currency": "AED",
  "freight": 1,
  "freight_description": "<freight_description>"
}
```

</details>

**Response 200:** `QuoteCheckOut`

<details><summary>Example response 200</summary>

```json
{
  "lines": [
    {
      "line_no": 1,
      "description": "<description>",
      "quantity": "<quantity>",
      "unit": "<unit>",
      "pieces_per_unit": 1,
      "unit_price": "<unit_price>",
      "line_total": "<line_total>",
      "line_type": "product",
      "reason": "below_minimum"
    }
  ],
  "currency": "AED",
  "subtotal": "<subtotal>",
  "vat_rate": "<vat_rate>",
  "vat_amount": "<vat_amount>",
  "total": "<total>",
  "needs_manager": false,
  "reason": "below_minimum",
  "reason_text": "<reason_text>",
  "manager_name": "<manager_name>",
  "unchanged": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deals/{deal_id}/quotes/form`

28 Dec: what the Revise, the Manual quote and the Special price form start with: the order as it is discussed now (quantity, our price for it, the date, the place) beside the newest quotation, the price the buyer asked, and who a waiting quotation waits for. 29 Dec: send `order_key` back with the form. `final=true`: what "Make final quote" would say, from the quotation the buyer has.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |
| `final` | query | boolean | no | default `false` |

**Response 200:** `QuoteFormOut`

<details><summary>Example response 200</summary>

```json
{
  "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "order_key": "<order_key>",
  "version_no": 1,
  "status": "<status>",
  "waits_for": "<waits_for>",
  "waits_for_role": "<waits_for_role>",
  "currency": "AED",
  "asked_currency": "AED",
  "lines": [
    {
      "line_no": 1,
      "requirement_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "description": "<description>",
      "unit": "<unit>",
      "pieces_per_unit": 1,
      "quantity": "<quantity>",
      "unit_price": "<unit_price>",
      "quoted_quantity": "<quoted_quantity>",
      "quoted_price": "<quoted_price>",
      "asked_price": "<asked_price>",
      "why": "<why>",
      "replaces": "<replaces>"
    }
  ],
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "incoterm": "<incoterm>",
  "freight": "<freight>",
  "freight_description": "<freight_description>",
  "cover_note": "<cover_note>",
  "buyer_note": "<buyer_note>",
  "delivery_warning": "<delivery_warning>",
  "delivery": "collect",
  "place": "<place>",
  "check_delivery": false,
  "price_talk": {
    "currency": "AED",
    "product": "<product>",
    "unit": "pcs",
    "pieces_per_unit": 1,
    "unit_price": "<unit_price>",
    "quantity": "<quantity>",
    "quoted_price": "<quoted_price>",
    "quoted_quantity": "<quoted_quantity>",
    "offer_price": "<offer_price>",
    "offer_quantity": "<offer_quantity>"
  }
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/ai`

D65 (#113): pausing the AI is a takeover of every buyer channel (never the website chat); resuming hands every channel back and closes a review request. The salesperson, manager or MD.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `AiToggleIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `enabled` | boolean | yes |  |
| `reason` | `human_takeover` \| `md_takeover` \| `opt_out` \| `exception` | no | default `"human_takeover"` |

<details><summary>Example request</summary>

```json
{
  "enabled": false,
  "reason": "human_takeover"
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/channels/takeover`

D65 (#113 rule 3): take one channel over or all (`channels` None). The AI is quiet there only; on the buyer's other channels it answers as usual. 422 for the website chat (it is never taken over).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `TakeoverIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `channels` | list of `whatsapp` \| `email` \| `phone` \| `telegram` or null | no | None = every buyer channel |

<details><summary>Example request</summary>

```json
{
  "channels": [
    "whatsapp"
  ]
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/channels/release`

D65 (#113 rule 6): the deal's salesperson, the manager or the MD resumes the AI on these channels (all when None); the follow-ups start again once no channel is taken over. 422 after an opt-out.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `TakeoverIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `channels` | list of `whatsapp` \| `email` \| `phone` \| `telegram` or null | no | None = every buyer channel |

<details><summary>Example request</summary>

```json
{
  "channels": [
    "whatsapp"
  ]
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/followups/pause`

D63 (#98): the salesperson, manager or MD stops the AI's follow-ups on this deal (every queued one is cancelled). Idempotent. Only "Resume follow-ups" starts them again.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/followups/resume`

D63: clears the pause and starts a new day 2/5/10/17/24 sequence from now for the sent quote (also after the buyer's one fresh sequence was used up). 422 when no sent quote waits for the buyer or the buyer opted out.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/deals/{deal_id}/quote-refresh`

D64 (#100): "keep refreshing this quote". Off (default): one re-quote on expiry per deal. On: every expiry with changed catalogue prices drafts a re-quote again. Manager or MD.

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `QuoteRefreshIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `enabled` | boolean | yes |  |

<details><summary>Example request</summary>

```json
{
  "enabled": false
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/offer/decline`

#101 (2 Dec): only the manager or the MD declines a special price (MFA). 28 Dec: the AI tells the buyer at once, politely, with our last valid offer. 422 `price_in_reason`: the reason may not name a price. The same as `POST /change-requests/{id}/price/decline`.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `SpecialPriceDeclineIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `note` | string | yes | min length 1; max length 1000 |

<details><summary>Example request</summary>

```json
{
  "note": "<note>"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/final-quote`

#138 (CRM-09, decided 3 Dec): the worst case only. The buyer agreed where the AI could not make the final quote (on the phone, a taken-over channel, an unverified e-mail, the AI holding or handed over): the deal's salesperson, the manager or the MD makes it with the AI's own step, at the sent quote's current offer, so the final version and Approval 2 (MFA) are the same. Only after the latest version was sent, in QUOTATION or NEGOTIATION (else 422 `stage` / `quote_not_sent`). Idempotent: a final version waiting for Approval 2 is returned, never a second one. Admin / IT: 403.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `FinalQuoteIn` or null

<details><summary>Example request</summary>

```json
{
  "note": "<note>"
}
```

</details>

**Response 200:** `QuoteVersionOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "version_no": 1,
  "kind": "<kind>",
  "status": "<status>",
  "currency": "AED",
  "subtotal": "<subtotal>",
  "vat_rate": "<vat_rate>",
  "vat_amount": "<vat_amount>",
  "total": "<total>",
  "total_aed": "<total_aed>",
  "incoterm": "<incoterm>",
  "validity_days": 1,
  "valid_until": "2026-12-15",
  "clauses": [
    "<clauses>"
  ],
  "approver_summary": "<approver_summary>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "delivery_requested_date": "2026-12-15",
  "delivery_from_buyer": false,
  "payment_terms_text": "<payment_terms_text>",
  "fx_rate": "<fx_rate>",
  "fx_rate_date": "2026-12-15",
  "cover_note": "<cover_note>",
  "change_summary": "<change_summary>",
  "pdf_s3_key": "<pdf_s3_key>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "lines": [],
  "approval": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "kind": "<kind>",
    "status": "<status>",
    "reason": "below_minimum",
    "required_role": "<required_role>",
    "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "assigned_user_name": "<assigned_user_name>",
    "submitted_at": "2026-12-15T09:00:00+04:00",
    "deadline_at": "2026-12-15T09:00:00+04:00",
    "decided_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "decided_by_name": "<decided_by_name>",
    "decided_at": "2026-12-15T09:00:00+04:00",
    "decision_note": "<decision_note>"
  },
  "sent_at": "2026-12-15T09:00:00+04:00",
  "sent_channels": [],
  "buyer_confirmed_at": "2026-12-15T09:00:00+04:00",
  "steps": [],
  "manager_step": {
    "state": "waiting",
    "made": "manual",
    "reason": "below_minimum",
    "reason_text": "<reason_text>",
    "manager_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "manager_name": "<manager_name>",
    "manager_role": "<manager_role>",
    "asked_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "asked_by_name": "<asked_by_name>",
    "at": "2026-12-15T09:00:00+04:00",
    "due_at": "2026-12-15T09:00:00+04:00",
    "note": "<note>"
  },
  "unchanged": false,
  "delivery_warning": "<delivery_warning>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/offer`

§12, manager or MD (MFA): set an approved special price (may be below the range, D3), for `quantity` when it is not the one discussed; the AI tells the buyer at once (`resume_ai`). It answers an open price request, like `POST /change-requests/{id}/price`.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ManagerOfferIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `unit_price` | number or string | yes |  |
| `quantity` | number or string or null | no |  |
| `resume_ai` | boolean | no | default `true` |

<details><summary>Example request</summary>

```json
{
  "unit_price": 1,
  "quantity": 50000,
  "resume_ai": true
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/reopen`

§7A.1 / D24: the manager (or MD) reopens a LOST deal to the stage it was lost from; the AI stays paused until a person resumes it.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ReopenIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `reason` | string | yes | min length 1; max length 500 |

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/personal-contact-shared`

§14 practical notes: record that the salesperson shared a personal contact with the buyer.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/messages`

§14 / D21: reply to the buyer on the same channel and company number, signed with the salesperson's name. Goes through the outbound gate (consent, opt-out, 24-hour rule); a price that is not in an approved quote is refused (422 `unapproved_price`). WhatsApp after 24 h of buyer silence answers 422 `window_closed`: send again with `reopen_template=true`. The AI stops replying.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `StaffMessageIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `text` | string | no | max length 4000; default `""` |
| `client_key` | string | yes | min length 8; max length 80 |
| `channel` | `whatsapp` \| `email` \| `telegram` or null | no |  |
| `reopen_template` | boolean | no | default `false` |

<details><summary>Example request</summary>

```json
{
  "text": "",
  "client_key": "<client_key>",
  "channel": "whatsapp",
  "reopen_template": false
}
```

</details>

**Response 202:** `StaffMessageOut`

<details><summary>Example response 202</summary>

```json
{
  "message_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deals/{deal_id}/winback`

#232 (16 Dec): the newest win-back message of a LOST deal (the inbox item `winback` opens it): the AI's draft to check, or what was sent or skipped. 404 when the deal never had one.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 200:** `WinbackOut`

<details><summary>Example response 200</summary>

```json
{
  "task_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "status": "drafting",
  "channel": "whatsapp",
  "draft": "<draft>",
  "sent": "<sent>",
  "lost_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/winback`

#232: the salesperson sends the win-back message (the AI's draft, or `text` when edited) or skips it. It goes through the outbound gate like a follow-up (contact hours, the weekly cap, the marketing switch), on WhatsApp outside the 24-hour window as the approved win-back template. Refused: 422 `unapproved_price` (any amount or percentage), `opt_out`, `empty`, `drafting` (the AI is still writing and no `text` was given), `template` (the window is closed and the template is not approved yet), `no_address`; 404 when no win-back message waits. Who may write to the buyer: the deal's salesperson, the manager, the MD.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `WinbackIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `action` | `send` \| `skip` | yes |  |
| `text` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "action": "send",
  "text": "Do you have 8325 containers with lids? I need 20,000 a month in Dubai."
}
```

</details>

**Response 200:** `WinbackOut`

<details><summary>Example response 200</summary>

```json
{
  "task_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "status": "drafting",
  "channel": "whatsapp",
  "draft": "<draft>",
  "sent": "<sent>",
  "lost_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/call`

§14: click-to-call through the company number. The salesperson's phone rings first, then the buyer; logged on the deal. Refused (422 `opt_out`) when the buyer asked not to be called.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `CallIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `client_key` | string | yes | min length 8; max length 80 |

<details><summary>Example request</summary>

```json
{
  "client_key": "<client_key>"
}
```

</details>

**Response 202:** `CallOut`

<details><summary>Example response 202</summary>

```json
{
  "call_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/opt-out`

§8.1 step 4: the salesperson records a stop (and the buyer's own reason, if given) after a conversation the buyer started. Same effect as a STOP: suppression list, queued follow-ups cancelled, Opted out badge, LOST proposed. Add only; a stop is never removed here.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `OptOutIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `scope` | `all` \| `whatsapp` \| `email` \| `phone` \| `telegram` | no | default `"all"` |
| `words` | string | yes | what the buyer said, as close as possible min length 1; max length 2000 |
| `reason` | string or null | no | only a reason the buyer gave |

<details><summary>Example request</summary>

```json
{
  "scope": "all",
  "words": "<words>",
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/buyer/erase`

#124 (2 Dec): "Delete this buyer's data" (manager or MD, MFA). Every channel is stopped first, then the person's details and messages are removed from the CRM, automation and the AI's records (CONTACT_ANONYMISED); only the hashed stop stays, so they are never contacted again. #132 (decided 3 Dec): their files go too (sent quote and summary PDFs, payment proofs; payment references and notes cleared); deals, quotes and orders keep only their numbers and amounts, with no personal data.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `EraseIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `words` | string | yes | min length 1; max length 2000 |

<details><summary>Example request</summary>

```json
{
  "words": "<words>"
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/payments`

§15.1 / D20: the salesperson (human, MFA) confirms a payment; every detail is optional. #321 / #193 (16 Dec): in READY_TO_CLOSE or on a WON deal (a later balance); the stage does not move.

**Who:** sales, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `PaymentIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `amount` | number or string or null | no |  |
| `currency` | string or null | no |  |
| `method` | string or null | no |  |
| `reference` | string or null | no |  |
| `paid_on` | string (date) or null | no |  |
| `note` | string or null | no |  |
| `proof_s3_key` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "amount": 1,
  "currency": "AED",
  "method": "<method>",
  "reference": "<reference>",
  "paid_on": "2026-12-15",
  "note": "<note>",
  "proof_s3_key": "<proof_s3_key>"
}
```

</details>

**Response 201:** `PaymentOut`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "amount": "<amount>",
  "currency": "AED",
  "method": "<method>",
  "reference": "<reference>",
  "paid_on": "2026-12-15"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/won`

§15.2: WON (mandatory) with an optional expected re-order date; the order record is created. #321 / #193 (16 Dec): straight from READY_TO_CLOSE; the advance, when given, is recorded first.

**Who:** sales, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `WonIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `expected_reorder_date` | string (date) or null | no |  |
| `advance` | `PaymentIn` or null | no |  |

<details><summary>Example request</summary>

```json
{
  "expected_reorder_date": "2026-12-15",
  "advance": {
    "amount": 1,
    "currency": "AED",
    "method": "<method>",
    "reference": "<reference>",
    "paid_on": "2026-12-15",
    "note": "<note>",
    "proof_s3_key": "<proof_s3_key>"
  }
}
```

</details>

**Response 201:** `OrderOut`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "status": "<status>",
  "final_quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "expected_reorder_date": "2026-12-15"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/deals/orders/{order_id}`

§15.3 order tracking: in production -> ready -> shipped -> delivered (the buyer is told if configured). §3 / §5 step 14: the deal's salesperson (or the colleague covering them) updates it, as do the manager and the MD; cancelling an order is not in the SRS's salesperson list, so it stays with the manager / MD.

**Who:** sales, manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `order_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `OrderStatusIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `status` | `ready` \| `shipped` \| `delivered` \| `cancelled` | yes |  |
| `on_date` | string (date) or null | no |  |
| `tracking_ref` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "status": "ready",
  "on_date": "2026-12-15",
  "tracking_ref": "<tracking_ref>"
}
```

</details>

**Response 200:** `OrderOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "status": "<status>",
  "final_quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "expected_reorder_date": "2026-12-15"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/reassign`

§9.4: the manager or MD reassigns; both salespersons are notified, pending items follow.

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ReassignIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `user_id` | string (uuid) | yes |  |

<details><summary>Example request</summary>

```json
{
  "user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
}
```

</details>

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/takeover`

§3: the MD (or, #168 16 Dec, the manager) takes the deal over; the salesperson is read-only until hand-back.

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/handback`

End an MD or manager takeover: the salesperson can edit and approve again (§3). The person who took it over hands it back, or the MD.

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Response 200:** `DealDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "number": "<number>",
  "stage": "NEW",
  "ai_enabled": false,
  "ai_paused_reason": "<ai_paused_reason>",
  "currency": "AED",
  "concessions_used": 1,
  "next_action_at": "2026-12-15T09:00:00+04:00",
  "owner_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "taken_over_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "opted_out_at": "2026-12-15T09:00:00+04:00",
  "version": 1,
  "updated_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "quotation_in_progress": false,
  "manager_approval": "waiting",
  "contact_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "buyer_name": "<buyer_name>",
  "buyer_confirmed": false,
  "buyer_identified": false,
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "products": [
    "<products>"
  ],
  "company_name": "<company_name>",
  "value": "<value>",
  "value_currency": "AED",
  "last_message": "<last_message>",
  "last_message_at": "2026-12-15T09:00:00+04:00",
  "messages": 1,
  "contact": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "phone_e164": "+971500000001",
    "whatsapp_e164": "<whatsapp_e164>",
    "email": "qa.buyer@example.com",
    "preferred_channel": "<preferred_channel>",
    "language": "en",
    "timezone": "<timezone>",
    "phone_status": "unknown",
    "phone_status_at": "2026-12-15T09:00:00+04:00",
    "whatsapp_profile_name": "<whatsapp_profile_name>",
    "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "company": {
      "id": null,
      "name": null
    },
    "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "confirmed": false,
    "confirmed_at": "2026-12-15T09:00:00+04:00",
    "same_as": {
      "id": null,
      "name": null,
      "why": null
    }
  },
  "requirements": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "product_text": "<product_text>",
      "spec": {},
      "quantity": "<quantity>",
      "unit": "<unit>",
      "delivery_country": "AE",
      "delivery_city": "<delivery_city>",
      "needed_by": "2026-12-15",
      "delivery_terms": "<delivery_terms>",
      "pieces_per_unit": 1,
      "pieces": "<pieces>"
    }
  ],
  "missing_fields": [
    "<missing_fields>"
  ],
  "lost_reason": "<lost_reason>",
  "lost_note": "<lost_note>",
  "ai_summary": "<ai_summary>",
  "ai_summary_at": "2026-12-15T09:00:00+04:00",
  "personal_contact_shared_at": "2026-12-15T09:00:00+04:00",
  "followups_paused_at": "2026-12-15T09:00:00+04:00",
  "auto_refresh_quote": false,
  "taken_over_channels": [],
  "open_request": "special_price",
  "qualification": "basic",
  "next_stages": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/quotes/manual`

D8 / §23 scenario 5: a quote priced by hand by the salesperson, then approved as usual. 28 Dec: with its delivery terms, place and freight; `manager_step` in the answer says when the manager approves it first, and why. `unchanged`: the quotation that waits says exactly this already, nothing new was made. 409 `old_version`: another version was made since `base_version_id`. 422 `no_changes`: the buyer has exactly this quotation, or it was sent back like this. 422 `delivery_time_no_date`.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ManualQuoteIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `lines` | list of `ManualLineIn` | yes | min items 1 |
| `base_version_id` | string (uuid) or null | no | The newest version when the form was opened. 409 `old_version` when another one was made since (28 Dec) |
| `order_key` | string or null | no | The `order_key` the form was opened with. 409 `old_version` when the buyer or a colleague changed the order since (29 Dec) |
| `delivery_time_text` | string or null | no | A date or a number of days (28 Dec), else 422 `delivery_time_no_date` |
| `delivery_place` | string or null | no |  |
| `incoterm` | `EXW` \| `FCA` \| `FOB` \| `CFR` \| `CIF` \| `CPT` \| `CIP` \| `DAP` \| `DDP` or null | no | Left out: the company's standard term (EXW) |
| `freight` | number or string or null | no |  |
| `freight_description` | string or null | no |  |
| `buyer_note` | string or null | no |  |
| `currency` | string or null | no | AED or USD: what the prices are typed in. Left out: the deal's currency |

<details><summary>Example request</summary>

```json
{
  "lines": [
    {
      "description": "<description>",
      "quantity": 50000,
      "unit_price": 1,
      "unit": "pcs",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "pieces_per_unit": 1
    }
  ],
  "base_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "order_key": "<order_key>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "incoterm": "EXW",
  "freight": 1,
  "freight_description": "<freight_description>",
  "buyer_note": "<buyer_note>",
  "currency": "AED"
}
```

</details>

**Response 201:** `QuoteVersionOut`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "version_no": 1,
  "kind": "<kind>",
  "status": "<status>",
  "currency": "AED",
  "subtotal": "<subtotal>",
  "vat_rate": "<vat_rate>",
  "vat_amount": "<vat_amount>",
  "total": "<total>",
  "total_aed": "<total_aed>",
  "incoterm": "<incoterm>",
  "validity_days": 1,
  "valid_until": "2026-12-15",
  "clauses": [
    "<clauses>"
  ],
  "approver_summary": "<approver_summary>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "delivery_requested_date": "2026-12-15",
  "delivery_from_buyer": false,
  "payment_terms_text": "<payment_terms_text>",
  "fx_rate": "<fx_rate>",
  "fx_rate_date": "2026-12-15",
  "cover_note": "<cover_note>",
  "change_summary": "<change_summary>",
  "pdf_s3_key": "<pdf_s3_key>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "lines": [],
  "approval": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "kind": "<kind>",
    "status": "<status>",
    "reason": "below_minimum",
    "required_role": "<required_role>",
    "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "assigned_user_name": "<assigned_user_name>",
    "submitted_at": "2026-12-15T09:00:00+04:00",
    "deadline_at": "2026-12-15T09:00:00+04:00",
    "decided_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "decided_by_name": "<decided_by_name>",
    "decided_at": "2026-12-15T09:00:00+04:00",
    "decision_note": "<decision_note>"
  },
  "sent_at": "2026-12-15T09:00:00+04:00",
  "sent_channels": [],
  "buyer_confirmed_at": "2026-12-15T09:00:00+04:00",
  "steps": [],
  "manager_step": {
    "state": "waiting",
    "made": "manual",
    "reason": "below_minimum",
    "reason_text": "<reason_text>",
    "manager_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "manager_name": "<manager_name>",
    "manager_role": "<manager_role>",
    "asked_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "asked_by_name": "<asked_by_name>",
    "at": "2026-12-15T09:00:00+04:00",
    "due_at": "2026-12-15T09:00:00+04:00",
    "note": "<note>"
  },
  "unchanged": false,
  "delivery_warning": "<delivery_warning>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deals/{deal_id}/quotes/manual/check`

28 Dec: what this manual quotation would say, and whether the manager has to approve it first and why (`needs_manager`, `reason_text`: no catalogue price for this item, or a price below the minimum), so the form tells the salesperson before it is sent. Nothing is saved; the same refusals.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ManualQuoteIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `lines` | list of `ManualLineIn` | yes | min items 1 |
| `base_version_id` | string (uuid) or null | no | The newest version when the form was opened. 409 `old_version` when another one was made since (28 Dec) |
| `order_key` | string or null | no | The `order_key` the form was opened with. 409 `old_version` when the buyer or a colleague changed the order since (29 Dec) |
| `delivery_time_text` | string or null | no | A date or a number of days (28 Dec), else 422 `delivery_time_no_date` |
| `delivery_place` | string or null | no |  |
| `incoterm` | `EXW` \| `FCA` \| `FOB` \| `CFR` \| `CIF` \| `CPT` \| `CIP` \| `DAP` \| `DDP` or null | no | Left out: the company's standard term (EXW) |
| `freight` | number or string or null | no |  |
| `freight_description` | string or null | no |  |
| `buyer_note` | string or null | no |  |
| `currency` | string or null | no | AED or USD: what the prices are typed in. Left out: the deal's currency |

<details><summary>Example request</summary>

```json
{
  "lines": [
    {
      "description": "<description>",
      "quantity": 50000,
      "unit_price": 1,
      "unit": "pcs",
      "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "pieces_per_unit": 1
    }
  ],
  "base_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "order_key": "<order_key>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "incoterm": "EXW",
  "freight": 1,
  "freight_description": "<freight_description>",
  "buyer_note": "<buyer_note>",
  "currency": "AED"
}
```

</details>

**Response 200:** `QuoteCheckOut`

<details><summary>Example response 200</summary>

```json
{
  "lines": [
    {
      "line_no": 1,
      "description": "<description>",
      "quantity": "<quantity>",
      "unit": "<unit>",
      "pieces_per_unit": 1,
      "unit_price": "<unit_price>",
      "line_total": "<line_total>",
      "line_type": "product",
      "reason": "below_minimum"
    }
  ],
  "currency": "AED",
  "subtotal": "<subtotal>",
  "vat_rate": "<vat_rate>",
  "vat_amount": "<vat_amount>",
  "total": "<total>",
  "needs_manager": false,
  "reason": "below_minimum",
  "reason_text": "<reason_text>",
  "manager_name": "<manager_name>",
  "unchanged": false
}
```

</details>

**Response 4XX:** `Problem`

---

### deleted items

#### `DELETE /v1/users/{user_id}`

Soft delete a staff account: never the MD (422 `md_protected`), never your own; 21 Dec: the manager may delete an admin's account like the admin. The person can no longer sign in; restore lets them back.

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `user_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeleteIn` or null

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DeletedResult`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deleted": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/deals/{deal_id}`

Soft delete a deal (manager / MD, MFA). 409 `has_order` when it has an order or a payment.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeleteIn` or null

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DeletedResult`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deleted": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/deals/{deal_id}/requirements/{requirement_id}`

Soft delete one product line of a deal (whoever may edit the deal). #368 (26 Dec): a quotation that still waits for approval follows (without the line; withdrawn when it was the only one).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `deal_id` | path | string (uuid) | yes |  |
| `requirement_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeleteIn` or null

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DeletedResult`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deleted": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/contacts/{contact_id}`

Soft delete a contact (manager / MD, MFA). 409 `has_deals` while they have open deals. The legal erase of a buyer's data is `POST /v1/deals/{id}/buyer/erase` (irreversible, §22).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `contact_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeleteIn` or null

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DeletedResult`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deleted": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/companies/{company_id}`

Soft delete a company (manager / MD, MFA).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `company_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeleteIn` or null

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DeletedResult`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deleted": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/products/{product_id}`

Soft delete a catalogue item (manager / MD, MFA): switched off for the AI and quoting too.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `product_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeleteIn` or null

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DeletedResult`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deleted": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/tasks/{task_id}`

Soft delete a task (manager / MD, MFA).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `task_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DeleteIn` or null

<details><summary>Example request</summary>

```json
{
  "reason": "<reason>"
}
```

</details>

**Response 200:** `DeletedResult`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deleted": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deleted`

Manager / MD: everything deleted, newest first, with who deleted it, when, why and how. BE-24 (19 Dec): `q` (words of what it was or of the reason), `from` / `to` (the days of the delete, the company's time, both included) and `offset` (the rows already shown) for the next page.

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `kind` | query | `deal` \| `requirement` \| `contact` \| `company` \| `product` \| `task` \| `user` or null | no |  |
| `limit` | query | integer | no | ≥ 1; ≤ 500; default `200` |
| `q` | query | string or null | no |  |
| `from` | query | string (date) or null | no |  |
| `to` | query | string (date) or null | no |  |
| `offset` | query | integer | no | ≥ 0; ≤ 100000; default `0` |

**Response 200:** list of `DeletedOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "kind": "deal",
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "label": "<label>",
    "deleted_at": "2026-12-15T09:00:00+04:00",
    "deleted_by": "<deleted_by>",
    "deleted_by_name": "<deleted_by_name>",
    "reason": "<reason>",
    "how": "<how>"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deleted/{kind}/{row_id}`

#199 (16 Dec), manager / MD: one deleted record in full (`details`: every field, never a secret), who deleted it, when, why, and its whole history (`history`: who changed what, oldest first). 404 when it is not deleted.

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `kind` | path | `deal` \| `requirement` \| `contact` \| `company` \| `product` \| `task` \| `user` | yes |  |
| `row_id` | path | string (uuid) | yes |  |

**Response 200:** `DeletedDetailOut`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "label": "<label>",
  "deleted_at": "2026-12-15T09:00:00+04:00",
  "deleted_by": "<deleted_by>",
  "deleted_by_name": "<deleted_by_name>",
  "reason": "<reason>",
  "how": "<how>",
  "details": {},
  "history": [
    {
      "action": "<action>",
      "at": "2026-12-15T09:00:00+04:00",
      "actor": "<actor>",
      "actor_name": "<actor_name>",
      "before": {},
      "after": {}
    }
  ]
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/deleted/{kind}/{row_id}/history`

Manager / MD: the item's whole history, oldest first: who changed what, its deletes and restores (#199, 16 Dec: before, only the deletes and restores).

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `kind` | path | `deal` \| `requirement` \| `contact` \| `company` \| `product` \| `task` \| `user` | yes |  |
| `row_id` | path | string (uuid) | yes |  |

**Response 200:** list of `HistoryOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "action": "<action>",
    "at": "2026-12-15T09:00:00+04:00",
    "actor": "<actor>",
    "actor_name": "<actor_name>",
    "before": {},
    "after": {}
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/deleted/{kind}/{row_id}/restore`

Manager / MD (MFA): bring a deleted item back (a product and a user are switched on again; a deal's AI is on again, its follow-ups stay paused until the salesperson resumes them; a product line comes back into a quotation that still waits for approval).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `kind` | path | `deal` \| `requirement` \| `contact` \| `company` \| `product` \| `task` \| `user` | yes |  |
| `row_id` | path | string (uuid) | yes |  |

**Response 200:** `DeletedResult`

<details><summary>Example response 200</summary>

```json
{
  "kind": "deal",
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deleted": false
}
```

</details>

**Response 4XX:** `Problem`

---

### inbox

#### `GET /v1/inbox`

§20.2: approvals, change requests, below-minimum alerts, buyer messages on handed-over deals.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `limit` | query | integer | no | ≥ 1; ≤ 500; default `200` |

**Response 200:** list of `InboxItemOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "kind": "<kind>",
    "ref_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "deal_number": "<deal_number>",
    "title": "Aluminium Container & Lid",
    "due_at": "2026-12-15T09:00:00+04:00",
    "created_at": "2026-12-15T09:00:00+04:00",
    "overdue": false,
    "title_en": "<title_en>",
    "buyer_name": "<buyer_name>",
    "buyer_identified": false,
    "buyer_confirmed": false,
    "company_name": "<company_name>"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/tasks/{task_id}/done`

CRM-04: close an inbox task the salesperson dealt with (`ref_id` of the inbox item): buyer not reached, unclear stop reviewed, special-price decline told, LOST proposal dismissed, a buyer message after a sent quote checked (no final quote needed, #138). The assignee (or the colleague covering them), the manager and the MD; others 403. Idempotent: a closed task comes back unchanged. 422 `closes_itself` for a kind the CRM closes when the work is done.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `task_id` | path | string (uuid) | yes |  |

**Response 200:** `TaskOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "kind": "<kind>",
  "status": "open",
  "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "due_at": "2026-12-15T09:00:00+04:00",
  "created_at": "2026-12-15T09:00:00+04:00",
  "done_at": "2026-12-15T09:00:00+04:00",
  "done_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/tasks/done`

BE-32 (frontend, 19 Dec): "Mark N done" in one call. Each task follows the rules of `POST /tasks/{task_id}/done`; one refused task never stops the others. Answers which were done and which were refused, with the reason.

**Who:** sales, manager, admin, md

**Request body** (`application/json`): `TasksDoneIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `ids` | list of string (uuid) | yes | min items 1; max items 200 |

<details><summary>Example request</summary>

```json
{
  "ids": [
    "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
  ]
}
```

</details>

**Response 200:** `TasksDoneOut`

<details><summary>Example response 200</summary>

```json
{
  "done": [
    "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
  ],
  "refused": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "reason": "<reason>"
    }
  ]
}
```

</details>

**Response 4XX:** `Problem`

---

### message texts

#### `GET /v1/texts`

Every editable text: the English in use, the built-in English, its placeholders and the state of each language. Legal and opt-out wording is not here (not editable).

**Who:** manager, md, admin

**Response 200:** list of `TextOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "key": "<key>",
    "title": "",
    "group": "<group>",
    "note": "<note>",
    "placeholders": [
      "<placeholders>"
    ],
    "builtin_en": "<builtin_en>",
    "en": "<en>",
    "en_version": 1,
    "updated_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "updated_at": "2026-12-15T09:00:00+04:00",
    "languages": [
      {
        "language": "en",
        "status": "<status>",
        "text": null
      }
    ]
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/texts/{key}`

Manager / MD (MFA): new English text, live within 30 seconds; buyer and AI texts are then translated by the AI. 422 `invalid_text` when a placeholder is missing or added, or an amount with a currency is in it.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `key` | path | string | yes |  |

**Request body** (`application/json`): `TextIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `text` | string | yes | min length 1; max length 2000 |

<details><summary>Example request</summary>

```json
{
  "text": "Do you have 8325 containers with lids? I need 20,000 a month in Dubai."
}
```

</details>

**Response 200:** `TextOut`

<details><summary>Example response 200</summary>

```json
{
  "key": "<key>",
  "title": "",
  "group": "<group>",
  "note": "<note>",
  "placeholders": [
    "<placeholders>"
  ],
  "builtin_en": "<builtin_en>",
  "en": "<en>",
  "en_version": 1,
  "updated_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "updated_at": "2026-12-15T09:00:00+04:00",
  "languages": [
    {
      "language": "en",
      "status": "<status>",
      "text": "Do you have 8325 containers with lids? I need 20,000 a month in Dubai."
    }
  ]
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/texts/{key}/reset`

Manager / MD (MFA): back to the built-in wording in every language (the history keeps the edits).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `key` | path | string | yes |  |

**Response 200:** `TextOut`

<details><summary>Example response 200</summary>

```json
{
  "key": "<key>",
  "title": "",
  "group": "<group>",
  "note": "<note>",
  "placeholders": [
    "<placeholders>"
  ],
  "builtin_en": "<builtin_en>",
  "en": "<en>",
  "en_version": 1,
  "updated_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "updated_at": "2026-12-15T09:00:00+04:00",
  "languages": [
    {
      "language": "en",
      "status": "<status>",
      "text": "Do you have 8325 containers with lids? I need 20,000 a month in Dubai."
    }
  ]
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/texts/{key}/history`

Every change of one text, newest first: who, when, old and new text (the MD's view).

**Who:** manager, md, admin

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `key` | path | string | yes |  |
| `limit` | query | integer | no | ≥ 1; ≤ 500; default `100` |

**Response 200:** list of `kx__crm__api__texts__ChangeOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "at": "2026-12-15T09:00:00+04:00",
    "actor_type": "<actor_type>",
    "actor_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "action": "<action>",
    "before": {},
    "after": {}
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/texts/translate-missing`

Manager / MD (MFA): queue AI translations for every text without one (built-in texts included).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Response 200:** `QueuedOut`

<details><summary>Example response 200</summary>

```json
{
  "queued": 1
}
```

</details>

**Response 4XX:** `Problem`

---

### notifications

#### `GET /v1/notifications`

The signed-in person's newest notifications (50 a page, `before` = the oldest one shown).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `unread` | query | boolean | no | default `false` |
| `before` | query | string (date-time) or null | no |  |

**Response 200:** `NotificationsOut`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "kind": "<kind>",
      "title": "Aluminium Container & Lid",
      "body": "<body>",
      "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "request_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "created_at": "2026-12-15T09:00:00+04:00",
      "read_at": "2026-12-15T09:00:00+04:00"
    }
  ],
  "unread": 1
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/notifications/read`

Read

**Who:** sales, manager, admin, md

**Request body** (`application/json`): `ReadIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `ids` | list of string (uuid) or null | no | None: every one |

<details><summary>Example request</summary>

```json
{
  "ids": [
    "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
  ]
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `GET /v1/push/public-key`

Public Key

**Who:** sales, manager, admin, md

**Response 200:** `PublicKeyOut`

<details><summary>Example response 200</summary>

```json
{
  "public_key": "<public_key>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/push/subscriptions`

Subscribe

**Who:** sales, manager, admin, md

**Request body** (`application/json`): `SubscriptionIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `endpoint` | string | yes | min length 10; max length 2000; pattern `^https://` |

<details><summary>Example request</summary>

```json
{
  "endpoint": "<endpoint>"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/push/subscriptions/remove`

Unsubscribe

**Who:** sales, manager, admin, md

**Request body** (`application/json`): `SubscriptionIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `endpoint` | string | yes | min length 10; max length 2000; pattern `^https://` |

<details><summary>Example request</summary>

```json
{
  "endpoint": "<endpoint>"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

### price list

#### `GET /v1/products/{product_id}/price-tiers`

§20.7 price list: the quantity tiers of one product (list price and minimum per tier). Default: the current version and any scheduled one (`status` says which); `history=true` adds superseded versions. `warning` (27 Dec): a bigger quantity that costs more, or quantities with no price.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `product_id` | path | string (uuid) | yes |  |
| `history` | query | boolean | no | default `false` |

**Response 200:** list of `PriceTierOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "min_qty": "<min_qty>",
    "max_qty": "<max_qty>",
    "list_price": "<list_price>",
    "min_price": "<min_price>",
    "currency": "AED",
    "valid_from": "2026-12-15T09:00:00+04:00",
    "pieces_per_unit": 1,
    "status": "current",
    "warning": "<warning>"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/products/{product_id}/price-tiers`

Manager (MFA): add a quantity tier (every change is logged, §3).

**Who:** manager, admin, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `product_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `PriceTierIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `min_qty` | number or string | yes |  |
| `max_qty` | number or string or null | no |  |
| `list_price` | number or string | yes |  |
| `min_price` | number or string or null | no |  |
| `valid_from` | string (date-time) or null | no |  |

<details><summary>Example request</summary>

```json
{
  "min_qty": 50000,
  "max_qty": 50000,
  "list_price": 1,
  "min_price": 1,
  "valid_from": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 201:** `PriceTierOut`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "min_qty": "<min_qty>",
  "max_qty": "<max_qty>",
  "list_price": "<list_price>",
  "min_price": "<min_price>",
  "currency": "AED",
  "valid_from": "2026-12-15T09:00:00+04:00",
  "pieces_per_unit": 1,
  "status": "current",
  "warning": "<warning>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/price-tiers/{tier_id}`

Manager (MFA): change a tier's prices or quantities (logged with old and new value). #364: a new `valid_from` moves the whole price list the tier belongs to (every quantity of the item in it).

**Who:** manager, admin, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `tier_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `PriceTierPatch`

| Field | Type | Required | Notes |
|---|---|---|---|
| `min_qty` | number or string or null | no |  |
| `max_qty` | number or string or null | no |  |
| `list_price` | number or string or null | no |  |
| `min_price` | number or string or null | no |  |
| `valid_from` | string (date-time) or null | no |  |

<details><summary>Example request</summary>

```json
{
  "min_qty": 50000,
  "max_qty": 50000,
  "list_price": 1,
  "min_price": 1,
  "valid_from": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 200:** `PriceTierOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "min_qty": "<min_qty>",
  "max_qty": "<max_qty>",
  "list_price": "<list_price>",
  "min_price": "<min_price>",
  "currency": "AED",
  "valid_from": "2026-12-15T09:00:00+04:00",
  "pieces_per_unit": 1,
  "status": "current",
  "warning": "<warning>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `DELETE /v1/price-tiers/{tier_id}`

Manager (MFA): delete a tier (logged).

**Who:** manager, admin, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `tier_id` | path | string (uuid) | yes |  |

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/price-list/import`

Body: the .xlsx file (columns sku, min_qty, max_qty, list_price, min_price, currency; quantities in the item's units). #212 (16 Dec): first `dry_run=true`, the preview, which saves nothing: every tier with its old and new price, the bad rows, and the sent quotations the change would make outdated. Then the same file without `dry_run` saves it ("Apply"). #210: a file with bad rows answers 422 `price_list_rows` with every bad row (`errors`: row, field, error) and saves nothing. A price that moves more than the setting `pricing.big_change_pct` (30 %) answers 422 `price_list_big_change` (`big_changes`) until it is sent with `confirm=true`.

**Who:** manager, admin, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `dry_run` | query | boolean | no | default `false` |
| `confirm` | query | boolean | no | default `false` |
| `file_name` | query | string or null | no |  |

**Response 200:** `ImportOut`

<details><summary>Example response 200</summary>

```json
{
  "saved": 1,
  "errors": [
    {
      "row": 1,
      "field": "<field>",
      "error": "<error>"
    }
  ],
  "dry_run": false,
  "big_change_pct": "<big_change_pct>",
  "needs_confirm": false,
  "tiers": [],
  "expiring_quotes": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/price-list/export`

Download the price list as Excel (the same layout the import accepts).

**Who:** sales, manager, admin, md

**Response 200:** (no body)
**Response 4XX:** `Problem`

---

#### `GET /v1/products/{product_id}/history`

§20.7 change history of one product: its CRM-owned fields and its price tiers, newest first.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `product_id` | path | string (uuid) | yes |  |
| `limit` | query | integer | no | ≥ 1; ≤ 500; default `100` |

**Response 200:** list of `kx__crm__api__screens__ChangeOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "at": "2026-12-15T09:00:00+04:00",
    "actor_type": "<actor_type>",
    "actor_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "action": "<action>",
    "entity_type": "<entity_type>",
    "entity_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "before": {},
    "after": {}
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/price-list/history`

§20.7 change history of the whole price list (tier edits and Excel imports), newest first.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `limit` | query | integer | no | ≥ 1; ≤ 500; default `100` |

**Response 200:** list of `kx__crm__api__screens__ChangeOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "at": "2026-12-15T09:00:00+04:00",
    "actor_type": "<actor_type>",
    "actor_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "action": "<action>",
    "entity_type": "<entity_type>",
    "entity_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "before": {},
    "after": {}
  }
]
```

</details>

**Response 4XX:** `Problem`

---

### product workbook

#### `GET /v1/catalogue/workbook`

Download the current catalogue (products, price tiers, categories, how-to sheet). Staff edit this file and upload it back; it contains minimum prices, so only manager / MD / admin get it.

**Who:** manager, md, admin (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Response 200:** (no body)
**Response 4XX:** `Problem`

---

#### `POST /v1/catalogue/workbook/preview`

Body: the .xlsx file. Saves nothing: returns every change and every error (sheet, row, column), plus the `token` that `apply` needs.

**Who:** manager, md, admin (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Response 200:** `PreviewOut`

<details><summary>Example response 200</summary>

```json
{
  "token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIuLi4ifQ.signature",
  "ok": false,
  "summary": {
    "new_products": 1,
    "updated_products": 1,
    "unchanged_products": 1,
    "price_lists_changed": 1,
    "categories_changed": 1,
    "website_drafts": 1
  },
  "errors": [
    {
      "sheet": "<sheet>",
      "row": 1,
      "column": "<column>",
      "message": "<message>"
    }
  ],
  "warnings": [
    {
      "sheet": "<sheet>",
      "row": 1,
      "column": "<column>",
      "message": "<message>"
    }
  ],
  "products": [
    {
      "code": "<code>",
      "row": 1,
      "is_new": false,
      "changes": [
        null
      ],
      "website_draft": false
    }
  ],
  "price_lists": [
    {
      "code": "<code>",
      "before": [
        [
          null
        ]
      ],
      "after": [
        [
          null
        ]
      ]
    }
  ],
  "categories": [
    {
      "code": "<code>",
      "is_new": false,
      "changes": [
        null
      ]
    }
  ]
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/catalogue/workbook/apply`

Body: the SAME .xlsx file as the preview; `token` from the preview. Saves everything or nothing. 409 when the catalogue changed since the preview (preview again); 422 when the file has errors. `file_name` (optional) goes to the import history (#288).

**Who:** manager, md, admin (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `token` | query | string | yes | min length 64; max length 64 |
| `file_name` | query | string or null | no |  |

**Response 200:** `AppliedOut`

<details><summary>Example response 200</summary>

```json
{
  "products_created": 1,
  "products_updated": 1,
  "price_lists_changed": 1,
  "categories_changed": 1,
  "website_drafts": 1
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/catalogue/imports`

#288 (16 Dec): every ERP import, product workbook upload and price-list upload, newest first: when, who, the file name, rows, created, updated, errors and CMS drafts (from the audit log).

**Who:** manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `limit` | query | integer | no | ≥ 1; ≤ 500; default `100` |

**Response 200:** list of `ImportRunOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "kind": "<kind>",
    "at": "2026-12-15T09:00:00+04:00",
    "by": "<by>",
    "by_name": "<by_name>",
    "file_name": "<file_name>",
    "rows": 1,
    "created": 1,
    "updated": 1,
    "errors": 1,
    "cms_drafts": 1,
    "details": {}
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/catalogue/erp-import`

D61 / WP-D12: body = the ERP stock list, AppSoft's "Stock Status - Location" export (.xlsx or CSV with the columns PartNo, Item Description, Brand, Unit, Quantity, CostPrice). An item is PartNo + Brand + Unit (#80). Every row is kept (packing and raw material too, not for sale); the quantity becomes the item's stock and an item no longer listed has none; the cost goes to the manager / MD cost table (#112); for-sale items are linked to their website product where it is safe, and every one that is not is listed (the admin and the manager are told, #92). Prices are never touched. `dry_run=true` shows what would change and saves nothing.

**Who:** manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `dry_run` | query | boolean | no | default `false` |
| `file_name` | query | string or null | no |  |

**Response 200:** `ErpImportOut`

<details><summary>Example response 200</summary>

```json
{
  "rows": 1,
  "created": 1,
  "updated": 1,
  "rekeyed": 1,
  "for_sale": 1,
  "not_for_sale": 1,
  "missing_now_zero": 1,
  "costs_changed": 1,
  "linked_to_website": 1,
  "website_products_known": false,
  "unlinked": [
    {
      "sku": "<sku>",
      "description": "<description>",
      "brand": "<brand>",
      "packing": "<packing>",
      "reason": "<reason>"
    }
  ],
  "link_warnings": [
    "<link_warnings>"
  ],
  "errors": [
    "<errors>"
  ],
  "saved": false,
  "cms_products_updated": 0,
  "no_category": 0,
  "no_category_rows": [],
  "cms_new_products": 0,
  "website_not_in_erp": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/catalogue/erp-items`

WP-D12: the ERP items for the catalogue screen: link, link warning, for-sale state (the rule or the manager's switch) and stock in the ERP unit. No cost (#112).

**Who:** manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `unlinked` | query | boolean | no | default `false` |
| `warnings` | query | boolean | no | default `false` |
| `for_sale` | query | boolean or null | no |  |

**Response 200:** list of `ErpItemOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "sku": "<sku>",
    "part_no": "<part_no>",
    "description": "<description>",
    "brand": "<brand>",
    "packing": "<packing>",
    "unit": "<unit>",
    "for_sale": false,
    "for_sale_override": false,
    "cms_product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "link_warning": "<link_warning>",
    "link_manual": false,
    "stock": "<stock>",
    "category": "<category>",
    "excel": {}
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/catalogue/products/{sku}/for-sale`

#80: the manager switches an ERP item on or off for sale (null: back to the import's rule); the switch survives later imports. Off sale = never quoted, linked or shown to buyers.

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `sku` | path | string | yes |  |

**Request body** (`application/json`): `ForSaleIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `for_sale` | boolean or null | yes |  |

<details><summary>Example request</summary>

```json
{
  "for_sale": false
}
```

</details>

**Response 200:** `ErpItemOut`

<details><summary>Example response 200</summary>

```json
{
  "sku": "<sku>",
  "part_no": "<part_no>",
  "description": "<description>",
  "brand": "<brand>",
  "packing": "<packing>",
  "unit": "<unit>",
  "for_sale": false,
  "for_sale_override": false,
  "cms_product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "link_warning": "<link_warning>",
  "link_manual": false,
  "stock": "<stock>",
  "category": "<category>",
  "excel": {}
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/catalogue/erp-costs`

#112: the ERP cost of every item, manager and MD only: per pack (the ERP's CostPrice) and per piece (cost per pack / pieces per pack), the stock value, and the lowest minimum of the item's price list, flagged when it is below the cost.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `below_cost_only` | query | boolean | no | default `false` |

**Response 200:** `ErpCostsOut`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "sku": "<sku>",
      "part_no": "<part_no>",
      "description": "<description>",
      "brand": "<brand>",
      "packing": "<packing>",
      "unit": "<unit>",
      "cost_per_pack": "<cost_per_pack>",
      "cost_per_unit": "<cost_per_unit>",
      "stock": "<stock>",
      "stock_value": "<stock_value>",
      "lowest_minimum": "<lowest_minimum>",
      "below_cost": false,
      "imported_at": "2026-12-15T09:00:00+04:00",
      "imported_by": "<imported_by>",
      "pieces_per_unit": 1
    }
  ],
  "stock_value": "<stock_value>",
  "below_cost": 1
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/catalogue/products/{sku}/website-link`

#92: the admin or the manager links an ERP item (a variant) to its website product, or unlinks it (null): when the automatic match was not sure, or was wrong. Setting a link confirms it: a #110 warning ("link to confirm") goes. 422 when the CMS has not published that website product.

**Who:** manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `sku` | path | string | yes |  |

**Request body** (`application/json`): `WebsiteLinkIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `cms_product_id` | string or null | yes |  |

<details><summary>Example request</summary>

```json
{
  "cms_product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
}
```

</details>

**Response 204:** (no body)
**Response 4XX:** `Problem`

---

#### `GET /v1/catalogue/website-products/{cms_product_id}/variants`

The sellable variants of a website product, as the AI describes them: availability as a word for `quantity` (else the MOQ; #91 "in_stock" or "made_to_order", never a stock level), the quantities where a better price starts; no amounts. Arifa's own brand stands for the same item in other brands (#109).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `cms_product_id` | path | string | yes |  |
| `quantity` | query | number or string or null | no |  |

**Response 200:** list of `VariantOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "sku": "<sku>",
    "description": "<description>",
    "packing": "<packing>",
    "unit": "<unit>",
    "availability": "<availability>",
    "moq": 1,
    "quantity_breaks": [
      "<quantity_breaks>"
    ],
    "quotable": false
  }
]
```

</details>

**Response 4XX:** `Problem`

---

### quotes

#### `GET /v1/quote-versions/{version_id}`

§11.3 quote approval screen: one quote version with its lines, terms, delivery and totals; #218 (16 Dec) also its newest approval with who decided, and when and where it was sent.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `version_id` | path | string (uuid) | yes |  |

**Response 200:** `QuoteVersionOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "version_no": 1,
  "kind": "<kind>",
  "status": "<status>",
  "currency": "AED",
  "subtotal": "<subtotal>",
  "vat_rate": "<vat_rate>",
  "vat_amount": "<vat_amount>",
  "total": "<total>",
  "total_aed": "<total_aed>",
  "incoterm": "<incoterm>",
  "validity_days": 1,
  "valid_until": "2026-12-15",
  "clauses": [
    "<clauses>"
  ],
  "approver_summary": "<approver_summary>",
  "delivery_time_text": "<delivery_time_text>",
  "delivery_place": "<delivery_place>",
  "delivery_requested_date": "2026-12-15",
  "delivery_from_buyer": false,
  "payment_terms_text": "<payment_terms_text>",
  "fx_rate": "<fx_rate>",
  "fx_rate_date": "2026-12-15",
  "cover_note": "<cover_note>",
  "change_summary": "<change_summary>",
  "pdf_s3_key": "<pdf_s3_key>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "lines": [],
  "approval": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "kind": "<kind>",
    "status": "<status>",
    "reason": "below_minimum",
    "required_role": "<required_role>",
    "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "assigned_user_name": "<assigned_user_name>",
    "submitted_at": "2026-12-15T09:00:00+04:00",
    "deadline_at": "2026-12-15T09:00:00+04:00",
    "decided_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "decided_by_name": "<decided_by_name>",
    "decided_at": "2026-12-15T09:00:00+04:00",
    "decision_note": "<decision_note>"
  },
  "sent_at": "2026-12-15T09:00:00+04:00",
  "sent_channels": [],
  "buyer_confirmed_at": "2026-12-15T09:00:00+04:00",
  "steps": [],
  "manager_step": {
    "state": "waiting",
    "made": "manual",
    "reason": "below_minimum",
    "reason_text": "<reason_text>",
    "manager_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "manager_name": "<manager_name>",
    "manager_role": "<manager_role>",
    "asked_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "asked_by_name": "<asked_by_name>",
    "at": "2026-12-15T09:00:00+04:00",
    "due_at": "2026-12-15T09:00:00+04:00",
    "note": "<note>"
  },
  "unchanged": false,
  "delivery_warning": "<delivery_warning>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/quote-versions/{version_id}/pdf`

CRM-16: the exact PDF the buyer received for this version (the stored file, never a re-render), for staff who may see the deal. 404 `not_found` while the version has no PDF (not approved and sent yet); 503 `unavailable` when the file store cannot be read back.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `version_id` | path | string (uuid) | yes |  |

**Response 200:** (no body)
**Response 4XX:** `Problem`

---

#### `GET /v1/quote-versions/{version_id}/costs`

Cost build-up of each line: MD only (T3).

**Who:** md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `version_id` | path | string (uuid) | yes |  |

**Response 200:** list of `LineCostOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "line_no": 1,
    "material_rate": "<material_rate>",
    "kg_per_1000": "<kg_per_1000>",
    "yield_pct": "<yield_pct>",
    "production_per_1000": "<production_per_1000>",
    "packaging_per_1000": "<packaging_per_1000>",
    "freight_per_1000": "<freight_per_1000>",
    "unit_cost": "<unit_cost>",
    "markup_pct": "<markup_pct>",
    "markup_min_pct": "<markup_min_pct>",
    "markup_max_pct": "<markup_max_pct>"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/approvals`

Manager / MD: approvals open (with SLA deadlines, §16) or decided. Salespeople see theirs in the inbox.

**Who:** manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `status` | query | `open` \| `decided` | no | default `"open"` |
| `cursor` | query | string or null | no |  |
| `limit` | query | integer | no | ≥ 1; ≤ 100; default `50` |

**Response 200:** `Page_ApprovalOut_`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "kind": "<kind>",
      "reason": "below_minimum",
      "required_role": "<required_role>",
      "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "approver_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "status": "<status>",
      "submitted_at": "2026-12-15T09:00:00+04:00",
      "deadline_at": "2026-12-15T09:00:00+04:00",
      "decided_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "decided_at": "2026-12-15T09:00:00+04:00",
      "decision_note": "<decision_note>",
      "assigned_user_name": "<assigned_user_name>",
      "approver_name": "<approver_name>",
      "decided_by_name": "<decided_by_name>"
    }
  ],
  "next_cursor": "<next_cursor>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/quotes/outdated`

D64 (#100): every sent quotation (deal still waiting for the buyer) whose catalogue price is now different, with the lines that changed. Since 3 Dec (#131) a price change expires the list-price ones at once and drafts their re-quotes, so this list mostly shows the negotiated ones (`negotiated`: they keep their own 7 days, #130) and prices scheduled to start later.

**Who:** manager, md

**Response 200:** list of `OutdatedQuoteOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "deal_number": "<deal_number>",
    "version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "version_no": 1,
    "changed_lines": [
      "<changed_lines>"
    ],
    "direction": "down",
    "negotiated": false
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/quotes/outdated/reprice`

D64 / #131 (3 Dec): one click and every buyer gets the updated quotation now: each outdated list-price quotation is re-priced at today's prices (a rise like a drop) and the re-quotes a price change drafted are approved; the click is the approval (MFA). Never a negotiated quote (#130) and never another item; a deal that cannot be re-priced is skipped with the reason (its salesperson handles it).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `RepriceIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `deal_ids` | list of string (uuid) or null | no |  |

<details><summary>Example request</summary>

```json
{
  "deal_ids": [
    "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
  ]
}
```

</details>

**Response 200:** `RepriceOut`

<details><summary>Example response 200</summary>

```json
{
  "repriced": [
    "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
  ],
  "skipped": {}
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/approvals/{approval_id}/decision`

Human + MFA only. Whose deal it is, takeover and special price are checked in the service. #214: the answer names who decided.

**Who:** sales, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `approval_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `DecisionIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `decision` | `approve` \| `reject` \| `correct` | yes |  |
| `note` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "decision": "approve",
  "note": "<note>"
}
```

</details>

**Response 200:** `ApprovalOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "quote_version_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "kind": "<kind>",
  "reason": "below_minimum",
  "required_role": "<required_role>",
  "assigned_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "approver_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "status": "<status>",
  "submitted_at": "2026-12-15T09:00:00+04:00",
  "deadline_at": "2026-12-15T09:00:00+04:00",
  "decided_by": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "decided_at": "2026-12-15T09:00:00+04:00",
  "decision_note": "<decision_note>",
  "assigned_user_name": "<assigned_user_name>",
  "approver_name": "<approver_name>",
  "decided_by_name": "<decided_by_name>"
}
```

</details>

**Response 4XX:** `Problem`

---

### records

#### `GET /v1/contacts`

Search by name, email or phone digits. A salesperson sees the contacts of their own deals. 28 Dec: a visitor who typed a saved buyer's phone or email is on that buyer's page (`visitors`), not in this list.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `q` | query | string or null | no |  |
| `cursor` | query | string or null | no |  |
| `limit` | query | integer | no | ≥ 1; ≤ 100; default `50` |

**Response 200:** `Page_ContactRow_`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "full_name": "<full_name>",
      "designation": "<designation>",
      "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "phone_e164": "+971500000001",
      "whatsapp_e164": "<whatsapp_e164>",
      "email": "qa.buyer@example.com",
      "preferred_channel": "<preferred_channel>",
      "language": "en",
      "timezone": "<timezone>",
      "phone_status": "+971500000001",
      "source": "<source>",
      "created_at": "2026-12-15T09:00:00+04:00",
      "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "company": null,
      "confirmed": false,
      "confirmed_at": "2026-12-15T09:00:00+04:00"
    }
  ],
  "next_cursor": "<next_cursor>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/contacts/{contact_id}`

§20.6 one contact (a salesperson only for contacts of their own deals), with its company, the ✓✓ (#179), the expired details (#216 / #297) and (28 Dec) the saved buyer this record points to (`same_as`) or the records that point to this buyer (`visitors`).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `contact_id` | path | string (uuid) | yes |  |

**Response 200:** `ContactDetailRow`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "full_name": "<full_name>",
  "designation": "<designation>",
  "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "phone_e164": "+971500000001",
  "whatsapp_e164": "<whatsapp_e164>",
  "email": "qa.buyer@example.com",
  "preferred_channel": "<preferred_channel>",
  "language": "en",
  "timezone": "<timezone>",
  "phone_status": "+971500000001",
  "source": "<source>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "company": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan"
  },
  "confirmed": false,
  "confirmed_at": "2026-12-15T09:00:00+04:00",
  "expired_details": [],
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "visitors": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/contacts/{contact_id}`

Edit name, designation, company, preferred channel, language, time zone, and (#216 / #217, 16 Dec) the phone, email or Telegram id: one that belongs to another buyer gets 409 with the reason (use `claim-details`); the old value is kept in the history. A changed detail loses the ✓✓.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `contact_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ContactEditIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `full_name` | string or null | no |  |
| `designation` | string or null | no |  |
| `company_id` | string (uuid) or null | no |  |
| `preferred_channel` | `whatsapp` \| `email` \| `phone` \| `telegram` or null | no |  |
| `language` | string or null | no |  |
| `timezone` | string or null | no |  |
| `phone` | string or null | no |  |
| `email` | string or null | no |  |
| `telegram_chat_id` | string or null | no |  |
| `note` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "full_name": "<full_name>",
  "designation": "<designation>",
  "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "preferred_channel": "whatsapp",
  "language": "en",
  "timezone": "<timezone>",
  "phone": "+971500000001",
  "email": "qa.buyer@example.com",
  "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "note": "<note>"
}
```

</details>

**Response 200:** `ContactDetailRow`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "full_name": "<full_name>",
  "designation": "<designation>",
  "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "phone_e164": "+971500000001",
  "whatsapp_e164": "<whatsapp_e164>",
  "email": "qa.buyer@example.com",
  "preferred_channel": "<preferred_channel>",
  "language": "en",
  "timezone": "<timezone>",
  "phone_status": "+971500000001",
  "source": "<source>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "company": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan"
  },
  "confirmed": false,
  "confirmed_at": "2026-12-15T09:00:00+04:00",
  "expired_details": [],
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "visitors": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/contacts/{contact_id}/same-buyer`

28 Dec (Hamthan): a person joins two records by hand; the system never does it on a guess. This record's enquiries go to the buyer `buyer_id` (empty: the one it points to), and what that buyer's record lacks is taken over; nothing saved is replaced. A website chat goes on with its own enquiries only. A salesperson joins records of their own deals. 409 when it is joined to another buyer already. Answers the buyer.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `contact_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `SameBuyerIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `buyer_id` | string (uuid) or null | no |  |

<details><summary>Example request</summary>

```json
{
  "buyer_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12"
}
```

</details>

**Response 200:** `ContactDetailRow`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "full_name": "<full_name>",
  "designation": "<designation>",
  "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "phone_e164": "+971500000001",
  "whatsapp_e164": "<whatsapp_e164>",
  "email": "qa.buyer@example.com",
  "preferred_channel": "<preferred_channel>",
  "language": "en",
  "timezone": "<timezone>",
  "phone_status": "+971500000001",
  "source": "<source>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "company": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan"
  },
  "confirmed": false,
  "confirmed_at": "2026-12-15T09:00:00+04:00",
  "expired_details": [],
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "visitors": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/contacts/{contact_id}/not-same-buyer`

28 Dec (Hamthan): this visitor is not the saved buyer the record points to: a buyer of their own again, with their enquiries. A phone or email that is the saved buyer's is taken off this record. A record that points to nobody comes back unchanged.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `contact_id` | path | string (uuid) | yes |  |

**Response 200:** `ContactDetailRow`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "full_name": "<full_name>",
  "designation": "<designation>",
  "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "phone_e164": "+971500000001",
  "whatsapp_e164": "<whatsapp_e164>",
  "email": "qa.buyer@example.com",
  "preferred_channel": "<preferred_channel>",
  "language": "en",
  "timezone": "<timezone>",
  "phone_status": "+971500000001",
  "source": "<source>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "company": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan"
  },
  "confirmed": false,
  "confirmed_at": "2026-12-15T09:00:00+04:00",
  "expired_details": [],
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "visitors": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/contacts/{contact_id}/claim-details`

#297 step 3 (16 Dec): "these details now belong to a new buyer". After talking to the buyer, the salesperson (or the manager / MD) moves a phone, email or Telegram id that another buyer holds to this buyer: it is marked expired on the other buyer, kept in their history with the note, and their deals stay where they are. A detail nobody holds is simply added.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `contact_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ClaimDetailsIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `phone` | string or null | no |  |
| `email` | string or null | no |  |
| `telegram_chat_id` | string or null | no |  |
| `note` | string | yes | min length 3; max length 500 |

<details><summary>Example request</summary>

```json
{
  "phone": "+971500000001",
  "email": "qa.buyer@example.com",
  "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "note": "<note>"
}
```

</details>

**Response 200:** `ContactDetailRow`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "full_name": "<full_name>",
  "designation": "<designation>",
  "company_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "phone_e164": "+971500000001",
  "whatsapp_e164": "<whatsapp_e164>",
  "email": "qa.buyer@example.com",
  "preferred_channel": "<preferred_channel>",
  "language": "en",
  "timezone": "<timezone>",
  "phone_status": "+971500000001",
  "source": "<source>",
  "created_at": "2026-12-15T09:00:00+04:00",
  "telegram_chat_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "company": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan"
  },
  "confirmed": false,
  "confirmed_at": "2026-12-15T09:00:00+04:00",
  "expired_details": [],
  "same_as": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "name": "Aisha Khan",
    "why": "<why>"
  },
  "visitors": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/companies`

§20.6 companies: search by name, newest first. A salesperson sees the companies of their own deals' contacts and companies nobody is linked to yet (L3).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `q` | query | string or null | no |  |
| `cursor` | query | string or null | no |  |
| `limit` | query | integer | no | ≥ 1; ≤ 100; default `50` |

**Response 200:** `Page_CompanyRow_`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "name": "Aisha Khan",
      "country_code": "AE",
      "city": "Dubai",
      "customer_type": "<customer_type>",
      "vat_trn": "<vat_trn>",
      "website": "<website>",
      "notes": "<notes>",
      "created_at": "2026-12-15T09:00:00+04:00"
    }
  ],
  "next_cursor": "<next_cursor>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/companies`

Create a company record.

**Who:** sales, manager, admin, md

**Request body** (`application/json`): `kx__crm__api__records__CompanyIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | min length 1; max length 300 |
| `country_code` | string or null | no |  |
| `city` | string or null | no |  |
| `customer_type` | `distributor` \| `restaurant_chain` \| `caterer` \| `airline` \| `retailer` \| `manufacturer` \| `other` or null | no |  |
| `vat_trn` | string or null | no |  |
| `website` | string or null | no |  |
| `notes` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "name": "Aisha Khan",
  "country_code": "AE",
  "city": "Dubai",
  "customer_type": "distributor",
  "vat_trn": "<vat_trn>",
  "website": "<website>",
  "notes": "<notes>"
}
```

</details>

**Response 201:** `CompanyRow`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "name": "Aisha Khan",
  "country_code": "AE",
  "city": "Dubai",
  "customer_type": "<customer_type>",
  "vat_trn": "<vat_trn>",
  "website": "<website>",
  "notes": "<notes>",
  "created_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/companies/{company_id}`

#211 (16 Dec): one company, with the list's visibility (a salesperson: the companies of their own deals' contacts and those nobody is linked to yet); 404 when unknown, deleted or not visible.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `company_id` | path | string (uuid) | yes |  |

**Response 200:** `CompanyRow`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "name": "Aisha Khan",
  "country_code": "AE",
  "city": "Dubai",
  "customer_type": "<customer_type>",
  "vat_trn": "<vat_trn>",
  "website": "<website>",
  "notes": "<notes>",
  "created_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/companies/{company_id}`

Edit a company record (logged); a salesperson only a company they may see (L3).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `company_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `kx__crm__api__records__CompanyIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | min length 1; max length 300 |
| `country_code` | string or null | no |  |
| `city` | string or null | no |  |
| `customer_type` | `distributor` \| `restaurant_chain` \| `caterer` \| `airline` \| `retailer` \| `manufacturer` \| `other` or null | no |  |
| `vat_trn` | string or null | no |  |
| `website` | string or null | no |  |
| `notes` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "name": "Aisha Khan",
  "country_code": "AE",
  "city": "Dubai",
  "customer_type": "distributor",
  "vat_trn": "<vat_trn>",
  "website": "<website>",
  "notes": "<notes>"
}
```

</details>

**Response 200:** `CompanyRow`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "name": "Aisha Khan",
  "country_code": "AE",
  "city": "Dubai",
  "customer_type": "<customer_type>",
  "vat_trn": "<vat_trn>",
  "website": "<website>",
  "notes": "<notes>",
  "created_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/products`

§20.7 product catalogue with the CRM-owned fields (MOQ, lead time, quotable) and CMS sync state; #381: `website_warning` on a priced item the website does not show. `for_sale=true` (27 Dec): only the items a deal or a quotation can take, for every product picker (no packing parts, raw material or switched-off items; any other code is refused with 422 `not_for_sale`).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `category` | query | string or null | no |  |
| `quotable` | query | boolean or null | no |  |
| `for_sale` | query | boolean or null | no |  |

**Response 200:** list of `ProductRow`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "sku": "<sku>",
    "name": "Aisha Khan",
    "category_code": "<category_code>",
    "unit": "<unit>",
    "moq": 1,
    "carton_qty": 50000,
    "is_active": false,
    "is_quotable": false,
    "custom_printing": false,
    "default_lead_days_min": 1,
    "default_lead_days_max": 1,
    "spec": {},
    "cms_product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "cms_published": false,
    "cms_synced_at": "2026-12-15T09:00:00+04:00",
    "pieces_per_unit": 1,
    "units_per_carton": 1,
    "list_price_from": "<list_price_from>",
    "currency": "AED",
    "website_warning": "not_linked"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/products`

#205 / #213 (16 Dec): the manager or the MD (MFA) adds one product, checked like a row of the product workbook; its text goes to the CMS as a draft for the manager to publish (`website`, default yes). 409 `product_exists` when the code exists already (an ERP item or any product: edit it instead); 422 `product_invalid` with every problem (`errors`: field, error). Quotable once it has a price.

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `ProductCreateIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `code` | string | yes | min length 1; max length 64 |
| `name` | string | yes | min length 1; max length 300 |
| `category_code` | string | yes | min length 1; max length 64 |
| `category_name` | string or null | no |  |
| `unit` | string or null | no |  |
| `moq` | integer or null | no |  |
| `carton_qty` | integer or null | no |  |
| `units_per_carton` | integer or null | no |  |
| `lead_min` | integer or null | no |  |
| `lead_max` | integer or null | no |  |
| `custom_printing` | boolean or null | no |  |
| `active` | boolean or null | no |  |
| `website` | boolean or null | no |  |
| `shortDescription` | string or null | no |  |
| `descriptionText` | string or null | no |  |
| `material` | string or null | no |  |
| `capacity` | string or null | no |  |
| `dimensions` | string or null | no |  |
| `thickness` | string or null | no |  |
| `colours` | string or null | no |  |
| `lidOptions` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "code": "<code>",
  "name": "Aisha Khan",
  "category_code": "<category_code>",
  "category_name": "<category_name>",
  "unit": "<unit>",
  "moq": 1,
  "carton_qty": 50000,
  "units_per_carton": 1,
  "lead_min": 1,
  "lead_max": 1,
  "custom_printing": false,
  "active": false,
  "website": false,
  "shortDescription": "<shortDescription>",
  "descriptionText": "<descriptionText>",
  "material": "<material>",
  "capacity": "<capacity>",
  "dimensions": "<dimensions>",
  "thickness": "<thickness>",
  "colours": "<colours>",
  "lidOptions": "<lidOptions>"
}
```

</details>

**Response 201:** `ProductRow`

<details><summary>Example response 201</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sku": "<sku>",
  "name": "Aisha Khan",
  "category_code": "<category_code>",
  "unit": "<unit>",
  "moq": 1,
  "carton_qty": 50000,
  "is_active": false,
  "is_quotable": false,
  "custom_printing": false,
  "default_lead_days_min": 1,
  "default_lead_days_max": 1,
  "spec": {},
  "cms_product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "cms_published": false,
  "cms_synced_at": "2026-12-15T09:00:00+04:00",
  "pieces_per_unit": 1,
  "units_per_carton": 1,
  "list_price_from": "<list_price_from>",
  "currency": "AED",
  "website_warning": "not_linked"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/products/unpriced`

#126 (decided 3 Dec): every product must have a price. The for-sale, active catalogue items that have no current price tier or are switched off for quoting (custom-printing items are priced by hand by design and not listed). Manager / MD; a quote that meets one also warns them.

**Who:** manager, md

**Response 200:** list of `UnpricedOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "sku": "<sku>",
    "name": "Aisha Khan",
    "brand": "<brand>",
    "why": "no_price_tiers"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/products/{product_id}`

One product with its specification (from the CMS) and CRM-owned fields; #283 (16 Dec): its ERP Category and the ERP packing items whose description names its model (the 8342's outer cartons and lids; not for sale, staff only).

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `product_id` | path | string (uuid) | yes |  |

**Response 200:** `ProductDetail`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sku": "<sku>",
  "name": "Aisha Khan",
  "category_code": "<category_code>",
  "unit": "<unit>",
  "moq": 1,
  "carton_qty": 50000,
  "is_active": false,
  "is_quotable": false,
  "custom_printing": false,
  "default_lead_days_min": 1,
  "default_lead_days_max": 1,
  "spec": {},
  "cms_product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "cms_published": false,
  "cms_synced_at": "2026-12-15T09:00:00+04:00",
  "pieces_per_unit": 1,
  "units_per_carton": 1,
  "list_price_from": "<list_price_from>",
  "currency": "AED",
  "website_warning": "not_linked",
  "erp_category": "<erp_category>",
  "packing_items": []
}
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/products/{product_id}`

Manager (MFA): MOQ for quoting, default delivery time, quotable/active (D22: CRM-owned fields).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `product_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `ProductEditIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `moq` | integer or null | no |  |
| `carton_qty` | integer or null | no |  |
| `pieces_per_unit` | integer or null | no |  |
| `units_per_carton` | integer or null | no |  |
| `unit` | string or null | no |  |
| `is_active` | boolean or null | no |  |
| `is_quotable` | boolean or null | no |  |
| `default_lead_days_min` | integer or null | no |  |
| `default_lead_days_max` | integer or null | no |  |
| `category_code` | string or null | no |  |

<details><summary>Example request</summary>

```json
{
  "moq": 1,
  "carton_qty": 50000,
  "pieces_per_unit": 1,
  "units_per_carton": 1,
  "unit": "<unit>",
  "is_active": false,
  "is_quotable": false,
  "default_lead_days_min": 1,
  "default_lead_days_max": 1,
  "category_code": "<category_code>"
}
```

</details>

**Response 200:** `ProductRow`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "sku": "<sku>",
  "name": "Aisha Khan",
  "category_code": "<category_code>",
  "unit": "<unit>",
  "moq": 1,
  "carton_qty": 50000,
  "is_active": false,
  "is_quotable": false,
  "custom_printing": false,
  "default_lead_days_min": 1,
  "default_lead_days_max": 1,
  "spec": {},
  "cms_product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "cms_published": false,
  "cms_synced_at": "2026-12-15T09:00:00+04:00",
  "pieces_per_unit": 1,
  "units_per_carton": 1,
  "list_price_from": "<list_price_from>",
  "currency": "AED",
  "website_warning": "not_linked"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/orders`

§20.9 orders (a salesperson: their own deals), newest first.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `status` | query | string or null | no |  |
| `cursor` | query | string or null | no |  |
| `limit` | query | integer | no | ≥ 1; ≤ 100; default `50` |

**Response 200:** `Page_OrderRow_`

<details><summary>Example response 200</summary>

```json
{
  "items": [
    {
      "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "number": "<number>",
      "deal_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
      "status": "<status>",
      "production_started_on": "2026-12-15",
      "ready_on": "2026-12-15",
      "shipped_on": "2026-12-15",
      "delivered_on": "2026-12-15",
      "tracking_ref": "<tracking_ref>",
      "created_at": "2026-12-15T09:00:00+04:00",
      "expected_reorder_date": "2026-12-15",
      "buyer_name": "<buyer_name>",
      "company_name": "<company_name>",
      "product": "<product>",
      "more_lines": 0,
      "quantity": "<quantity>",
      "unit": "<unit>",
      "value": "<value>",
      "currency": "AED"
    }
  ],
  "next_cursor": "<next_cursor>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/fx-rates`

The latest rate per currency (the one quotes use).

**Who:** manager, md

**Response 200:** list of `FxRow`

<details><summary>Example response 200</summary>

```json
[
  {
    "currency": "AED",
    "rate_to_aed": "<rate_to_aed>",
    "as_of": "2026-12-15",
    "source": "<source>"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/fx-rates`

D38 "the manager can override": a manual rate for a day (it replaces that day's rate).

**Who:** manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `FxIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `currency` | string | yes | pattern `^[A-Z]{3}$` |
| `rate_to_aed` | number or string | yes |  |
| `as_of` | string (date) | yes |  |

<details><summary>Example request</summary>

```json
{
  "currency": "AED",
  "rate_to_aed": 1,
  "as_of": "2026-12-15"
}
```

</details>

**Response 201:** `FxRow`

<details><summary>Example response 201</summary>

```json
{
  "currency": "AED",
  "rate_to_aed": "<rate_to_aed>",
  "as_of": "2026-12-15",
  "source": "<source>"
}
```

</details>

**Response 4XX:** `Problem`

---

### stock

#### `GET /v1/stock`

§20.8 stock table: quantity on hand per product or material.

**Who:** sales, manager, admin, md

**Response 200:** list of `StockOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "item_type": "<item_type>",
    "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "material_code": "<material_code>",
    "quantity": "<quantity>",
    "reserved_quantity": "<reserved_quantity>",
    "unit": "<unit>",
    "product_sku": "<product_sku>",
    "product_name": "<product_name>",
    "material_name": "<material_name>",
    "source": "<source>",
    "updated_at": "2026-12-15T09:00:00+04:00",
    "updated_by": "<updated_by>",
    "updated_by_name": "<updated_by_name>"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `PUT /v1/stock`

Manager or admin: set the quantity on hand of a product or material (logged).

**Who:** manager, admin, md

**Request body** (`application/json`): `StockIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `product_id` | string (uuid) or null | no |  |
| `material_code` | string or null | no |  |
| `quantity` | number or string | yes |  |
| `unit` | string | no | default `"pcs"` |

<details><summary>Example request</summary>

```json
{
  "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "material_code": "<material_code>",
  "quantity": 50000,
  "unit": "pcs"
}
```

</details>

**Response 200:** `StockOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "item_type": "<item_type>",
  "product_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "material_code": "<material_code>",
  "quantity": "<quantity>",
  "reserved_quantity": "<reserved_quantity>",
  "unit": "<unit>",
  "product_sku": "<product_sku>",
  "product_name": "<product_name>",
  "material_name": "<material_name>",
  "source": "<source>",
  "updated_at": "2026-12-15T09:00:00+04:00",
  "updated_by": "<updated_by>",
  "updated_by_name": "<updated_by_name>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/stock/{stock_id}/history`

BE-09 (19 Dec): one stock item's changes, newest first (the stock table and the ERP import), with the person's name.

**Who:** sales, manager, admin, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `stock_id` | path | string (uuid) | yes |  |
| `limit` | query | integer | no | ≥ 1; ≤ 500; default `100` |

**Response 200:** list of `StockChangeOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "at": "2026-12-15T09:00:00+04:00",
    "action": "<action>",
    "actor_type": "<actor_type>",
    "actor_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "actor_name": "<actor_name>",
    "before": {},
    "after": {}
  }
]
```

</details>

**Response 4XX:** `Problem`

---

### users

#### `GET /v1/users`

§20.11 users and roles: every staff member with MFA enrolment and lock state.

**Who:** admin, manager, md

**Response 200:** list of `UserAdminOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "email": "qa.buyer@example.com",
    "full_name": "<full_name>",
    "role": "<role>",
    "phone_e164": "+971500000001",
    "is_active": false,
    "is_away": false,
    "languages": [
      "en"
    ],
    "countries": [
      "<countries>"
    ],
    "category_codes": [
      "<category_codes>"
    ],
    "alert_channels": [
      "<alert_channels>"
    ],
    "backup_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "totp_enrolled": false,
    "locked": false,
    "temp_password_expires_at": "2026-12-15T09:00:00+04:00",
    "telegram_linked": false
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/users`

Admin, manager or MD (MFA): a new staff user; the one-time password in the answer is shown once. 21 Dec (Hamthan): the manager has the admin's full power over staff accounts, an admin's included; only the MD creates an MD.

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Request body** (`application/json`): `UserCreateIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | min length 3; max length 320 |
| `full_name` | string | yes | min length 1; max length 200 |
| `role` | `md` \| `manager` \| `admin` \| `sales` \| `content_editor` | yes |  |
| `phone_e164` | string or null | no |  |
| `break_glass` | boolean | no | default `false` |

<details><summary>Example request</summary>

```json
{
  "email": "qa.buyer@example.com",
  "full_name": "<full_name>",
  "role": "md",
  "phone_e164": "+971500000001",
  "break_glass": false
}
```

</details>

**Response 201:** `UserCreatedOut`

<details><summary>Example response 201</summary>

```json
{
  "user": {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "email": "qa.buyer@example.com",
    "full_name": "<full_name>",
    "role": "<role>",
    "phone_e164": "+971500000001",
    "is_active": false,
    "is_away": false,
    "languages": [
      "en"
    ],
    "countries": [
      "<countries>"
    ],
    "category_codes": [
      "<category_codes>"
    ],
    "alert_channels": [
      "<alert_channels>"
    ],
    "telegram_linked": false
  },
  "temporary_password": "<temporary_password>"
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/users/backups`

§9.3 / BE-12: who can cover the caller's deals while they are away: the active salespeople and managers (the rule `PUT /v1/users/{id}/availability` checks), never the caller; for any signed-in staff member, so a salesperson picks a backup without the users list (admin, manager and MD only).

**Who:** sales, manager, admin, md

**Response 200:** list of `BackupOut`

<details><summary>Example response 200</summary>

```json
[
  {
    "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
    "full_name": "<full_name>",
    "role": "<role>"
  }
]
```

</details>

**Response 4XX:** `Problem`

---

#### `PATCH /v1/users/{user_id}`

Admin (MFA): role, active flag, phone, languages / countries / categories for assignment (§9), alert channels.

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `user_id` | path | string (uuid) | yes |  |

**Request body** (`application/json`): `UserPatchIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `full_name` | string or null | no |  |
| `role` | `md` \| `manager` \| `admin` \| `sales` \| `content_editor` or null | no |  |
| `phone_e164` | string or null | no |  |
| `is_active` | boolean or null | no |  |
| `languages` | list of string or null | no |  |
| `countries` | list of string or null | no |  |
| `category_codes` | list of string or null | no |  |
| `alert_channels` | list of `whatsapp` \| `email` \| `call` \| `in_app` \| `browser` or null | no |  |

<details><summary>Example request</summary>

```json
{
  "full_name": "<full_name>",
  "role": "md",
  "phone_e164": "+971500000001",
  "is_active": false,
  "languages": [
    "en"
  ],
  "countries": [
    "<countries>"
  ],
  "category_codes": [
    "<category_codes>"
  ],
  "alert_channels": [
    "whatsapp"
  ]
}
```

</details>

**Response 200:** `UserAdminOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "email": "qa.buyer@example.com",
  "full_name": "<full_name>",
  "role": "<role>",
  "phone_e164": "+971500000001",
  "is_active": false,
  "is_away": false,
  "languages": [
    "en"
  ],
  "countries": [
    "<countries>"
  ],
  "category_codes": [
    "<category_codes>"
  ],
  "alert_channels": [
    "<alert_channels>"
  ],
  "backup_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "totp_enrolled": false,
  "locked": false,
  "temp_password_expires_at": "2026-12-15T09:00:00+04:00",
  "telegram_linked": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/users/{user_id}/reset-mfa`

A lost authenticator: sessions end; the person signs in with an email code and enrols again.

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `user_id` | path | string (uuid) | yes |  |

**Response 200:** `UserAdminOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "email": "qa.buyer@example.com",
  "full_name": "<full_name>",
  "role": "<role>",
  "phone_e164": "+971500000001",
  "is_active": false,
  "is_away": false,
  "languages": [
    "en"
  ],
  "countries": [
    "<countries>"
  ],
  "category_codes": [
    "<category_codes>"
  ],
  "alert_channels": [
    "<alert_channels>"
  ],
  "backup_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "totp_enrolled": false,
  "locked": false,
  "temp_password_expires_at": "2026-12-15T09:00:00+04:00",
  "telegram_linked": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/users/{user_id}/unlock`

Admin (MFA): lift a lock-out after too many wrong passwords or codes (the whole account and every PC locked out of it).

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `user_id` | path | string (uuid) | yes |  |

**Response 200:** `UserAdminOut`

<details><summary>Example response 200</summary>

```json
{
  "id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "email": "qa.buyer@example.com",
  "full_name": "<full_name>",
  "role": "<role>",
  "phone_e164": "+971500000001",
  "is_active": false,
  "is_away": false,
  "languages": [
    "en"
  ],
  "countries": [
    "<countries>"
  ],
  "category_codes": [
    "<category_codes>"
  ],
  "alert_channels": [
    "<alert_channels>"
  ],
  "backup_user_id": "0195f0c2-7a3e-7c41-9b1d-2f4e6a8c0d12",
  "totp_enrolled": false,
  "locked": false,
  "temp_password_expires_at": "2026-12-15T09:00:00+04:00",
  "telegram_linked": false
}
```

</details>

**Response 4XX:** `Problem`

---

#### `GET /v1/users/{user_id}/lockouts`

#274 (16 Dec): the PCs with wrong passwords or codes on this account (locked ones first) and the account-wide lock, for the Users screen. `POST /users/{id}/unlock` clears them all.

**Who:** admin, manager, md

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `user_id` | path | string (uuid) | yes |  |

**Response 200:** `LockoutsOut`

<details><summary>Example response 200</summary>

```json
{
  "account_locked_until": "2026-12-15T09:00:00+04:00",
  "pcs": [
    {
      "ip": "<ip>",
      "failures": 1,
      "locked": false,
      "seconds_left": 1
    }
  ]
}
```

</details>

**Response 4XX:** `Problem`

---

#### `POST /v1/users/{user_id}/one-time-password`

#280 (16 Dec), #334 (17 Dec): a new one-time password for 24 hours (shown once), by the admin, the manager or the MD at any time. The person's sessions end; they choose their own password at the next sign-in. Nobody issues one for themselves (change password, or Forgot password by email); only the MD for the MD. 21 Dec: the manager also for the admin account.

**Who:** admin, manager, md (the two-step sign-in, `mfa=true`: the authenticator app or the email code, #333)

**Parameters**

| Name | In | Type | Required | Notes |
|---|---|---|---|---|
| `user_id` | path | string (uuid) | yes |  |

**Response 200:** `PasswordIssuedOut`

<details><summary>Example response 200</summary>

```json
{
  "temporary_password": "<temporary_password>",
  "expires_at": "2026-12-15T09:00:00+04:00"
}
```

</details>

**Response 4XX:** `Problem`

---

## CRM endpoint reference: data shapes

### `AiToggleIn`

Pause the AI (any reason) or resume it. A deal paused for `opt_out` cannot be resumed here: the AI may never remove a stop (§8.1 step 6); only a fresh, logged consent from the buyer lifts it.

| Field | Type | Required | Notes |
|---|---|---|---|
| `enabled` | boolean | yes |  |
| `reason` | `human_takeover` \| `md_takeover` \| `opt_out` \| `exception` | no | default `"human_takeover"` |

### `AnswerIn`

#376 (26 Dec): the answer to the buyer's question. `tell_buyer` false: the salesperson told them already, so the AI sends nothing (it still knows the answer).

| Field | Type | Required | Notes |
|---|---|---|---|
| `answer` | string | yes | min length 1; max length 1000 |
| `tell_buyer` | boolean | no | default `true` |

### `AppliedOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `products_created` | integer | yes |  |
| `products_updated` | integer | yes |  |
| `price_lists_changed` | integer | yes |  |
| `categories_changed` | integer | yes |  |
| `website_drafts` | integer | yes |  |

### `ApprovalBrief`

#218 (16 Dec): one approval step of a version on the quotes page, with the people's names. 28 Dec: who it waits for (`assigned_user_name`) and until when, for every role.

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `kind` | string | yes |  |
| `status` | string | yes |  |
| `reason` | `below_minimum` \| `no_catalogue_price` or null | no |  |
| `required_role` | string | yes |  |
| `assigned_user_id` | string (uuid) or null | no |  |
| `assigned_user_name` | string or null | no |  |
| `submitted_at` | string (date-time) | yes |  |
| `deadline_at` | string (date-time) | yes |  |
| `decided_by` | string (uuid) or null | no |  |
| `decided_by_name` | string or null | no |  |
| `decided_at` | string (date-time) or null | no |  |
| `decision_note` | string or null | no |  |

### `ApprovalOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `quote_version_id` | string (uuid) | yes |  |
| `kind` | string | yes |  |
| `reason` | `below_minimum` \| `no_catalogue_price` or null | no |  |
| `required_role` | string | yes |  |
| `assigned_user_id` | string (uuid) or null | yes |  |
| `approver_user_id` | string (uuid) or null | no |  |
| `status` | string | yes |  |
| `submitted_at` | string (date-time) | yes |  |
| `deadline_at` | string (date-time) | yes |  |
| `decided_by` | string (uuid) or null | yes |  |
| `decided_at` | string (date-time) or null | yes |  |
| `decision_note` | string or null | yes |  |
| `assigned_user_name` | string or null | no |  |
| `approver_name` | string or null | no |  |
| `decided_by_name` | string or null | no |  |

### `AskManagerIn`

27 Dec: the salesperson asks the manager for help on an open request; what they need, if anything.

| Field | Type | Required | Notes |
|---|---|---|---|
| `note` | string or null | no |  |

### `AvailabilityIn`

§9.3 away / holiday and the backup who covers.

| Field | Type | Required | Notes |
|---|---|---|---|
| `is_away` | boolean | yes |  |
| `backup_user_id` | string (uuid) or null | no |  |

### `BackupOut`

BE-12 (19 Dec, the frontend team): a colleague who can cover a salesperson's deals while they are away (§9.3); only what the "who covers me" list needs.

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `full_name` | string | yes |  |
| `role` | string | yes |  |

### `BankIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `account_name` | string or null | no |  |
| `bank_name` | string or null | no |  |
| `iban` | string or null | no |  |
| `swift` | string or null | no |  |

### `BestSeller`

BE-25: one product on the final quotations of the deals won in the period.

| Field | Type | Required | Notes |
|---|---|---|---|
| `product_id` | string (uuid) or null | yes |  |
| `sku` | string or null | yes |  |
| `name` | string | yes |  |
| `deals` | integer | yes |  |
| `won_aed` | string | yes |  |

### `BuyerCard`

#180 (16 Dec): one card of the board by buyer: the buyer and their deals (one per product, #115), also those of a visitor who typed this buyer's phone or email (28 Dec: `same_as` on the deal says so). `identified` False: a website visitor we cannot reach yet ("Website visitor (not identified)").

| Field | Type | Required | Notes |
|---|---|---|---|
| `contact_id` | string (uuid) | yes |  |
| `name` | string or null | yes |  |
| `company` | `CompanyRef` or null | no |  |
| `phone` | string or null | no |  |
| `email` | string or null | no |  |
| `confirmed` | boolean | no | default `false` |
| `identified` | boolean | no | default `false` |
| `last_activity_at` | string (date-time) | yes |  |
| `deals` | list of `DealSummary` | yes |  |

### `CallIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `client_key` | string | yes | min length 8; max length 80 |

### `CallOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `call_id` | string (uuid) | yes |  |

### `CategoryChangeOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `code` | string | yes |  |
| `is_new` | boolean | yes |  |
| `changes` | list of `FieldChangeOut` | yes |  |

### `ChallengeIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `challenge_token` | string | yes | min length 10; max length 200 |

### `ChallengeOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `challenge_token` | string | yes |  |
| `methods` | list of `totp` \| `email` | yes |  |
| `totp_enrolled` | boolean | yes |  |
| `expires_at` | string (date-time) | yes |  |

### `ChangeRequestOut`

The §13.2 card: the buyer's words, what changes, the SLA timer. 28 Dec: `type` `price` is a price below the minimum (`ask`); `waits_for`: `team` (a person has to act), `buyer` (the AI asked for their yes) or `approval` (`revision` waits for its approval); `actions`: what the signed-in person may do about it.

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `deal_id` | string (uuid) | yes |  |
| `quote_version_id` | string (uuid) or null | yes |  |
| `type` | string | yes |  |
| `buyer_text` | string | yes |  |
| `buyer_text_en` | string or null | yes |  |
| `fields` | list of object | yes |  |
| `ai_notes` | string or null | yes |  |
| `status` | string | yes |  |
| `assigned_to` | string (uuid) or null | yes |  |
| `sla_due_at` | string (date-time) | yes |  |
| `escalated_at` | string (date-time) or null | yes |  |
| `resolved_version_id` | string (uuid) or null | yes |  |
| `decline_reason` | string or null | yes |  |
| `answer` | string or null | no |  |
| `created_at` | string (date-time) | yes |  |
| `buyer_name` | string or null | no |  |
| `buyer_identified` | boolean | no | default `false` |
| `buyer_confirmed` | boolean | no | default `false` |
| `company_name` | string or null | no |  |
| `title` | string | no | One name for the request: this page, the Inbox, the alerts default `""` |
| `assigned_to_name` | string or null | no | Who handles it; a salesperson can't look a colleague's name up |
| `deal_number` | string or null | no |  |
| `waits_for` | `team` \| `buyer` \| `approval` | no | default `"team"` |
| `waits_since` | string (date-time) or null | no |  |
| `ask` | `PriceAskOut` or null | no |  |
| `chat_before` | string or null | no | A question: our message before it |
| `ai_answer` | string or null | no | A question: what the AI answered the buyer |
| `asked_again` | integer | no | default `0` |
| `asked_again_at` | string (date-time) or null | no |  |
| `revision` | `RevisionBrief` or null | no |  |
| `actions` | list of `accept_price` \| `offer_price` \| `decline_price` \| `confirm_answer` \| `answer` \| `approve` \| `revise` \| `make_quotation` \| `decline` \| `ask_manager` | no | default `[]` |

### `ChannelAccountIn`

A new channel account. The CHECK lists of automation.channel_accounts are checked here first, so a bad value is a 422 with the field named rather than a database error.

| Field | Type | Required | Notes |
|---|---|---|---|
| `channel` | `whatsapp` \| `email` \| `telegram` | yes |  |
| `provider` | `meta_cloud` \| `stalwart` \| `ses` \| `telegram_bot` | yes |  |
| `external_account_id` | string | yes | min length 1; max length 200 |
| `display_name` | string | yes | min length 1; max length 200 |
| `address` | string | yes | min length 1; max length 320 |
| `purpose` | `customer` \| `internal_alerts` | no | default `"customer"` |
| `secret_ref` | string | yes | min length 1; max length 500 |
| `status` | `active` \| `disabled` \| `pending_verification` | no | default `"active"` |
| `region` | string or null | no |  |
| `countries` | list of string | no | max items 250 |
| `is_default` | boolean | no | default `false` |

### `ChannelAccountOut`

A company sending identity as the admin sees it (never the secret, never where it is kept).

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `channel` | string | yes |  |
| `provider` | string | yes |  |
| `external_account_id` | string | yes |  |
| `display_name` | string | yes |  |
| `address` | string | yes |  |
| `purpose` | string | yes |  |
| `status` | string | yes |  |
| `region` | string or null | yes |  |
| `countries` | list of string | yes |  |
| `is_default` | boolean | yes |  |
| `created_at` | string (date-time) | yes |  |

### `ChannelAccountPatch`

| Field | Type | Required | Notes |
|---|---|---|---|
| `display_name` | string or null | no |  |
| `region` | string or null | no |  |
| `countries` | list of string or null | no |  |
| `is_default` | boolean or null | no |  |
| `status` | `active` \| `disabled` or null | no |  |

### `ChannelSwitchIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `off` | boolean | yes |  |

### `CheckedLine`

One line as the quotation would say it. `reason`: why the manager approves its price first.

| Field | Type | Required | Notes |
|---|---|---|---|
| `line_no` | integer | yes |  |
| `description` | string | yes |  |
| `quantity` | string | yes |  |
| `unit` | string | yes |  |
| `pieces_per_unit` | integer | yes |  |
| `unit_price` | string | yes |  |
| `line_total` | string | yes |  |
| `line_type` | string | no | default `"product"` |
| `reason` | `below_minimum` \| `no_catalogue_price` or null | no |  |

### `ClaimDetailsIn`

#297 step 3: "these details now belong to a new buyer". At least one address, and a note of what happened (kept on the old buyer with the expired detail).

| Field | Type | Required | Notes |
|---|---|---|---|
| `phone` | string or null | no |  |
| `email` | string or null | no |  |
| `telegram_chat_id` | string or null | no |  |
| `note` | string | yes | min length 3; max length 500 |

### `CodeIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `challenge_token` | string | yes | min length 10; max length 200 |
| `code` | string | yes | min length 6; max length 10 |

### `CompanyOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `saved` | object | yes |  |
| `printed` | object | yes |  |
| `has_logo` | boolean | yes |  |

### `CompanyRef`

CRM-15: the buyer's company named on the deal page and the contact (SRS §20 item 4 "buyer and company"); the full record is on Contacts > Companies.

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `name` | string | yes |  |

### `CompanyRow`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `name` | string | yes |  |
| `country_code` | string or null | yes |  |
| `city` | string or null | yes |  |
| `customer_type` | string or null | yes |  |
| `vat_trn` | string or null | yes |  |
| `website` | string or null | yes |  |
| `notes` | string or null | yes |  |
| `created_at` | string (date-time) | yes |  |

### `ConfirmAnswerIn`

28 Dec: "The answer is right"; `tell_buyer` false: the AI sends no message about it.

| Field | Type | Required | Notes |
|---|---|---|---|
| `tell_buyer` | boolean | no | default `true` |

### `ContactDetailRow`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `full_name` | string or null | yes |  |
| `designation` | string or null | yes |  |
| `company_id` | string (uuid) or null | yes |  |
| `phone_e164` | string or null | yes |  |
| `whatsapp_e164` | string or null | yes |  |
| `email` | string or null | yes |  |
| `preferred_channel` | string or null | yes |  |
| `language` | string | yes |  |
| `timezone` | string | yes |  |
| `phone_status` | string | yes |  |
| `source` | string | yes |  |
| `created_at` | string (date-time) | yes |  |
| `telegram_chat_id` | string or null | no |  |
| `company` | `CompanyRef` or null | no |  |
| `confirmed` | boolean | no | default `false` |
| `confirmed_at` | string (date-time) or null | no |  |
| `expired_details` | list of `ExpiredDetailOut` | no | default `[]` |
| `same_as` | `SavedBuyerRef` or null | no |  |
| `visitors` | list of `VisitorOut` | no | default `[]` |

### `ContactEditIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `full_name` | string or null | no |  |
| `designation` | string or null | no |  |
| `company_id` | string (uuid) or null | no |  |
| `preferred_channel` | `whatsapp` \| `email` \| `phone` \| `telegram` or null | no |  |
| `language` | string or null | no |  |
| `timezone` | string or null | no |  |
| `phone` | string or null | no |  |
| `email` | string or null | no |  |
| `telegram_chat_id` | string or null | no |  |
| `note` | string or null | no |  |

### `ContactOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `full_name` | string or null | yes |  |
| `phone_e164` | string or null | yes |  |
| `whatsapp_e164` | string or null | yes |  |
| `email` | string or null | yes |  |
| `preferred_channel` | string or null | yes |  |
| `language` | string | yes |  |
| `timezone` | string | yes |  |
| `phone_status` | string | no | default `"unknown"` |
| `phone_status_at` | string (date-time) or null | no |  |
| `whatsapp_profile_name` | string or null | no |  |
| `company_id` | string (uuid) or null | no |  |
| `company` | `CompanyRef` or null | no |  |
| `telegram_chat_id` | string or null | no |  |
| `confirmed` | boolean | no | default `false` |
| `confirmed_at` | string (date-time) or null | no |  |
| `same_as` | `SavedBuyerRef` or null | no |  |

### `ContactRow`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `full_name` | string or null | yes |  |
| `designation` | string or null | yes |  |
| `company_id` | string (uuid) or null | yes |  |
| `phone_e164` | string or null | yes |  |
| `whatsapp_e164` | string or null | yes |  |
| `email` | string or null | yes |  |
| `preferred_channel` | string or null | yes |  |
| `language` | string | yes |  |
| `timezone` | string | yes |  |
| `phone_status` | string | yes |  |
| `source` | string | yes |  |
| `created_at` | string (date-time) | yes |  |
| `telegram_chat_id` | string or null | no |  |
| `company` | `CompanyRef` or null | no |  |
| `confirmed` | boolean | no | default `false` |
| `confirmed_at` | string (date-time) or null | no |  |

### `DashboardSummary`

| Field | Type | Required | Notes |
|---|---|---|---|
| `deals_by_stage` | map of integer | yes |  |
| `open_pipeline_aed` | string | yes |  |
| `approvals_pending` | integer | yes |  |
| `approvals_overdue` | integer | yes |  |
| `open_tasks` | integer | yes |  |
| `ai_paused_deals` | integer | yes |  |
| `materials` | list of `FreshnessOut` or null | no |  |

### `DealDetail`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `number` | string | yes |  |
| `stage` | `DealStage` | yes |  |
| `ai_enabled` | boolean | yes |  |
| `ai_paused_reason` | string or null | yes |  |
| `currency` | string | yes |  |
| `concessions_used` | integer | yes |  |
| `next_action_at` | string (date-time) or null | yes |  |
| `owner_user_id` | string (uuid) or null | yes |  |
| `taken_over_by` | string (uuid) or null | no |  |
| `opted_out_at` | string (date-time) or null | no |  |
| `version` | integer | yes |  |
| `updated_at` | string (date-time) | yes |  |
| `created_at` | string (date-time) or null | no |  |
| `quotation_in_progress` | boolean | no | default `false` |
| `manager_approval` | `waiting` \| `approved` or null | no |  |
| `contact_id` | string (uuid) or null | no |  |
| `buyer_name` | string or null | no |  |
| `buyer_confirmed` | boolean | no | default `false` |
| `buyer_identified` | boolean | no | default `false` |
| `same_as` | `SavedBuyerRef` or null | no |  |
| `products` | list of string | no |  |
| `company_name` | string or null | no |  |
| `value` | string or null | no |  |
| `value_currency` | string or null | no |  |
| `last_message` | string or null | no |  |
| `last_message_at` | string (date-time) or null | no |  |
| `messages` | integer or null | no |  |
| `contact` | `ContactOut` | yes |  |
| `requirements` | list of `RequirementOut` | yes |  |
| `missing_fields` | list of string | yes |  |
| `lost_reason` | string or null | yes |  |
| `lost_note` | string or null | yes |  |
| `ai_summary` | string or null | no |  |
| `ai_summary_at` | string (date-time) or null | no |  |
| `personal_contact_shared_at` | string (date-time) or null | no |  |
| `followups_paused_at` | string (date-time) or null | no |  |
| `auto_refresh_quote` | boolean | no | default `false` |
| `taken_over_channels` | list of string | no | default `[]` |
| `open_request` | `special_price` \| `change_request` \| `review` or null | no |  |
| `qualification` | `basic` \| `full` or null | no |  |
| `next_stages` | list of `DealStage` | no | default `[]` |

### `DealStage`

One of: `NEW`, `QUALIFIED`, `QUOTATION`, `NEGOTIATION`, `READY_TO_CLOSE`, `WON`, `LOST`

### `DealSummary`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `number` | string | yes |  |
| `stage` | `DealStage` | yes |  |
| `ai_enabled` | boolean | yes |  |
| `ai_paused_reason` | string or null | yes |  |
| `currency` | string | yes |  |
| `concessions_used` | integer | yes |  |
| `next_action_at` | string (date-time) or null | yes |  |
| `owner_user_id` | string (uuid) or null | yes |  |
| `taken_over_by` | string (uuid) or null | no |  |
| `opted_out_at` | string (date-time) or null | no |  |
| `version` | integer | yes |  |
| `updated_at` | string (date-time) | yes |  |
| `created_at` | string (date-time) or null | no |  |
| `quotation_in_progress` | boolean | no | default `false` |
| `manager_approval` | `waiting` \| `approved` or null | no |  |
| `contact_id` | string (uuid) or null | no |  |
| `buyer_name` | string or null | no |  |
| `buyer_confirmed` | boolean | no | default `false` |
| `buyer_identified` | boolean | no | default `false` |
| `same_as` | `SavedBuyerRef` or null | no |  |
| `products` | list of string | no |  |
| `company_name` | string or null | no |  |
| `value` | string or null | no |  |
| `value_currency` | string or null | no |  |
| `last_message` | string or null | no |  |
| `last_message_at` | string (date-time) or null | no |  |
| `messages` | integer or null | no |  |

### `DebugWindowOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `open` | string | yes |  |
| `all_until` | string or null | yes |  |
| `deals` | map of string | yes |  |
| `set_by` | string or null | yes |  |

### `DecisionIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `decision` | `approve` \| `reject` \| `correct` | yes |  |
| `note` | string or null | no |  |

### `DeclineIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `reason` | string | yes | min length 1; max length 1000 |

### `DeletedDetailOut`

#199 (16 Dec): one deleted record in full: what it was, who deleted it, when, why, and its history.

| Field | Type | Required | Notes |
|---|---|---|---|
| `kind` | `deal` \| `requirement` \| `contact` \| `company` \| `product` \| `task` \| `user` | yes |  |
| `id` | string (uuid) | yes |  |
| `label` | string | yes |  |
| `deleted_at` | string (date-time) | yes |  |
| `deleted_by` | string or null | yes |  |
| `deleted_by_name` | string or null | yes |  |
| `reason` | string or null | yes |  |
| `how` | string | yes |  |
| `details` | object | yes |  |
| `history` | list of `HistoryOut` | yes |  |

### `DeletedOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `kind` | `deal` \| `requirement` \| `contact` \| `company` \| `product` \| `task` \| `user` | yes |  |
| `id` | string (uuid) | yes |  |
| `label` | string | yes |  |
| `deleted_at` | string (date-time) | yes |  |
| `deleted_by` | string or null | yes |  |
| `deleted_by_name` | string or null | yes |  |
| `reason` | string or null | yes |  |
| `how` | string | yes |  |

### `DeletedResult`

| Field | Type | Required | Notes |
|---|---|---|---|
| `kind` | `deal` \| `requirement` \| `contact` \| `company` \| `product` \| `task` \| `user` | yes |  |
| `id` | string (uuid) | yes |  |
| `deleted` | boolean | yes |  |

### `EraseIn`

#124: what the buyer said when asking for their data to be deleted (kept with the stop record).

| Field | Type | Required | Notes |
|---|---|---|---|
| `words` | string | yes | min length 1; max length 2000 |

### `ErpCostOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `sku` | string | yes |  |
| `part_no` | string or null | yes |  |
| `description` | string | yes |  |
| `brand` | string or null | yes |  |
| `packing` | string | yes |  |
| `unit` | string | yes |  |
| `cost_per_pack` | string | yes |  |
| `cost_per_unit` | string | yes |  |
| `stock` | string | yes |  |
| `stock_value` | string | yes |  |
| `lowest_minimum` | string or null | yes |  |
| `below_cost` | boolean | yes |  |
| `imported_at` | string (date-time) | yes |  |
| `imported_by` | string | yes |  |
| `pieces_per_unit` | integer | no | default `1` |

### `ErpCostsOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `ErpCostOut` | yes |  |
| `stock_value` | string | yes |  |
| `below_cost` | integer | yes |  |

### `ErpImportOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `rows` | integer | yes |  |
| `created` | integer | yes |  |
| `updated` | integer | yes |  |
| `rekeyed` | integer | yes |  |
| `for_sale` | integer | yes |  |
| `not_for_sale` | integer | yes |  |
| `missing_now_zero` | integer | yes |  |
| `costs_changed` | integer | yes |  |
| `linked_to_website` | integer | yes |  |
| `website_products_known` | boolean | yes |  |
| `unlinked` | list of `UnlinkedOut` | yes |  |
| `link_warnings` | list of string | yes |  |
| `errors` | list of string | yes |  |
| `saved` | boolean | yes |  |
| `cms_products_updated` | integer | no | default `0` |
| `no_category` | integer | no | default `0` |
| `no_category_rows` | list of string | no | default `[]` |
| `cms_new_products` | integer | no | default `0` |
| `website_not_in_erp` | list of string | no | default `[]` |

### `ErpItemOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `sku` | string | yes |  |
| `part_no` | string or null | yes |  |
| `description` | string | yes |  |
| `brand` | string or null | yes |  |
| `packing` | string or null | yes |  |
| `unit` | string | yes |  |
| `for_sale` | boolean | yes |  |
| `for_sale_override` | boolean or null | yes |  |
| `cms_product_id` | string or null | yes |  |
| `link_warning` | string or null | yes |  |
| `link_manual` | boolean | yes |  |
| `stock` | string or null | yes |  |
| `category` | string or null | no |  |
| `excel` | map of string | no | default `{}` |

### `ExpiredDetailOut`

#216 / #297: a phone, email or Telegram id taken off this buyer, with the reason staff gave.

| Field | Type | Required | Notes |
|---|---|---|---|
| `kind` | string | yes |  |
| `value` | string or null | yes |  |
| `note` | string | yes |  |
| `new_contact_id` | string (uuid) or null | yes |  |
| `by_user_id` | string (uuid) or null | yes |  |
| `at` | string (date-time) | yes |  |

### `ExpiringQuoteOut`

#212: a sent quotation this upload would make outdated. A list-price one expires at once and its re-quote is drafted (#131); a negotiated one keeps its own end date (`negotiated`, #130).

| Field | Type | Required | Notes |
|---|---|---|---|
| `deal_id` | string (uuid) | yes |  |
| `deal_number` | string | yes |  |
| `version_id` | string (uuid) | yes |  |
| `version_no` | integer | yes |  |
| `changed_lines` | list of string | yes |  |
| `direction` | string | yes |  |
| `negotiated` | boolean | yes |  |

### `FieldChangeOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `field` | string | yes |  |
| `before` | any | yes |  |
| `after` | any | yes |  |

### `FlagIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `enabled` | boolean | yes |  |

### `FlagOut`

§20.11 a feature switch as the Settings screen shows it (D14: v2 features stay off in v1). #264 (16 Dec): with what it does and its default.

| Field | Type | Required | Notes |
|---|---|---|---|
| `key` | string | yes |  |
| `enabled` | boolean | yes |  |
| `updated_at` | string (date-time) | yes |  |
| `purpose` | string | no | default `""` |
| `default` | boolean | no | default `false` |

### `ForSaleIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `for_sale` | boolean or null | yes |  |

### `FreshnessOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `material_code` | string | yes |  |
| `days_since_approval` | integer or null | yes |  |
| `level` | `ok` \| `warn` \| `block` | yes |  |

### `FxIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `currency` | string | yes | pattern `^[A-Z]{3}$` |
| `rate_to_aed` | number or string | yes |  |
| `as_of` | string (date) | yes |  |

### `FxRow`

| Field | Type | Required | Notes |
|---|---|---|---|
| `currency` | string | yes |  |
| `rate_to_aed` | string | yes |  |
| `as_of` | string (date) | yes |  |
| `source` | string | yes |  |

### `HistoryOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `action` | string | yes |  |
| `at` | string (date-time) | yes |  |
| `actor` | string | yes |  |
| `actor_name` | string or null | no |  |
| `before` | object or null | yes |  |
| `after` | object or null | yes |  |

### `ImportOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `saved` | integer | yes |  |
| `errors` | list of `RowErrorOut` | yes |  |
| `dry_run` | boolean | no | default `false` |
| `big_change_pct` | string or null | no |  |
| `needs_confirm` | boolean | no | default `false` |
| `tiers` | list of `TierMoveOut` | no | default `[]` |
| `expiring_quotes` | list of `ExpiringQuoteOut` | no | default `[]` |

### `ImportRunOut`

#288: one upload in the import history.

| Field | Type | Required | Notes |
|---|---|---|---|
| `kind` | string | yes |  |
| `at` | string (date-time) | yes |  |
| `by` | string | yes |  |
| `by_name` | string or null | yes |  |
| `file_name` | string or null | yes |  |
| `rows` | integer or null | yes |  |
| `created` | integer or null | yes |  |
| `updated` | integer or null | yes |  |
| `errors` | integer | yes |  |
| `cms_drafts` | integer or null | yes |  |
| `details` | object | yes |  |

### `InboxItemOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `kind` | string | yes |  |
| `ref_id` | string | yes |  |
| `deal_id` | string (uuid) | yes |  |
| `deal_number` | string | yes |  |
| `title` | string | yes |  |
| `due_at` | string (date-time) or null | yes |  |
| `created_at` | string (date-time) | yes |  |
| `overdue` | boolean | yes |  |
| `title_en` | string or null | no |  |
| `buyer_name` | string or null | no |  |
| `buyer_identified` | boolean | no | default `false` |
| `buyer_confirmed` | boolean | no | default `false` |
| `company_name` | string or null | no |  |

### `IssueOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `sheet` | string | yes |  |
| `row` | integer | yes |  |
| `column` | string | yes |  |
| `message` | string | yes |  |

### `KillSwitchIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `level` | `off` \| `marketing` \| `calls` \| `text_only` \| `hold` | yes |  |

### `KillSwitchOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `level` | `off` \| `marketing` \| `calls` \| `text_only` \| `hold` | yes |  |
| `marketing_stopped` | boolean | yes |  |
| `calls_stopped` | boolean | yes |  |
| `voice_stopped` | boolean | yes |  |
| `all_held` | boolean | yes |  |
| `channels` | map of boolean | no | default `{}` |

### `LanguageOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `language` | string | yes |  |
| `status` | string | yes |  |
| `text` | string or null | yes |  |

### `LineCostOut`

MD only.

| Field | Type | Required | Notes |
|---|---|---|---|
| `line_no` | integer | yes |  |
| `material_rate` | string | yes |  |
| `kg_per_1000` | string | yes |  |
| `yield_pct` | string | yes |  |
| `production_per_1000` | string | yes |  |
| `packaging_per_1000` | string | yes |  |
| `freight_per_1000` | string | yes |  |
| `unit_cost` | string | yes |  |
| `markup_pct` | string | yes |  |
| `markup_min_pct` | string | yes |  |
| `markup_max_pct` | string | yes |  |

### `LineEditIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `line_no` | integer | yes | ≥ 1.0 |
| `unit_price` | number or string or null | no |  |
| `quantity` | number or string or null | no |  |

### `LockoutsOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `account_locked_until` | string (date-time) or null | yes |  |
| `pcs` | list of `PcLockoutOut` | yes |  |

### `LoginIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | min length 3; max length 320 |
| `password` | string | yes | min length 1; max length 256 |

### `ManagerBoard`

| Field | Type | Required | Notes |
|---|---|---|---|
| `period_from` | string (date) | yes |  |
| `period_to` | string (date) | yes |  |
| `salespeople` | list of `SalespersonBoard` | yes |  |
| `below_minimum_requests` | integer | yes |  |
| `change_requests_by_type` | map of integer | yes |  |
| `sla_breaches` | integer | yes |  |
| `price_list_changes` | integer | yes |  |
| `opted_out` | integer | yes |  |
| `opt_out_reasons` | map of integer | yes |  |
| `minimum_reach` | `MinimumReach` or null | no |  |
| `previous` | `ManagerBoard` or null | no |  |

### `ManagerOfferIn`

The price the manager or the MD approves; `quantity`: what it is for (28 Dec; left out: the quantity discussed now). Both in the quotation line's own units.

| Field | Type | Required | Notes |
|---|---|---|---|
| `unit_price` | number or string | yes |  |
| `quantity` | number or string or null | no |  |
| `resume_ai` | boolean | no | default `true` |

### `ManagerStepOut`

28 Dec (Hamthan, fix.md 44): the manager's part of a quotation, for the box above it that the salesperson, the manager and the MD all see. `waiting`: it waits for the manager; `approved`: the price is approved and the salesperson approves the quotation now; `sent`: the manager approved the quotation itself and it goes to the buyer; `correction` and `rejected`: with the manager's `note`.

| Field | Type | Required | Notes |
|---|---|---|---|
| `state` | `waiting` \| `approved` \| `sent` \| `correction` \| `rejected` | yes |  |
| `made` | `manual` \| `revised` \| `final` \| `first` | yes | manual, revised, final or first: how the quotation is named |
| `reason` | `below_minimum` \| `no_catalogue_price` or null | no |  |
| `reason_text` | string or null | no |  |
| `manager_id` | string (uuid) or null | yes |  |
| `manager_name` | string | yes |  |
| `manager_role` | string | yes |  |
| `asked_by` | string (uuid) or null | no | Who made the quotation; null: the system |
| `asked_by_name` | string or null | no |  |
| `at` | string (date-time) | yes | When it was asked (waiting) or decided |
| `due_at` | string (date-time) or null | no |  |
| `note` | string or null | no |  |

### `ManualDealIn`

#103: a deal entered by hand. A product description and a phone or email are enough.

| Field | Type | Required | Notes |
|---|---|---|---|
| `product_text` | string | yes | min length 1; max length 500 |
| `phone` | string or null | no |  |
| `email` | string or null | no |  |
| `name` | string or null | no |  |
| `company` | string or null | no |  |
| `product_sku` | string or null | no | the catalogue code, if known |
| `quantity` | number or string or null | no |  |
| `unit` | string or null | no | what `quantity` counts: `pcs`, `units` (the item's packing) or `kg`; left out, it is read as the item's units (#362) |
| `delivery_country` | string or null | no |  |
| `delivery_city` | string or null | no |  |

### `ManualLineIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `description` | string | yes | min length 1; max length 500 |
| `quantity` | number or string | yes |  |
| `unit_price` | number or string | yes |  |
| `unit` | string | no | default `"pcs"` |
| `product_id` | string (uuid) or null | no |  |
| `pieces_per_unit` | integer or null | no |  |

### `ManualQuoteIn`

D8: the salesperson prices a custom, printed or unpriced item by hand. 28 Dec (fix.md 39): with its delivery terms, place and freight. Send each line's `product_id`: a price at or above the item's minimum then needs no manager (#209). Send the `currency` the prices are typed in too: the buyer may have asked for dollars while the form still showed dirhams.

| Field | Type | Required | Notes |
|---|---|---|---|
| `lines` | list of `ManualLineIn` | yes | min items 1 |
| `base_version_id` | string (uuid) or null | no | The newest version when the form was opened. 409 `old_version` when another one was made since (28 Dec) |
| `order_key` | string or null | no | The `order_key` the form was opened with. 409 `old_version` when the buyer or a colleague changed the order since (29 Dec) |
| `delivery_time_text` | string or null | no | A date or a number of days (28 Dec), else 422 `delivery_time_no_date` |
| `delivery_place` | string or null | no |  |
| `incoterm` | `EXW` \| `FCA` \| `FOB` \| `CFR` \| `CIF` \| `CPT` \| `CIP` \| `DAP` \| `DDP` or null | no | Left out: the company's standard term (EXW) |
| `freight` | number or string or null | no |  |
| `freight_description` | string or null | no |  |
| `buyer_note` | string or null | no |  |
| `currency` | string or null | no | AED or USD: what the prices are typed in. Left out: the deal's currency |

### `MdBoard`

| Field | Type | Required | Notes |
|---|---|---|---|
| `period_from` | string (date) | yes |  |
| `period_to` | string (date) | yes |  |
| `pipeline_aed_by_stage` | map of string | yes |  |
| `win_rate` | number or null | yes |  |
| `avg_discount_from_list` | number or null | yes |  |
| `deals_by_country` | map of integer | yes |  |
| `deals_by_category` | map of integer | yes |  |
| `deals_by_channel` | map of integer | yes |  |
| `top_buyers` | list of object | yes |  |
| `takeover_queue` | list of string (uuid) | yes |  |
| `won_deals` | integer | no | default `0` |
| `best_sellers` | list of `BestSeller` | no | default `[]` |
| `sales_by_hour` | list of `SalesPoint` | no | default `[]` |
| `sales_by_day` | list of `SalesPoint` | no | default `[]` |
| `sales_by_month` | list of `SalesPoint` | no | default `[]` |
| `escalated_count` | integer | no | default `0` |
| `website` | `WebsiteFigures` or null | no |  |
| `previous` | `MdBoard` or null | no |  |

### `MinimumReach`

D67 (#9): how quickly the AI's negotiations reach the lowest price (monitored for the manager).

| Field | Type | Required | Notes |
|---|---|---|---|
| `deals_negotiated` | integer | yes |  |
| `deals_at_minimum` | integer | yes |  |
| `avg_rounds_to_minimum` | number or null | yes |  |
| `avg_hours_to_minimum` | number or null | yes |  |

### `NoteIn`

BE-29: an internal note on a deal (staff only).

| Field | Type | Required | Notes |
|---|---|---|---|
| `text` | string | yes | min length 1; max length 4000 |

### `NotificationOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `kind` | string | yes |  |
| `title` | string | yes |  |
| `body` | string or null | yes |  |
| `deal_id` | string (uuid) or null | yes |  |
| `request_id` | string (uuid) or null | no | 28 Dec: the request it is about, to open it |
| `created_at` | string (date-time) | yes |  |
| `read_at` | string (date-time) or null | yes |  |

### `NotificationsOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `NotificationOut` | yes |  |
| `unread` | integer | yes |  |

### `OpenDebug`

| Field | Type | Required | Notes |
|---|---|---|---|
| `deal` | string or null | no | Deal id or number (e.g. D-2026-00042); empty = everything |
| `minutes` | integer | no | ≥ 1.0; ≤ 240.0; default `60` |

### `OptOutIn`

§8.1 step 4: a salesperson records a stop the buyer asked for in a conversation the buyer started (e.g. on a call). Add only: nobody removes a stop here (step 6).

| Field | Type | Required | Notes |
|---|---|---|---|
| `scope` | `all` \| `whatsapp` \| `email` \| `phone` \| `telegram` | no | default `"all"` |
| `words` | string | yes | what the buyer said, as close as possible min length 1; max length 2000 |
| `reason` | string or null | no | only a reason the buyer gave |

### `OrderOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `number` | string | yes |  |
| `deal_id` | string (uuid) | yes |  |
| `status` | string | yes |  |
| `final_quote_version_id` | string (uuid) | yes |  |
| `expected_reorder_date` | string (date) or null | no |  |

### `OrderRow`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `number` | string | yes |  |
| `deal_id` | string (uuid) | yes |  |
| `status` | string | yes |  |
| `production_started_on` | string (date) or null | yes |  |
| `ready_on` | string (date) or null | yes |  |
| `shipped_on` | string (date) or null | yes |  |
| `delivered_on` | string (date) or null | yes |  |
| `tracking_ref` | string or null | yes |  |
| `created_at` | string (date-time) | yes |  |
| `expected_reorder_date` | string (date) or null | no |  |
| `buyer_name` | string or null | no |  |
| `company_name` | string or null | no |  |
| `product` | string or null | no |  |
| `more_lines` | integer | no | default `0` |
| `quantity` | string or null | no |  |
| `unit` | string or null | no |  |
| `value` | string or null | no |  |
| `currency` | string or null | no |  |

### `OrderStatusIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `status` | `ready` \| `shipped` \| `delivered` \| `cancelled` | yes |  |
| `on_date` | string (date) or null | no |  |
| `tracking_ref` | string or null | no |  |

### `OutdatedQuoteOut`

D64 (#100): a sent quotation whose catalogue price changed since it was sent.

| Field | Type | Required | Notes |
|---|---|---|---|
| `deal_id` | string (uuid) | yes |  |
| `deal_number` | string | yes |  |
| `version_id` | string (uuid) | yes |  |
| `version_no` | integer | yes |  |
| `changed_lines` | list of string | yes |  |
| `direction` | `down` \| `up` \| `mixed` | yes |  |
| `negotiated` | boolean | yes |  |

### `PackingItemOut`

#283 (16 Dec): an ERP packing item (not for sale) whose description names the product's model.

| Field | Type | Required | Notes |
|---|---|---|---|
| `sku` | string | yes |  |
| `description` | string | yes |  |
| `brand` | string or null | yes |  |
| `packing` | string or null | yes |  |
| `category` | string or null | yes |  |

### `Page_ApprovalOut_`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `ApprovalOut` | yes |  |
| `next_cursor` | string or null | no |  |

### `Page_BuyerCard_`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `BuyerCard` | yes |  |
| `next_cursor` | string or null | no |  |

### `Page_CompanyRow_`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `CompanyRow` | yes |  |
| `next_cursor` | string or null | no |  |

### `Page_ContactRow_`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `ContactRow` | yes |  |
| `next_cursor` | string or null | no |  |

### `Page_DealSummary_`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `DealSummary` | yes |  |
| `next_cursor` | string or null | no |  |

### `Page_OrderRow_`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `OrderRow` | yes |  |
| `next_cursor` | string or null | no |  |

### `Page_TimelineOut_`

| Field | Type | Required | Notes |
|---|---|---|---|
| `items` | list of `TimelineOut` | yes |  |
| `next_cursor` | string or null | no |  |

### `PasswordChangeIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `current_password` | string | yes | min length 1; max length 256 |
| `new_password` | string | yes | min length 12; max length 256 |

### `PasswordIssuedOut`

#280: a new one-time password, shown once; it works until `expires_at` (24 hours).

| Field | Type | Required | Notes |
|---|---|---|---|
| `temporary_password` | string | yes |  |
| `expires_at` | string (date-time) | yes |  |

### `PaymentIn`

§15.1 / D20: the salesperson confirms the advance was received. Every detail is optional; an amount needs its currency. ARIFA-004: an unknown field (e.g. `received_on` for `paid_on`) is refused, never silently dropped.

| Field | Type | Required | Notes |
|---|---|---|---|
| `amount` | number or string or null | no |  |
| `currency` | string or null | no |  |
| `method` | string or null | no |  |
| `reference` | string or null | no |  |
| `paid_on` | string (date) or null | no |  |
| `note` | string or null | no |  |
| `proof_s3_key` | string or null | no |  |

### `PaymentOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `deal_id` | string (uuid) | yes |  |
| `amount` | string or null | yes |  |
| `currency` | string or null | yes |  |
| `method` | string or null | yes |  |
| `reference` | string or null | yes |  |
| `paid_on` | string (date) or null | yes |  |

### `PcLockoutOut`

#274: one PC (its IP address) with wrong passwords or codes on the account.

| Field | Type | Required | Notes |
|---|---|---|---|
| `ip` | string | yes |  |
| `failures` | integer | yes |  |
| `locked` | boolean | yes |  |
| `seconds_left` | integer | yes |  |

### `PreviewOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `token` | string | yes |  |
| `ok` | boolean | yes |  |
| `summary` | `SummaryOut` | yes |  |
| `errors` | list of `IssueOut` | yes |  |
| `warnings` | list of `IssueOut` | yes |  |
| `products` | list of `ProductChangeOut` | yes |  |
| `price_lists` | list of `TierChangeOut` | yes |  |
| `categories` | list of `CategoryChangeOut` | yes |  |

### `PriceAnswerIn`

28 Dec: the answer to a price request. `accept`: "Accept 300", with the figures the person saw (409 `ask_changed` when the buyer asked for another price meanwhile); false: "Set another price".

| Field | Type | Required | Notes |
|---|---|---|---|
| `unit_price` | number or string | yes |  |
| `quantity` | number or string or null | no |  |
| `accept` | boolean | no | default `false` |

### `PriceAskOut`

28 Dec: the figures of a price request, in the quotation line's own units (`pieces_per_unit` pieces in one unit; 1: sold by the piece or `unit`, e.g. kg). What the buyer asks, what is quoted now and our last offer.

| Field | Type | Required | Notes |
|---|---|---|---|
| `currency` | string | no | default `"AED"` |
| `product` | string or null | no |  |
| `unit` | string | no | default `"pcs"` |
| `pieces_per_unit` | integer | no | default `1` |
| `unit_price` | string or null | no | The buyer's price; null: only 'a better price' |
| `quantity` | string or null | no |  |
| `quoted_price` | string or null | no |  |
| `quoted_quantity` | string or null | no |  |
| `offer_price` | string or null | no | Our last price below the quotation's own |
| `offer_quantity` | string or null | no |  |

### `PriceTierIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `min_qty` | number or string | yes |  |
| `max_qty` | number or string or null | no |  |
| `list_price` | number or string | yes |  |
| `min_price` | number or string or null | no |  |
| `valid_from` | string (date-time) or null | no |  |

### `PriceTierOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `product_id` | string (uuid) | yes |  |
| `min_qty` | string | yes |  |
| `max_qty` | string or null | yes |  |
| `list_price` | string | yes |  |
| `min_price` | string or null | yes |  |
| `currency` | string | yes |  |
| `valid_from` | string (date-time) | yes |  |
| `pieces_per_unit` | integer | no | default `1` |
| `status` | `current` \| `scheduled` \| `superseded` or null | no |  |
| `warning` | string or null | no |  |

### `PriceTierPatch`

| Field | Type | Required | Notes |
|---|---|---|---|
| `min_qty` | number or string or null | no |  |
| `max_qty` | number or string or null | no |  |
| `list_price` | number or string or null | no |  |
| `min_price` | number or string or null | no |  |
| `valid_from` | string (date-time) or null | no |  |

### `Problem`

RFC 9457 problem details. A refused business rule (422) also carries `reason` (a stable code the screen can switch on) and sometimes `fields` / `errors`. A signed-in staff user also reads `cause` (why), `fix` (what to do) and `signed_in_as`.

| Field | Type | Required | Notes |
|---|---|---|---|
| `type` | string | yes |  |
| `title` | string | yes |  |
| `status` | integer | yes |  |
| `detail` | string | yes |  |
| `instance` | string | no |  |
| `reason` | string | no |  |
| `cause` | string | no |  |
| `fix` | string | no |  |
| `signed_in_as` | string | no |  |

### `ProductChangeOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `code` | string | yes |  |
| `row` | integer | yes |  |
| `is_new` | boolean | yes |  |
| `changes` | list of `FieldChangeOut` | yes |  |
| `website_draft` | boolean | yes |  |

### `ProductCreateIn`

#205 (16 Dec): one new product, with the product workbook's columns (the same names and rules).

| Field | Type | Required | Notes |
|---|---|---|---|
| `code` | string | yes | min length 1; max length 64 |
| `name` | string | yes | min length 1; max length 300 |
| `category_code` | string | yes | min length 1; max length 64 |
| `category_name` | string or null | no |  |
| `unit` | string or null | no |  |
| `moq` | integer or null | no |  |
| `carton_qty` | integer or null | no |  |
| `units_per_carton` | integer or null | no |  |
| `lead_min` | integer or null | no |  |
| `lead_max` | integer or null | no |  |
| `custom_printing` | boolean or null | no |  |
| `active` | boolean or null | no |  |
| `website` | boolean or null | no |  |
| `shortDescription` | string or null | no |  |
| `descriptionText` | string or null | no |  |
| `material` | string or null | no |  |
| `capacity` | string or null | no |  |
| `dimensions` | string or null | no |  |
| `thickness` | string or null | no |  |
| `colours` | string or null | no |  |
| `lidOptions` | string or null | no |  |

### `ProductDetail`

One product with its ERP packing items (outer cartons, lids ...; staff only, #283).

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `sku` | string | yes |  |
| `name` | string | yes |  |
| `category_code` | string | yes |  |
| `unit` | string | yes |  |
| `moq` | integer or null | yes |  |
| `carton_qty` | integer or null | yes |  |
| `is_active` | boolean | yes |  |
| `is_quotable` | boolean | yes |  |
| `custom_printing` | boolean | yes |  |
| `default_lead_days_min` | integer or null | yes |  |
| `default_lead_days_max` | integer or null | yes |  |
| `spec` | object | yes |  |
| `cms_product_id` | string or null | yes |  |
| `cms_published` | boolean | yes |  |
| `cms_synced_at` | string (date-time) or null | yes |  |
| `pieces_per_unit` | integer or null | no |  |
| `units_per_carton` | integer or null | no |  |
| `list_price_from` | string or null | no |  |
| `currency` | string or null | no |  |
| `website_warning` | `not_linked` \| `not_published` or null | no |  |
| `erp_category` | string or null | no |  |
| `packing_items` | list of `PackingItemOut` | no | default `[]` |

### `ProductEditIn`

CRM-owned fields only (D22): the CMS owns the description.

| Field | Type | Required | Notes |
|---|---|---|---|
| `moq` | integer or null | no |  |
| `carton_qty` | integer or null | no |  |
| `pieces_per_unit` | integer or null | no |  |
| `units_per_carton` | integer or null | no |  |
| `unit` | string or null | no |  |
| `is_active` | boolean or null | no |  |
| `is_quotable` | boolean or null | no |  |
| `default_lead_days_min` | integer or null | no |  |
| `default_lead_days_max` | integer or null | no |  |
| `category_code` | string or null | no |  |

### `ProductRow`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `sku` | string | yes |  |
| `name` | string | yes |  |
| `category_code` | string | yes |  |
| `unit` | string | yes |  |
| `moq` | integer or null | yes |  |
| `carton_qty` | integer or null | yes |  |
| `is_active` | boolean | yes |  |
| `is_quotable` | boolean | yes |  |
| `custom_printing` | boolean | yes |  |
| `default_lead_days_min` | integer or null | yes |  |
| `default_lead_days_max` | integer or null | yes |  |
| `spec` | object | yes |  |
| `cms_product_id` | string or null | yes |  |
| `cms_published` | boolean | yes |  |
| `cms_synced_at` | string (date-time) or null | yes |  |
| `pieces_per_unit` | integer or null | no |  |
| `units_per_carton` | integer or null | no |  |
| `list_price_from` | string or null | no |  |
| `currency` | string or null | no |  |
| `website_warning` | `not_linked` \| `not_published` or null | no |  |

### `PublicKeyOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `public_key` | string | yes |  |

### `QueuedOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `queued` | integer | yes |  |

### `QuoteCheckOut`

28 Dec (Hamthan, fix.md 18, 38): what the quotation would say if the form were sent now; nothing is saved. The form shows these prices (a new quantity can have another one) and tells the salesperson before sending that the manager has to approve it first, and why. `unchanged`: the quotation that waits says exactly this already.

| Field | Type | Required | Notes |
|---|---|---|---|
| `lines` | list of `CheckedLine` | yes |  |
| `currency` | string | yes |  |
| `subtotal` | string | yes |  |
| `vat_rate` | string | yes |  |
| `vat_amount` | string | yes |  |
| `total` | string | yes |  |
| `needs_manager` | boolean | yes |  |
| `reason` | `below_minimum` \| `no_catalogue_price` or null | no |  |
| `reason_text` | string or null | no |  |
| `manager_name` | string or null | no |  |
| `unchanged` | boolean | no | default `false` |

### `QuoteEditsIn`

§11.3 "Edit then approve" / §13.3 "Revise quote": only the fields that change. 28 Dec: a form sends everything it shows and `base_version_id`; a delivery place or a cover note sent empty is taken away.

| Field | Type | Required | Notes |
|---|---|---|---|
| `lines` | list of `LineEditIn` | no | default `[]` |
| `base_version_id` | string (uuid) or null | no | The newest version when the form was opened. 409 `old_version` when another one was made since (28 Dec) |
| `order_key` | string or null | no | The `order_key` the form was opened with. 409 `old_version` when the buyer or a colleague changed the order since (29 Dec) |
| `delivery_time_text` | string or null | no | A date or a number of days (28 Dec), else 422 `delivery_time_no_date` |
| `delivery_place` | string or null | no |  |
| `incoterm` | `EXW` \| `FCA` \| `FOB` \| `CFR` \| `CIF` \| `CPT` \| `CIP` \| `DAP` \| `DDP` or null | no |  |
| `payment_terms_text` | string or null | no | Refused in v1 (#7): 422 `no_payment_terms_v1` if not empty |
| `note` | string or null | no |  |
| `buyer_note` | string or null | no | What changed, for the buyer: "Updated: delivery in 5 working days". Left out keeps the note of a version that still waits; an empty one takes it away |
| `cover_note` | string or null | no |  |
| `currency` | string or null | no |  |
| `freight` | number or string or null | no |  |
| `freight_description` | string or null | no |  |

### `QuoteFormLine`

One product as the quotation forms start with it.

| Field | Type | Required | Notes |
|---|---|---|---|
| `line_no` | integer or null | yes | Its line on `version_id`; null: not on that quotation yet |
| `requirement_id` | string (uuid) or null | yes |  |
| `product_id` | string (uuid) or null | yes |  |
| `description` | string | yes |  |
| `unit` | string | yes |  |
| `pieces_per_unit` | integer | yes |  |
| `quantity` | string or null | yes | The quantity discussed now |
| `unit_price` | string or null | yes | Our price for that quantity now; null: `why` |
| `quoted_quantity` | string or null | no |  |
| `quoted_price` | string or null | no |  |
| `asked_price` | string or null | no | "Buyer asked: AED 300" |
| `why` | string or null | no | Why our system has no price for it |
| `replaces` | string or null | no | The product this line has on the quotation, when the buyer took this one instead: a revision keeps that product, the Manual quote form quotes this one |

### `QuoteFormOut`

28 Dec (Hamthan, fix.md 17, 18, 33, 39): what the Revise, the Manual quote and the Special price form start with: the order as it is discussed now, beside the newest quotation. `delivery`: what the buyer wants (collect from the factory, or delivered to `place`); `check_delivery`: the quotation says something else, so the Incoterm and the freight have to be looked at.

| Field | Type | Required | Notes |
|---|---|---|---|
| `version_id` | string (uuid) or null | yes | Send it back as `base_version_id` |
| `order_key` | string | yes | Send it back: the order this form shows (29 Dec) |
| `version_no` | integer or null | no |  |
| `status` | string or null | no |  |
| `waits_for` | string or null | no | Who the waiting quotation it replaces waits for |
| `waits_for_role` | string or null | no |  |
| `currency` | string | yes | What the prices below are in; a Manual quote sends it back |
| `asked_currency` | string or null | no | The currency the buyer asked for since, when it is not the quotation's |
| `lines` | list of `QuoteFormLine` | yes |  |
| `delivery_time_text` | string or null | no |  |
| `delivery_place` | string or null | no |  |
| `incoterm` | string | yes |  |
| `freight` | string or null | no |  |
| `freight_description` | string or null | no |  |
| `cover_note` | string or null | no |  |
| `buyer_note` | string or null | no | The note to the buyer on the version that waits for approval |
| `delivery_warning` | string or null | no | The delivery time is the date the buyer asked for: verify it (#368) |
| `delivery` | `collect` \| `deliver` or null | no |  |
| `place` | string or null | no | The place the buyer named: "Murzuk, Qatar" |
| `check_delivery` | boolean | no | default `false` |
| `price_talk` | `PriceAskOut` or null | no | The Special price form: the buyer's price, the quantity and our last price |

### `QuoteLineOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `line_no` | integer | yes |  |
| `line_type` | string | no | default `"product"` |
| `description` | string | yes |  |
| `quantity` | string | yes |  |
| `unit` | string | yes |  |
| `unit_price` | string | yes |  |
| `line_total` | string | yes |  |
| `brand` | string or null | no |  |
| `carton_qty` | integer or null | no |  |
| `cartons` | string or null | no |  |
| `carton_price` | string or null | no |  |
| `pieces_per_unit` | integer or null | no |  |
| `units` | string or null | no |  |
| `unit_pack_price` | string or null | no |  |
| `priced_per_unit` | boolean | no | default `false` |
| `pieces` | string or null | no |  |
| `by_hand` | boolean | no | default `false` |

### `QuoteRefreshIn`

D64: "keep refreshing this quote" (manager / MD).

| Field | Type | Required | Notes |
|---|---|---|---|
| `enabled` | boolean | yes |  |

### `QuoteVersionOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `quote_id` | string (uuid) | yes |  |
| `version_no` | integer | yes |  |
| `kind` | string | yes |  |
| `status` | string | yes |  |
| `currency` | string | yes |  |
| `subtotal` | string | yes |  |
| `vat_rate` | string | yes |  |
| `vat_amount` | string | yes |  |
| `total` | string | yes |  |
| `total_aed` | string | yes |  |
| `incoterm` | string | yes |  |
| `validity_days` | integer | yes |  |
| `valid_until` | string (date) or null | yes |  |
| `clauses` | list of string | yes |  |
| `approver_summary` | string or null | yes |  |
| `delivery_time_text` | string or null | no |  |
| `delivery_place` | string or null | no |  |
| `delivery_requested_date` | string (date) or null | no |  |
| `delivery_from_buyer` | boolean | no | default `false` |
| `payment_terms_text` | string or null | no | Always null on new v1 quotes (#7); kept for older versions and v2 |
| `fx_rate` | string or null | no |  |
| `fx_rate_date` | string (date) or null | no |  |
| `cover_note` | string or null | no |  |
| `change_summary` | string or null | no |  |
| `pdf_s3_key` | string or null | yes |  |
| `created_at` | string (date-time) | yes |  |
| `lines` | list of `QuoteLineOut` | no | default `[]` |
| `approval` | `ApprovalBrief` or null | no |  |
| `sent_at` | string (date-time) or null | no |  |
| `sent_channels` | list of string | no | default `[]` |
| `buyer_confirmed_at` | string (date-time) or null | no | 28 Dec: the buyer's clear yes in the chat to exactly this order |
| `steps` | list of `ApprovalBrief` | no | default `[]` |
| `manager_step` | `ManagerStepOut` or null | no |  |
| `unchanged` | boolean | no | default `false` |
| `delivery_warning` | string or null | yes | #368: the line to show the salesperson beside the delivery time, until the version is approved. |

### `ReadIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `ids` | list of string (uuid) or null | no | None: every one |

### `ReassignIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `user_id` | string (uuid) | yes |  |

### `ReopenIn`

§7A.1 / D24: the manager reopens a LOST deal (back to the stage it was lost from).

| Field | Type | Required | Notes |
|---|---|---|---|
| `reason` | string | yes | min length 1; max length 500 |

### `RepriceIn`

The manager's one click. No `deal_ids`: every outdated quotation on the list.

| Field | Type | Required | Notes |
|---|---|---|---|
| `deal_ids` | list of string (uuid) or null | no |  |

### `RepriceOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `repriced` | list of string (uuid) | yes |  |
| `skipped` | map of string | yes |  |

### `RequestCounts`

BE-21: the totals of the requests list with its filters.

| Field | Type | Required | Notes |
|---|---|---|---|
| `open` | integer | yes |  |
| `closed` | integer | yes |  |

### `RequirementIn`

4 Dec (CRUD): a deal line as staff enter or correct it.

| Field | Type | Required | Notes |
|---|---|---|---|
| `product_sku` | string or null | no |  |
| `product_text` | string or null | no |  |
| `quantity` | number or string or null | no |  |
| `unit` | string or null | no |  |
| `units` | number or string or null | no |  |
| `application` | string or null | no |  |
| `delivery_country` | string or null | no |  |
| `delivery_city` | string or null | no |  |
| `needed_by` | string (date) or null | no |  |
| `delivery_terms` | `collect` \| `deliver` or null | no |  |
| `units_per_carton` | integer or null | no |  |

### `RequirementOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `product_id` | string (uuid) or null | yes |  |
| `product_text` | string or null | yes |  |
| `spec` | object | yes |  |
| `quantity` | string or null | yes |  |
| `unit` | string | yes |  |
| `delivery_country` | string or null | yes |  |
| `delivery_city` | string or null | yes |  |
| `needed_by` | string (date) or null | yes |  |
| `delivery_terms` | string or null | no |  |
| `pieces_per_unit` | integer | no | default `1` |
| `pieces` | string or null | yes |  |

### `ResetFinishIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | min length 3; max length 320 |
| `code` | string | yes | min length 6; max length 10 |
| `new_password` | string | yes | min length 12; max length 256 |

### `ResetStartIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | min length 3; max length 320 |

### `ResolveIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `version_id` | string (uuid) | yes |  |

### `RevisionBrief`

28 Dec: the quotation prepared behind a request, and its approval while it waits (`approval_id`: for `POST /approvals/{id}/decision`).

| Field | Type | Required | Notes |
|---|---|---|---|
| `version_id` | string (uuid) | yes |  |
| `version_no` | integer | yes |  |
| `quote_number` | string | yes |  |
| `kind` | string | yes |  |
| `status` | string | yes |  |
| `approval_id` | string (uuid) or null | no |  |
| `approval_kind` | string or null | no |  |

### `RowErrorOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `row` | integer | yes |  |
| `field` | string | yes |  |
| `error` | string | yes |  |

### `SalesPoint`

BE-25: the deals won in one hour of the day, one day or one month (company time) and their value.

| Field | Type | Required | Notes |
|---|---|---|---|
| `key` | string | yes |  |
| `deals` | integer | yes |  |
| `won_aed` | string | yes |  |

### `SalespersonBoard`

| Field | Type | Required | Notes |
|---|---|---|---|
| `user_id` | string (uuid) | yes |  |
| `name` | string | yes |  |
| `open_deals_by_stage` | map of integer | yes |  |
| `waiting_for_me` | integer | yes |  |
| `avg_response_minutes` | number or null | yes |  |
| `quotes_sent` | integer | yes |  |
| `deals_won` | integer | yes |  |
| `previous` | `SalespersonBoard` or null | no |  |

### `SameBuyerIn`

28 Dec: which buyer this record is; empty: the one it points to already (`same_as`).

| Field | Type | Required | Notes |
|---|---|---|---|
| `buyer_id` | string (uuid) or null | no |  |

### `SavedBuyerRef`

28 Dec: the saved buyer a visitor's record points to. `why`: "typed" = they typed that buyer's phone or email (staff read the enquiry under that buyer; it is no proof), "asked" = the link was opened from that buyer's Telegram account and they have not answered whether they ordered before, "joined" = it is that buyer.

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `name` | string or null | yes |  |
| `why` | string | yes |  |

### `SettingIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `value` | any | yes |  |

### `SettingOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `key` | string | yes |  |
| `value` | any | yes |  |
| `description` | string | yes |  |
| `updated_at` | string (date-time) | yes |  |
| `label` | string or null | no |  |
| `unit` | string or null | no |  |
| `parts` | map of string or null | no |  |

### `SpecialPriceDeclineIn`

#101: the manager or MD declines a special price; the salesperson tells the buyer this reason.

| Field | Type | Required | Notes |
|---|---|---|---|
| `note` | string | yes | min length 1; max length 1000 |

### `StaffMessageIn`

§14: the salesperson writes to the buyer from the CRM inbox (same channel, same company number).

| Field | Type | Required | Notes |
|---|---|---|---|
| `text` | string | no | max length 4000; default `""` |
| `client_key` | string | yes | min length 8; max length 80 |
| `channel` | `whatsapp` \| `email` \| `telegram` or null | no |  |
| `reopen_template` | boolean | no | default `false` |

### `StaffMessageOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `message_id` | string (uuid) | yes |  |

### `StaffUserOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `email` | string | yes |  |
| `full_name` | string | yes |  |
| `role` | string | yes |  |
| `phone_e164` | string or null | yes |  |
| `is_active` | boolean | yes |  |
| `is_away` | boolean | yes |  |
| `languages` | list of string | yes |  |
| `countries` | list of string | yes |  |
| `category_codes` | list of string | yes |  |
| `alert_channels` | list of string | yes |  |
| `telegram_linked` | boolean | yes | #149 (16 Dec): the staff member started the bot from the CRM's link: notices reach Telegram. |

### `StageMoveIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `to` | `DealStage` | yes |  |
| `expected_version` | integer | yes |  |
| `reason` | string or null | no |  |
| `lost_reason` | `price_too_high` \| `delivery_not_suitable` \| `bought_competitor` \| `product_unavailable` \| `no_response_postponed` \| `budget` \| `duplicate` \| `other` \| `opted_out` or null | no |  |
| `lost_note` | string or null | no |  |

### `StockChangeOut`

BE-09: one change of a stock item: when, who, what (`after`: delta, quantity, reserved).

| Field | Type | Required | Notes |
|---|---|---|---|
| `at` | string (date-time) | yes |  |
| `action` | string | yes |  |
| `actor_type` | string | yes |  |
| `actor_id` | string | yes |  |
| `actor_name` | string or null | no |  |
| `before` | object or null | yes |  |
| `after` | object or null | yes |  |

### `StockIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `product_id` | string (uuid) or null | no |  |
| `material_code` | string or null | no |  |
| `quantity` | number or string | yes |  |
| `unit` | string | no | default `"pcs"` |

### `StockOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `item_type` | string | yes |  |
| `product_id` | string (uuid) or null | yes |  |
| `material_code` | string or null | yes |  |
| `quantity` | string | yes |  |
| `reserved_quantity` | string | yes |  |
| `unit` | string | yes |  |
| `product_sku` | string or null | no |  |
| `product_name` | string or null | no |  |
| `material_name` | string or null | no |  |
| `source` | string or null | no |  |
| `updated_at` | string (date-time) or null | no |  |
| `updated_by` | string or null | no |  |
| `updated_by_name` | string or null | no |  |

### `SubscriptionIn`

What the browser's `PushManager.subscribe()` returned. The keys are kept for a later payload; the push itself carries none (the service worker reads `GET /v1/notifications`).

| Field | Type | Required | Notes |
|---|---|---|---|
| `endpoint` | string | yes | min length 10; max length 2000; pattern `^https://` |

### `SummaryOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `new_products` | integer | yes |  |
| `updated_products` | integer | yes |  |
| `unchanged_products` | integer | yes |  |
| `price_lists_changed` | integer | yes |  |
| `categories_changed` | integer | yes |  |
| `website_drafts` | integer | yes |  |

### `TakeoverIn`

D65 (#113): pausing the AI is a takeover of one channel or all (never the website chat).

| Field | Type | Required | Notes |
|---|---|---|---|
| `channels` | list of `whatsapp` \| `email` \| `phone` \| `telegram` or null | no | None = every buyer channel |

### `TaskOut`

An inbox task after "Done" (CRM-04, WP-E8).

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `deal_id` | string (uuid) or null | yes |  |
| `kind` | string | yes |  |
| `status` | `open` \| `done` \| `cancelled` | yes |  |
| `assigned_user_id` | string (uuid) or null | yes |  |
| `due_at` | string (date-time) or null | yes |  |
| `created_at` | string (date-time) | yes |  |
| `done_at` | string (date-time) or null | yes |  |
| `done_by` | string (uuid) or null | yes |  |

### `TaskRefused`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `reason` | string | yes |  |

### `TasksDoneIn`

BE-32 (frontend, 19 Dec): several inbox tasks closed in one call.

| Field | Type | Required | Notes |
|---|---|---|---|
| `ids` | list of string (uuid) | yes | min items 1; max items 200 |

### `TasksDoneOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `done` | list of string (uuid) | yes |  |
| `refused` | list of `TaskRefused` | yes |  |

### `TelegramLinkOut`

#149: open this on the phone and press Start once; valid 24 hours.

| Field | Type | Required | Notes |
|---|---|---|---|
| `url` | string | yes |  |
| `linked` | boolean | yes |  |

### `TemplateIn`

A message template as the admin writes it (§20.11).

| Field | Type | Required | Notes |
|---|---|---|---|
| `channel` | `whatsapp` \| `email` | yes |  |
| `name` | string | yes | pattern `^[a-z0-9_]{1,64}$` |
| `language` | string | yes | min length 2; max length 16 |
| `category` | `utility` \| `marketing` \| `authentication` \| `internal` | no | default `"utility"` |
| `subject` | string or null | no |  |
| `body` | string | yes | min length 1; max length 4000 |
| `variables` | list of string | no | max items 20 |

### `TemplateOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `channel` | string | yes |  |
| `name` | string | yes |  |
| `language` | string | yes |  |
| `category` | string | yes |  |
| `provider_status` | string | yes |  |
| `subject` | string or null | yes |  |
| `body` | string | yes |  |
| `variables` | list of string | yes |  |
| `version` | integer | yes |  |
| `provider_name` | string or null | yes |  |
| `live` | boolean | no | default `false` |
| `created_by` | string or null | yes |  |
| `created_at` | string (date-time) | yes |  |
| `updated_at` | string (date-time) | yes |  |

### `TemplateStatusIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `provider_status` | `draft` \| `submitted` \| `approved` \| `rejected` \| `paused` \| `superseded` | yes |  |

### `TextIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `text` | string | yes | min length 1; max length 2000 |

### `TextOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `key` | string | yes |  |
| `title` | string | no | default `""` |
| `group` | string | yes |  |
| `note` | string | yes |  |
| `placeholders` | list of string | yes |  |
| `builtin_en` | string | yes |  |
| `en` | string | yes |  |
| `en_version` | integer | yes |  |
| `updated_by` | string (uuid) or null | yes |  |
| `updated_at` | string (date-time) or null | yes |  |
| `languages` | list of `LanguageOut` | yes |  |

### `TierChangeOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `code` | string | yes |  |
| `before` | list of list of string or null | yes |  |
| `after` | list of list of string or null | yes |  |

### `TierMoveOut`

#212 (16 Dec): one uploaded tier against today's price for the same quantity (units).

| Field | Type | Required | Notes |
|---|---|---|---|
| `row` | integer | yes |  |
| `sku` | string | yes |  |
| `min_qty` | string | yes |  |
| `max_qty` | string or null | yes |  |
| `old_price` | string or null | yes |  |
| `new_price` | string | yes |  |
| `old_min_price` | string or null | yes |  |
| `new_min_price` | string or null | yes |  |
| `move_pct` | string or null | yes |  |
| `big` | boolean | yes |  |

### `TimelineOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | integer | yes |  |
| `kind` | string | yes |  |
| `channel` | string or null | yes |  |
| `direction` | string or null | yes |  |
| `summary` | string | yes |  |
| `summary_en` | string or null | no |  |
| `actor_type` | string | yes |  |
| `actor_id` | string or null | yes |  |
| `at` | string (date-time) | yes |  |
| `ref_type` | string or null | no |  |
| `ref_id` | string or null | no |  |
| `actor_name` | string or null | no |  |

### `TokenOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `access_token` | string | yes |  |
| `token_type` | `Bearer` | no | default `"Bearer"` |
| `expires_in` | integer | yes |  |
| `mfa` | boolean | yes |  |
| `amr` | list of string | yes |  |
| `must_change_password` | boolean | yes |  |
| `totp_enrolled` | boolean | yes |  |
| `user` | `StaffUserOut` | yes |  |

### `TotpConfirmIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `code` | string | yes | min length 6; max length 10 |

### `TotpEnrolOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `secret` | string | yes |  |
| `otpauth_uri` | string | yes |  |

### `UnlinkedOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `sku` | string | yes |  |
| `description` | string | yes |  |
| `brand` | string or null | yes |  |
| `packing` | string or null | yes |  |
| `reason` | string | yes |  |

### `UnpricedOut`

#126: a for-sale catalogue item without a current price.

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `sku` | string | yes |  |
| `name` | string | yes |  |
| `brand` | string or null | yes |  |
| `why` | `no_price_tiers` \| `not_quotable` | yes |  |

### `UserAdminOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `email` | string | yes |  |
| `full_name` | string | yes |  |
| `role` | string | yes |  |
| `phone_e164` | string or null | yes |  |
| `is_active` | boolean | yes |  |
| `is_away` | boolean | yes |  |
| `languages` | list of string | yes |  |
| `countries` | list of string | yes |  |
| `category_codes` | list of string | yes |  |
| `alert_channels` | list of string | yes |  |
| `backup_user_id` | string (uuid) or null | yes |  |
| `totp_enrolled` | boolean | yes |  |
| `locked` | boolean | yes |  |
| `temp_password_expires_at` | string (date-time) or null | no |  |
| `telegram_linked` | boolean | yes | #149 (16 Dec): the staff member started the bot from the CRM's link: notices reach Telegram. |

### `UserCreateIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `email` | string | yes | min length 3; max length 320 |
| `full_name` | string | yes | min length 1; max length 200 |
| `role` | `md` \| `manager` \| `admin` \| `sales` \| `content_editor` | yes |  |
| `phone_e164` | string or null | no |  |
| `break_glass` | boolean | no | default `false` |

### `UserCreatedOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `user` | `StaffUserOut` | yes |  |
| `temporary_password` | string | yes |  |

### `UserOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `full_name` | string | yes |  |
| `role` | string | yes |  |
| `is_active` | boolean | yes |  |
| `is_away` | boolean | yes |  |
| `backup_user_id` | string (uuid) or null | yes |  |
| `languages` | list of string | yes |  |
| `countries` | list of string | yes |  |
| `category_codes` | list of string | yes |  |
| `alert_channels` | list of string | yes |  |

### `UserPatchIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `full_name` | string or null | no |  |
| `role` | `md` \| `manager` \| `admin` \| `sales` \| `content_editor` or null | no |  |
| `phone_e164` | string or null | no |  |
| `is_active` | boolean or null | no |  |
| `languages` | list of string or null | no |  |
| `countries` | list of string or null | no |  |
| `category_codes` | list of string or null | no |  |
| `alert_channels` | list of `whatsapp` \| `email` \| `call` \| `in_app` \| `browser` or null | no |  |

### `VariantOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `sku` | string | yes |  |
| `description` | string | yes |  |
| `packing` | string or null | yes |  |
| `unit` | string | yes |  |
| `availability` | string | yes |  |
| `moq` | integer or null | yes |  |
| `quantity_breaks` | list of string | yes |  |
| `quotable` | boolean | yes |  |

### `VisitorOut`

28 Dec: a record that points to this buyer: a website visitor who typed this buyer's phone or email ("typed": shown under them, no proof), one who opened a link from this buyer's Telegram account and has not said whether they ordered before ("asked"), or one that is this buyer ("joined").

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string (uuid) | yes |  |
| `full_name` | string or null | yes |  |
| `phone_e164` | string or null | yes |  |
| `email` | string or null | yes |  |
| `why` | string | yes |  |
| `created_at` | string (date-time) | yes |  |

### `WebsiteFigures`

BE-25: what the website chat brought in the period (page visitors are not counted in v1).

| Field | Type | Required | Notes |
|---|---|---|---|
| `website_deals` | integer | yes |  |
| `became_buyers` | integer | yes |  |

### `WebsiteLinkIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `cms_product_id` | string or null | yes |  |

### `WinbackIn`

#232: the salesperson sends the win-back message (the AI's draft, or `text` when they edited it or wrote their own) or skips it. Nothing goes to the buyer without this.

| Field | Type | Required | Notes |
|---|---|---|---|
| `action` | `send` \| `skip` | yes |  |
| `text` | string or null | no |  |

### `WinbackOut`

#232 (16 Dec): the win-back message of a LOST deal. `status`: drafting (the AI is writing it), ready (its draft waits for the salesperson), write (the AI could not write one: write it or skip it), sent, skipped. `draft` is the AI's text; `sent` what went to the buyer.

| Field | Type | Required | Notes |
|---|---|---|---|
| `task_id` | string (uuid) | yes |  |
| `status` | `drafting` \| `ready` \| `write` \| `sent` \| `skipped` | yes |  |
| `channel` | `whatsapp` \| `email` \| `telegram` or null | yes |  |
| `draft` | string or null | yes |  |
| `sent` | string or null | yes |  |
| `lost_at` | string (date-time) or null | yes |  |
| `created_at` | string (date-time) | yes |  |

### `WonIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `expected_reorder_date` | string (date) or null | no |  |
| `advance` | `PaymentIn` or null | no |  |

### `kx__crm__api__company__CompanyIn`

Only the fields to change; "" clears a field (company.yaml's value is printed again).

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string or null | no |  |
| `address` | string or null | no |  |
| `trn` | string or null | no |  |
| `phone` | string or null | no |  |
| `team_mobile` | string or null | no |  |
| `email` | string or null | no |  |
| `bank` | `BankIn` or null | no |  |

### `kx__crm__api__records__CompanyIn`

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | min length 1; max length 300 |
| `country_code` | string or null | no |  |
| `city` | string or null | no |  |
| `customer_type` | `distributor` \| `restaurant_chain` \| `caterer` \| `airline` \| `retailer` \| `manufacturer` \| `other` or null | no |  |
| `vat_trn` | string or null | no |  |
| `website` | string or null | no |  |
| `notes` | string or null | no |  |

### `kx__crm__api__screens__ChangeOut`

One logged change (§3 "every change is logged"): who, when, what, old and new value.

| Field | Type | Required | Notes |
|---|---|---|---|
| `at` | string (date-time) | yes |  |
| `actor_type` | string | yes |  |
| `actor_id` | string | yes |  |
| `action` | string | yes |  |
| `entity_type` | string | yes |  |
| `entity_id` | string | yes |  |
| `before` | object or null | yes |  |
| `after` | object or null | yes |  |

### `kx__crm__api__texts__ChangeOut`

| Field | Type | Required | Notes |
|---|---|---|---|
| `at` | string (date-time) | yes |  |
| `actor_type` | string | yes |  |
| `actor_id` | string | yes |  |
| `action` | string | yes |  |
| `before` | object or null | yes |  |
| `after` | object or null | yes |  |

