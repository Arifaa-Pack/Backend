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
