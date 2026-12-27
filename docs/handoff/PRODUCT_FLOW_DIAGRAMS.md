# Product flow diagrams (low fidelity): from the first visit to the delivered order

For the frontend developers: **Rizwan** (the website) and **Nishath** (the CRM and CMS screens). One small
diagram per feature, in the order a deal lives: who acts, which screen, which endpoint, what comes back. The
diagrams are a map. For the fields and the exact answers, follow the endpoint to `CRM_API.md`, `CMS_API.md` or
`WEBSITE_API.md`. The business rules come from the SRS (`docs/Arifaa Pack — Detailed Business Flow v1 (SRS basis)
(2).md`); this page shows the same flow drawn for the screens.

State: the backend on branch `Debug_Logs`, 24 Dec (215 routes, the same list as `endpoints.json`). If this page and
an API document disagree, the API document wins: it is generated from the code.

**How to read the diagrams**

| Shape | Means |
|---|---|
| `[ Box ]` | a screen, a step or what the system does |
| `{ Diamond }` | a decision or a check |
| `{{ Hexagon }}` | a person must approve (always with the two-step sign-in) |
| `( Rounded )` | a person (buyer, staff) |
| arrow label | the endpoint the screen calls, or the answer that sends you down that arrow |
| dotted arrow | happens later or by itself (a job, a timer, the AI) |

`{id}` in a path is the record's UUID. "MFA" means the endpoint needs the two-step sign-in (`mfa: true` in the
tokens, the authenticator app or the email code). The diagrams draw in GitHub, in VS Code (Markdown preview with a
Mermaid extension) and in the Word copy `make word-docs` makes.

## Contents

* **A. The whole product:** A1 the parts, A2 a deal from start to end, A3 the deal stages
* **B. Sign-in, authentication and authorization:** B1 sign-in, B2 a new user's first sign-in, B3 keeping the
  session, B4 sign-out and ended sessions, B5 forgotten password, B6 lock-outs, B7 every staff request, B8 roles and
  screens, B9 the website visitor's session, B10 which origin may call what
* **C. Website (Rizwan):** C1 the visitor's journey, C2 start or continue a session, C3 one chat turn, C4 site
  actions, C5 greeting and nudges, C6 contact details in the chat, C7 the enquiry form, C8 voice, C9 website errors,
  C10 content from the CMS
* **D. CRM screens (Nishath):** D1 the app shell, D2 the inbox, D3 the pipeline, D4 the deal page, D5 a deal by
  hand, D6 the quote, D7 the approval screen, D8 special price, D9 change requests, D10 final quote to WON,
  D11 orders, D12 LOST, reopen, win-back, D13 takeover and the AI, D14 replying and calling, D15 contacts and
  companies, D16 opt-out and erase, D17 products and price tiers, D18 Excel uploads, D19 ERP items, D20 stock,
  FX and material rates, D21 dashboards and exports, D22 users, D23 settings, texts, company, D24 channels and
  kill switch, D25 deleted items, D26 notifications
* **E. CMS screens (Nishath):** E1 edit and publish, E2 versions, unpublish, discard, E3 media upload, E4 lists,
  order, bulk, search, E5 deleted documents and files
* **F. No screen:** F1 webhooks, the unsubscribe page, health
* **Appendix:** every endpoint and its diagram

---

## A. The whole product

### A1. The parts and who talks to what

```mermaid
flowchart LR
  BUY(["Buyer"])
  STAFF(["Staff<br/>sales, manager, MD, admin"])
  ED(["Content editor"])
  WEB["Website<br/>Next.js, Rizwan"]
  CRMUI["CRM screens<br/>Nishath"]
  CMSUI["CMS screens<br/>Nishath"]
  CH["WhatsApp, email, Telegram<br/>no screen"]
  PUB["Website assistant API<br/>v1/public"]
  CONT["Published content API<br/>v1/content"]
  AUTH["Staff sign-in API<br/>v1/auth"]
  CRM["CRM API<br/>v1/deals, v1/inbox ..."]
  CMS["CMS editor API<br/>v1/cms"]
  HOOK["Webhooks<br/>webhooks/..."]
  BUY --> WEB
  BUY --> CH
  STAFF --> CRMUI
  ED --> CMSUI
  WEB -->|"visitor session token"| PUB
  WEB -->|"no token, cached"| CONT
  CRMUI -->|"staff access token"| AUTH
  CRMUI -->|"staff access token"| CRM
  CMSUI -->|"staff access token"| AUTH
  CMSUI -->|"staff access token"| CMS
  CH --> HOOK
  CMS -.->|"publish: revalidate call"| WEB
```

* One API server, three frontends. The CRM and the CMS screens use the **same staff sign-in** (B1 to B8).
* The website never signs in as staff. It reads content with no token and talks to the assistant with a
  **visitor session token** (B9).
* The buyer's WhatsApp, email and Telegram messages reach the API through webhooks (F1). They have no screen, but
  they show up in the CRM: the inbox, the deal timeline, the pipeline.

### A2. A deal from start to end (who works on which screen)

```mermaid
flowchart TD
  S1["1 Buyer writes<br/>website chat, WhatsApp, email, Telegram"] --> S2["2 AI qualifies in the conversation<br/>deal NEW"]
  S2 --> S3["3 Requirement Summary sent<br/>deal QUALIFIED, salesperson assigned"]
  S3 --> S4["4 Backend drafts the quote<br/>badge: Quotation in progress"]
  S4 --> A1{{"5 Approval 1<br/>salesperson, CRM approval screen"}}
  A1 -->|"correct or reject"| S4
  A1 -->|"approve"| S6["6 Quote sent<br/>QUOTATION"]
  S6 --> S7{"7 Buyer answers"}
  S7 -->|"talks about price"| S8["AI negotiates inside the range<br/>NEGOTIATION"]
  S7 -->|"asks for another change"| CR["Change request card<br/>salesperson, CRM"]
  S8 -->|"below the minimum"| SP{{"Special price<br/>manager or MD, CRM"}}
  CR --> RV["Revised quote"]
  SP --> RV
  RV --> A1
  S7 -->|"accepts"| FQ["AI drafts the final quote"]
  S8 -->|"agrees"| FQ
  FQ --> A2{{"8 Approval 2<br/>salesperson, same approval screen"}}
  A2 -->|"approve"| RC["Final quote sent<br/>READY_TO_CLOSE, the salesperson's deal now"]
  RC --> WON["9 Mark WON with the advance<br/>order created"]
  WON --> ORD["10 Order: ready, shipped, delivered"]
  S6 -.->|"no answer after the follow-ups"| LOST["LOST, reason required"]
  S8 -.-> LOST
  RC -.-> LOST
```

* The AI talks, qualifies, negotiates inside the price range and drafts. **It never approves and never mentions
  payment.** Every priced message waits for a person (the hexagons).
* The screens never compute a price. They show what the API returns and send the decision back.

### A3. The deal stages and what moves them

```mermaid
stateDiagram-v2
  state "Open deal: it can be marked LOST from any of these stages" as OPEN {
    [*] --> NEW: a buyer writes
    [*] --> QUALIFIED: staff create a deal by hand
    NEW --> QUALIFIED: product and one channel known
    QUALIFIED --> QUOTATION: Approval 1 given and the quote sent
    QUOTATION --> NEGOTIATION: the buyer replies
    QUOTATION --> READY_TO_CLOSE: final quote approved and sent
    NEGOTIATION --> READY_TO_CLOSE: final quote approved and sent
    READY_TO_CLOSE --> NEGOTIATION: the buyer reopens the price
  }
  state "LOST: a reason is required" as LOST
  state "Reopened: back to the stage it was lost from" as REOPENED
  OPEN --> LOST
  LOST --> REOPENED: reopen, manager or MD, MFA
  READY_TO_CLOSE --> WON: Mark WON
  WON --> [*]
```

**Quotation in progress** is a badge on the deal, not a stage: a drafted or revised quote is waiting for its
approval.

| Move | How it happens | Endpoint | What the screen does |
|---|---|---|---|
| NEW → QUALIFIED | the AI, by itself; or a person | `POST /v1/deals/{id}/stage` `{to, expected_version}` | `422 needs_qualified` with `fields`: show what is missing |
| QUALIFIED → QUOTATION | by itself when the approved quote is **sent** | `POST /v1/approvals/{id}/decision` (approve) | show the badge until it is sent |
| QUOTATION → NEGOTIATION | by itself when the buyer replies | (none) | `422 needs_quote_sent` if moved by hand too early |
| → READY_TO_CLOSE | by itself when Approval 2 is given and the final quote is sent | `POST /v1/approvals/{id}/decision` | `422 needs_final_quote` if moved by hand |
| READY_TO_CLOSE → NEGOTIATION | the salesperson, when the buyer reopens the price | `POST /v1/deals/{id}/stage` | |
| → WON | **Mark WON**, its own action (MFA) | `POST /v1/deals/{id}/won` | `/stage` with WON answers `422 own_action` |
| → LOST | a person, with a reason | `POST /v1/deals/{id}/stage` `{to: "LOST", lost_reason, lost_note}` | `422 needs_lost_reason` lists the reasons |
| LOST → back | the manager or the MD (MFA) | `POST /v1/deals/{id}/reopen` | the deal returns to the stage it was lost from; the AI stays paused |

**Rule for the stage buttons:** show only the stages in `next_stages` of `GET /v1/deals/{id}`, send the
`expected_version` you displayed, and on `409` reload the deal. There is **no PAYMENT stage**.

---

## B. Sign-in, authentication and authorization

The CRM screens and the CMS screens share all of B1 to B8. B9 and B10 are for the website.

### B1. Sign-in (two steps, every time)

```mermaid
flowchart TD
  L["Sign-in screen<br/>email + password"] -->|"POST /v1/auth/login"| R1{"Answer"}
  R1 -->|"401: the detail says why"| L
  R1 -->|"429: locked, Retry-After"| W["Show: try again in N minutes"]
  R1 -->|"200: challenge_token, methods"| M{"Which second step?<br/>methods"}
  M -->|"totp"| T["Code from the authenticator app"]
  M -->|"email"| ES["Send me a code"]
  ES -->|"POST /v1/auth/mfa/email/send"| EC["6-digit code from the work email<br/>valid 10 minutes"]
  T -->|"POST /v1/auth/mfa/totp"| OK{"Tokens"}
  EC -->|"POST /v1/auth/mfa/email/verify"| OK
  OK -->|"401: wrong or reused code, the detail says why"| M
  OK -->|"200: access_token, user, mfa: true<br/>cookie kx_refresh set"| P{"must_change_password?"}
  P -->|"true"| CP["B2: change the one-time password"]
  P -->|"false"| HOME["App home<br/>GET /v1/auth/me for the header"]
```

* `methods` is `["email"]` until the user has an authenticator, then `["totp", "email"]`. Either second step gives
  full rights for the user's role (`mfa: true`). Only the break-glass admin must use the authenticator.
* Keep the `access_token` (15 minutes) **in memory**, never in `localStorage`. The refresh token is an HttpOnly
  cookie the page cannot read (B3).
* Show the API's `detail` text as it is ("there is no account with this email address", "the password is not
  correct", "your one-time password has expired: ask your manager for a new one").

### B2. A new user's first sign-in

```mermaid
flowchart TD
  ADM(["Manager, MD or admin"]) -->|"POST /v1/users (MFA)"| NEW["User created<br/>one-time password shown once, valid 24 h"]
  NEW --> GIVE["Give the one-time password to the person"]
  GIVE --> S1["Person signs in: B1<br/>second step: the email code"]
  S1 --> MC{"must_change_password: true"}
  MC --> CP["Change password screen<br/>POST /v1/auth/password"]
  CP --> EN{"totp_enrolled?"}
  EN -->|"false: offer it"| E1["POST /v1/auth/totp/enrol<br/>show otpauth_uri as a QR code"]
  E1 --> E2["Person scans it, types the first code<br/>POST /v1/auth/totp/confirm"]
  E2 --> HOME["App home<br/>next sign-in may use the app"]
  EN -->|"true, or skipped"| HOME
  GIVE -.->|"more than 24 h later"| EXP["401: expired one-time password"]
  EXP -.->|"POST /v1/users/{id}/one-time-password (MFA)"| NEW
```

* Until the password is changed, every route outside `/v1/auth/*` answers `403` "change your one-time password
  first". Send the user straight to the change-password screen.
* Changing the password ends the user's **other** sessions; the one in use stays signed in.
* Replacing an authenticator that already works needs a sign-in **with** that authenticator: an email-code session
  gets `403` "sign in with your authenticator app to replace it".

### B3. Keeping the session alive (access token 15 min, session 12 h)

```mermaid
sequenceDiagram
  participant UI as CRM or CMS screen
  participant API as Kairox API
  UI->>API: any call with Authorization Bearer access_token
  API-->>UI: 200 data
  Note over UI: about 1 minute before expires_in runs out
  UI->>API: POST /v1/auth/refresh, no body, no Authorization, credentials include
  API-->>UI: 200 new access_token, new kx_refresh cookie (rotated)
  UI->>API: a call with an expired token
  API-->>UI: 401
  UI->>API: POST /v1/auth/refresh (once)
  API-->>UI: 200 new access_token
  UI->>API: repeat the call once
  Note over UI,API: 12 hours after the sign-in the session ends, however often it was refreshed
  UI->>API: POST /v1/auth/refresh
  API-->>UI: 401, cookie cleared
  Note over UI: show the detail, go to the sign-in screen
```

```mermaid
flowchart LR
  T1["Tab 1 needs a new token"] --> LOCK["navigator.locks kx-refresh"]
  T2["Tab 2 needs a new token"] --> LOCK
  LOCK --> CHK{"Another tab already<br/>got a fresh token?"}
  CHK -->|"yes"| USE["Use it"]
  CHK -->|"no"| REF["POST /v1/auth/refresh"]
  REF --> BC["BroadcastChannel kx-auth:<br/>send the new token to every tab"]
```

* **One refresh at a time.** A refresh token used twice ends **every** session of that user (it looks stolen):
  `401` "you were signed out to keep your account safe ...". So one tab refreshes, under a Web Lock, and passes the
  token to the others.
* The cookie lives on path `/v1/auth`; send `credentials: "include"` on `/v1/auth/*` calls only.

### B4. Sign-out, and sessions that end by themselves

```mermaid
flowchart TD
  OUT["User presses Sign out"] -->|"POST /v1/auth/logout, credentials include"| A204["Always 204<br/>cookie cleared"]
  A204 --> DROP["Drop the token from memory<br/>BroadcastChannel kx-auth: logout"]
  DROP --> L["Sign-in screen, every tab"]
  EV["Session ended elsewhere:<br/>password changed, MFA reset, role changed,<br/>account deactivated or deleted"] -.->|"within about 10 s"| C401["Next call: 401<br/>your session has ended / deactivated / deleted"]
  C401 --> SHOW["Show the detail on the sign-in screen"]
  SHOW --> L
```

### B5. Forgotten password

```mermaid
flowchart TD
  F["Sign-in screen: Forgot password?"] --> E["Type the work email"]
  E -->|"POST /v1/auth/password/reset/start"| A202["202 always<br/>a code goes to the work email"]
  A202 --> C["Type the code + a new password<br/>at least 12 characters"]
  C -->|"POST /v1/auth/password/reset/finish"| R{"Answer"}
  R -->|"wrong code, 5 times locks recovery"| C
  R -->|"429"| WAIT["Wait N minutes"]
  R -->|"200: every session ended"| L["Sign in again: B1"]
```

* `202` comes for unknown addresses too (it does not reveal who has an account). At most 3 codes an hour per
  address; only the newest code works.

### B6. Lock-outs, and how a manager clears them

```mermaid
flowchart TD
  WR["Wrong password or code"] --> C1{"5 from one PC (IP)?"}
  C1 -->|"yes"| LIP["That PC locked out of the account<br/>for 15 minutes"]
  WR --> C2{"50 from all PCs together?"}
  C2 -->|"yes"| LAC["The whole account locked"]
  LIP & LAC --> R429["429: try again in N minutes<br/>Retry-After header, seconds"]
  MGR(["Manager, MD or admin"]) -->|"GET /v1/users/{id}/lockouts"| LIST["Users screen: locked PCs"]
  LIST -->|"POST /v1/users/{id}/unlock (MFA)"| FREE["Account and every PC unlocked"]
  MGR -->|"PUT /v1/settings/auth.* (MFA)"| SET["The three numbers are settings:<br/>attempts per PC, per account, minutes"]
  MGR -->|"POST /v1/users/{id}/reset-mfa (MFA)"| RM["Lost phone: sessions end,<br/>sign in with the email code, enrol again"]
```

### B7. What happens on every staff request (authorization)

```mermaid
flowchart TD
  REQ["Screen calls an endpoint<br/>Authorization: Bearer access_token"] --> O{"From a staff origin?"}
  O -->|"no"| X403a["403 or CORS refusal"]
  O -->|"yes"| T{"Token valid and<br/>its session alive?"}
  T -->|"no"| X401["401: refresh once (B3),<br/>else the sign-in screen"]
  T -->|"yes"| PW{"One-time password<br/>still to change?"}
  PW -->|"yes"| X403b["403: change your one-time password first"]
  PW -->|"no"| RO{"Role allowed?"}
  RO -->|"no"| X403c["403: hide this action for the role"]
  RO -->|"yes"| MF{"Endpoint needs MFA<br/>and the token has mfa: false?"}
  MF -->|"yes"| X403d["403: sign in again to do this"]
  MF -->|"no"| OWN{"Record visible to this user?<br/>own deal, covering, takeover"}
  OWN -->|"no"| X403e["403 not_assigned / other_salesperson<br/>or 404"]
  OWN -->|"yes"| RULE{"Business rule"}
  RULE -->|"broken"| X422["422 with reason and detail"]
  RULE -->|"someone changed it meanwhile"| X409["409: reload"]
  RULE -->|"ok"| OK["200 / 201 / 204"]
```

* Errors are `application/problem+json`: show `detail`, and switch on `reason` where an API document lists one.
* A salesperson sees **only their own deals** (and an away colleague's they cover). A NEW deal has no salesperson
  yet: `403 not_assigned`. Another salesperson's deal: `403 other_salesperson`. Show the text, not a blank page.
* While the MD or the manager has **taken a deal over**, the salesperson can read it but not edit or approve
  (`403`).

### B8. Roles and the screens to show them

```mermaid
flowchart LR
  SALES(["sales"]) --> S1["Inbox, pipeline, deal page,<br/>quotes and approvals of own deals,<br/>change requests, orders, contacts,<br/>products, stock, own dashboard"]
  MAN(["manager"]) --> M1["Everything sales sees, on every deal,<br/>plus: price list, catalogue, Excel uploads,<br/>special price, reassign, take over,<br/>users, settings, texts, channels,<br/>kill switch, deleted items, CMS"]
  MD(["md"]) --> D1["Everything the manager sees,<br/>plus: MD dashboard, quote costs.<br/>Passes every manager check"]
  ADM(["admin"]) --> A1["Users, settings, company,<br/>channels, kill switch, DEBUG logs,<br/>CMS. Reads deals, no approvals"]
  CE(["content_editor"]) --> C1["CMS screens only<br/>no CRM access"]
```

| Area (folder in `endpoints.json`) | sales | manager | md | admin | content_editor |
|---|---|---|---|---|---|
| 02 Users and settings | own availability, backups | yes; text edits | yes; text edits | yes, but no text edits; DEBUG logs admin only | no |
| 03 Contacts, companies, deals | own deals | all deals | all deals | reads deals; buyer-data edits refused | no |
| 04 Products, stock, price list | read | edit (MFA) | edit (MFA) | most edits (MFA) | no |
| 05 Quotes, approvals, change requests | own deals | all, special price | all, quote costs | read, ask for quotes; never approves | no |
| 06 Payment, WON, orders | own deals (MFA) | yes (MFA) | yes (MFA) | orders list only | no |
| 07 Dashboards and exports | own dashboard, exports | + manager dashboard | + MD dashboard | salesperson board, exports | no |
| 08 Channels admin | no | yes (MFA) | yes (MFA) | yes (MFA) | no |
| 15 CMS editor | no | yes, + deleted items | yes, + deleted items | yes | yes |

* Build the menu from `GET /v1/auth/me` (`role`). Hide what the role cannot do, but still handle the `403`: the
  server is the judge.
* There is exactly **one MD**. Nobody deletes, deactivates or demotes the MD (`422 md_protected`).

### B9. The website visitor's session (not a staff sign-in)

```mermaid
sequenceDiagram
  participant V as Visitor's browser
  participant TS as Cloudflare Turnstile
  participant API as Kairox API
  V->>TS: widget on the page
  TS-->>V: turnstile_token
  V->>API: POST /v1/public/sessions (turnstile_token, visitor_key, voice_consent, context)
  API-->>V: 201 session_id, session_token (2 h), voice_available
  V->>API: messages, events, identify, voice with Authorization Bearer session_token
  API-->>V: 200
  Note over V: token expired (up to 24 h) or the visitor turns voice on
  V->>API: POST /v1/public/sessions/{id}/renew (voice_consent)
  API-->>V: 200 a new token for the SAME session
  Note over V: never start a new session for the same visit: a new session is a new visitor
```

### B10. Which origin may call what

```mermaid
flowchart LR
  WO["Website origin<br/>KX_APP_CORS_PUBLIC_ORIGINS"] -->|"allowed, no credentials"| P["v1/public/*<br/>v1/content/*"]
  WO -->|"refused 403"| AU["v1/auth/*"]
  WO -->|"no CORS"| ST["staff routes"]
  CO["CRM and CMS origins<br/>KX_APP_CORS_ORIGINS"] -->|"allowed, cookie on v1/auth only"| AU
  CO -->|"Bearer access token"| ST
```

---

## C. Website (Rizwan)

### C1. The visitor's journey

```mermaid
flowchart TD
  L["Landing: the factory scene"] --> CH{"The visitor"}
  CH -->|"presses Enter the factory"| V["Voice: C8"]
  CH -->|"opens the chat"| C["Chat: C2, C3"]
  CH -->|"only browses"| B["Pages from the CMS: C10<br/>one greeting after about 40 s: C5"]
  V & C --> T["The AI moves the page:<br/>families, products, factory tour, Contact (C4)"]
  T --> Q["Qualification inside the conversation<br/>no form needed"]
  Q --> CD["Contact details typed in the chat: C6"]
  CD --> HO["Handover: the summary and the quote<br/>go to the buyer's chosen channel"]
  B --> F["Contact page enquiry form: C7"]
  F --> K["The chat goes on and asks for what is missing"]
```

### C2. Start or continue a session

```mermaid
flowchart TD
  LOAD["Page load"] --> VK{"kx_visitor_key in localStorage?"}
  VK -->|"no"| MK["Create a random id, keep it 90 days"]
  VK -->|"yes"| USEK["Use it"]
  MK & USEK --> CT{"URL has ?continue=token?"}
  CT -->|"yes"| S1["POST /v1/public/sessions<br/>with continue_token"]
  CT -->|"no"| S2["POST /v1/public/sessions<br/>when the chat opens or voice starts"]
  S1 --> R{"continued?"}
  R -->|"true"| WB["Open the chat: Welcome back<br/>same buyer, same deals"]
  R -->|"false: old link"| ORD["Ordinary visit"]
  S2 --> ORD
  WB & ORD --> KEEP["Keep session_token in memory or sessionStorage"]
```

* Both calls need the Turnstile token. `403` = Turnstile failed: reload the widget.
* A visitor recognised by the key or the link gets **no greeting** (C5).

### C3. One chat turn, streamed

```mermaid
sequenceDiagram
  participant P as Assistant panel
  participant API as Kairox API
  P->>API: POST /v1/public/sessions/{id}/messages (text, language, context), Accept text/event-stream
  API-->>P: event status "Preparing your answer..."
  API-->>P: event action (move the page now, C4)
  API-->>P: event status "Looking up aluminium containers..."
  API-->>P: event delta (the reply, a sentence at a time)
  API-->>P: event delta
  API-->>P: event done (language, handed_over)
  Note over P: or event error (status, code, message) instead of done: show message
  Note over P: no answer takes more than 25 s: past that a short holding line comes
```

* Show `status` as one grey line under the typing dots, replaced by the next one and then by the reply; never keep
  it in the history.
* **Keep the stream open while the page moves.** Navigate with `router.push`; a full page load ends the stream and
  the visitor never sees the reply.
* Send `context` (`path`, `page`, `locale`, `family`, `product_id`, `quick_view_id`, `section`, `enquiry_list`,
  `input`) with every message. Show the reply as plain text with its line breaks (`white-space: pre-line`).
* `done.handed_over: true`: show "Our sales team is preparing your quotation; you'll receive it on <channel>".

### C4. Doing the assistant's site actions

```mermaid
flowchart LR
  A["action arrives<br/>stream, JSON answer, or voice data channel"] --> SEEN{"This id done before?"}
  SEEN -->|"yes"| SKIP["Ignore it"]
  SEEN -->|"no"| Q["Put it in the queue"]
  Q --> RUN{"type"}
  RUN -->|"show_family"| F["Family page"]
  RUN -->|"show_product, view page"| PP["Product page /products/id"]
  RUN -->|"show_product, view quick"| QV["Quick view /products?p=id"]
  RUN -->|"navigate"| N["resolved.path_en or path_ar<br/>by the PAGE locale"]
  RUN -->|"scroll_to"| S["Scroll to the section id"]
  RUN -->|"factory_tour"| FT["Factory film at chapter, seconds"]
  RUN -->|"add_to_enquiry"| EL["Add to the enquiry list"]
  F & PP & QV & N & S & FT & EL --> NEXT["Next action when the animation ends"]
  USER["Visitor scrolls or clicks"] -.->|"cancel"| Q
```

* Never act on an `ask_contact` or `fill_enquiry` from an old session: they are retired (no contact card, C6).
* No action carries a selector, a free URL or a price; the backend checked each one against the CMS site map.

### C5. The greeting and the nudges (the site runs the timers)

```mermaid
flowchart TD
  NEWV["New visitor, has not written"] -->|"about 40 s, timer paused while typing"| G["POST .../events type greeting"]
  G --> RP{"reply?"}
  RP -->|"text"| SHOW["Show it as an assistant message"]
  RP -->|"empty"| NOTHING["Show nothing, never an error"]
  WR["Visitor has written or spoken once"] --> D1["20 s on one product:<br/>product_dwell, once per opening"]
  WR --> D2["Added to the enquiry list:<br/>enquiry_add"]
  WR --> D3["45 s idle on Contact:<br/>idle, any move restarts it"]
  D1 & D2 & D3 -->|"POST /v1/public/sessions/{id}/events"| RP
  MV["Page changes, product opens"] -->|"page_view, product_open: only saves the place"| API["events"]
```

* Send **no** event while the assistant is answering (from the message until `done`) and **none during a voice
  call**. The backend decides if a nudge is due (each kind once a visit, 90 s after the last message).

### C6. Contact details typed in the chat (no card)

```mermaid
flowchart TD
  AI["Assistant asks in plain words:<br/>name, phone or email, the channel"] --> TY["Visitor types them in the normal box"]
  TY -->|"POST .../messages"| READ["Backend reads them from the message<br/>the visitor's words are the consent"]
  READ --> CHK["Assistant lists them back on separate lines:<br/>Is everything correct?"]
  CHK --> YES["Visitor: yes<br/>CRM shows the double tick"]
  YES --> HO["done.handed_over: true<br/>show the handover line"]
  TY -.->|"site calls identify when the visitor typed a phone or email"| ID["POST .../identify"]
  ID --> R{"Answer"}
  R -->|"200 ok: true, always"| OKK["Nothing to show"]
  R -->|"422 invalid, field"| ERR["Show detail next to the field"]
  AI -->|"buyer chose WhatsApp or Telegram"| LINK["Reply carries a wa.me or t.me link:<br/>make links tappable"]
```

* `identify` never says whether the buyer was known. A returning buyer is recognised only after they give their
  phone or email.
* `POST /v1/public/sessions/{session_id}/contact` was the old contact card's call. With no card the backend reads
  the details from the message itself, so a new chat does not need it (`FRONTEND_CHANGES_16DEC.md` §4).

### C7. The enquiry form on the Contact page

```mermaid
flowchart TD
  F["Enquiry form<br/>products, quantity, region, city,<br/>name, phone or email, channel,<br/>two unticked consent ticks"] --> HAS{"Chat open?"}
  HAS -->|"yes"| W1["POST /v1/public/enquiries<br/>with session_id + session token"]
  HAS -->|"no"| W2["POST /v1/public/enquiries<br/>with turnstile_token"]
  W1 & W2 --> R{"Answer"}
  R -->|"422 empty: no phone or email"| F
  R -->|"422 invalid, field"| F
  R -->|"201 reference, reply, telegram_url"| OK["Show: We have your enquiry W-..."]
  OK --> TG{"channel telegram<br/>and telegram_url?"}
  TG -->|"yes"| BTN["Button: Continue on Telegram"]
  OK --> RP["reply: show as an assistant message<br/>the chat keeps asking for what is missing"]
```

### C8. Voice (Enter the factory)

```mermaid
sequenceDiagram
  participant P as Page
  participant API as Kairox API
  participant LK as LiveKit room
  P->>API: session with voice_consent true (C2, or renew)
  P->>API: POST /v1/public/sessions/{id}/voice
  API-->>P: livekit_url, token (30 min), room
  Note over P: 422 text_only (Sinhala or no voice): use the chat. 422 no_voice_consent: renew with voice_consent
  P->>LK: room.connect, publish the microphone
  LK-->>P: agent audio, recording notice once a visit
  LK-->>P: data kx.site.actions (do them as in C4)
  LK-->>P: data kx.captions (visitor and assistant lines)
  P->>LK: data kx.site.context when the visitor moves
  P->>LK: data kx.chat.in when the visitor types during the call
```

* Keep the room connection in the root layout and move with `router.push`, so a call survives a page change.

### C9. What the website shows when something fails

```mermaid
flowchart LR
  E{"Status"} -->|"401"| N1["Session expired: renew (B9)"]
  E -->|"403"| N2["Turnstile failed or wrong session:<br/>reload the widget"]
  E -->|"422"| N3["Show detail; next to the field if field is set"]
  E -->|"429"| N4["Please slow down, retry in a few seconds"]
  E -->|"503"| N5["Show the API message and the form<br/>or WhatsApp click-to-chat"]
  E -->|"network failure only"| N6["I'm not available right now"]
```

### C10. Content: how a CMS change reaches the website

```mermaid
sequenceDiagram
  participant ED as CMS screen
  participant API as Kairox API
  participant WEB as Website (Next.js)
  ED->>API: PUT draft, then POST .../publish
  API-->>WEB: POST /api/revalidate (signed, tags and paths)
  WEB->>WEB: check X-Kx-Signature and timestamp, revalidateTag, revalidatePath
  WEB->>API: GET /v1/content/... (tagged fetch, revalidate 60)
  API-->>WEB: fresh content
  Note over WEB: live within about a minute. Fallback: revalidate 60 heals a missed call
```

* Reads: `GET /v1/content/site`, `/pages/{slug}`, `/families`, `/products`, `/products/{product_id}`,
  `/collections/{collection}`, `/sitemap`, `/redirects`, `/manifest` (the site map the assistant uses).
* Preview: the CMS opens `{website}/api/draft?token=...`; in draft mode add `?preview=<token>` to the reads (E1).
* Section ids are a contract with the assistant: never rename one.

---

## D. CRM screens (Nishath)

### D1. The app shell after sign-in

```mermaid
flowchart TD
  IN["Signed in: B1"] --> ME["GET /v1/auth/me<br/>name, role, languages, alert channels"]
  ME --> NAV["Menu by role: B8"]
  NAV --> HOME{"Start page<br/>a suggestion"}
  HOME -->|"sales"| INB["Inbox: D2"]
  HOME -->|"manager, MD"| DASH["Dashboard: D21"]
  HOME -->|"admin"| SETS["Settings: D23"]
  ME --> POLL["Every 30 s while visible:<br/>GET /v1/inbox, the open deal,<br/>GET /v1/notifications"]
  ME --> PUSH["Browser notifications: D26"]
  ME --> TGL["Get alerts on Telegram:<br/>GET /v1/auth/me/telegram-link"]
```

### D2. The inbox: what each item opens

```mermaid
flowchart LR
  INB["GET /v1/inbox<br/>items with due_at and overdue"] --> K{"kind"}
  K -->|"approval, special_price"| AP["Approval screen: D7"]
  K -->|"change_request"| CR["Change request card: D9"]
  K -->|"below_minimum"| SP["Deal page: special price, D8"]
  K -->|"pricing_needed"| QH["Quote by hand: D6"]
  K -->|"final_quote_needed"| FQ["Make the final quote: D10"]
  K -->|"closing_reminder"| WON["Mark WON or record payment: D10"]
  K -->|"winback"| WB["Win-back panel: D12"]
  K -->|"buyer_message, ai_review"| DP["Deal page, reply: D14"]
  K -->|"tell_buyer_decline, phone_unreached"| TB["Deal page: tell or reach the buyer, D14"]
  K -->|"optout_review"| OO["Opt-out: D16"]
  K -->|"lost_proposal"| LO["Mark LOST or dismiss: D12"]
  K -->|"unverified_email"| UV["Deal timeline, sender not verified warning"]
  TB & OO & LO & FQ & WON --> DONE["Done: POST /v1/tasks/{task_id}/done<br/>many: POST /v1/tasks/done"]
```

* `ref_id` of an item is the record it points to (the approval, the change request or the task).
* **Done** works for six kinds only: `phone_unreached`, `optout_review`, `tell_buyer_decline`, `lost_proposal`,
  `final_quote_needed`, `closing_reminder`. The others close by themselves when the work is done (an approval
  decided, a special price set, a quote made by hand, a win-back sent or skipped): Done answers `422
  closes_itself`, so hide it there.

### D3. The pipeline

```mermaid
flowchart TD
  P["Pipeline screen"] --> V{"View"}
  V -->|"by buyer, the default"| BB["GET /v1/deals/buyers<br/>one card per buyer, their deals inside"]
  V -->|"by stage"| BS["GET /v1/deals<br/>columns by stage"]
  BB & BS --> FL["Filters: stage, owner_user_id, contact_id,<br/>country, product, value, opted_out,<br/>unassigned, escalated; cursor pages"]
  BB --> NI["identified false:<br/>Website visitor, not identified"]
  BB & BS --> CARD["Card: deal number, products, stage,<br/>Quotation in progress badge, double tick"]
  CARD --> DP["Deal page: D4"]
  P -->|"+ New deal"| ND["D5"]
```

### D4. The deal page: what loads and which buttons show

```mermaid
flowchart LR
  OPEN["Open a deal"] --> G["GET /v1/deals/{id}<br/>buyer, stage, next_stages, AI state,<br/>ai_summary, open_request, taken_over_channels"]
  OPEN --> TL["GET /v1/deals/{id}/timeline<br/>messages, calls, stage changes, AI actions"]
  OPEN --> QS["GET /v1/deals/{id}/quotes<br/>every version, newest first"]
  G --> ST{"stage"}
  ST -->|"NEW, QUALIFIED"| B1["Lines: add, edit, delete<br/>Request quote, Quote by hand"]
  ST -->|"QUOTATION, NEGOTIATION"| B2["Revise quote, change requests,<br/>Make the final quote"]
  ST -->|"READY_TO_CLOSE"| B3["Record payment, Mark WON,<br/>back to NEGOTIATION"]
  ST -->|"WON"| B4["Order tracking, later payment"]
  ST -->|"LOST"| B5["Reopen (manager, MD), win-back"]
  OPEN --> ALW["Always on the page: stage buttons<br/>from next_stages, notes, reply, call,<br/>take over, pause follow-ups, opt-out"]
```

* Stage moves: `POST /v1/deals/{id}/stage` (A3). Internal note: `POST /v1/deals/{id}/notes`.
* Lines: `POST /v1/deals/{id}/requirements`, `PATCH` and `DELETE /v1/deals/{id}/requirements/{requirement_id}`.
* A line in another language has `summary_en` beside it on the timeline: show both, the English marked
  "Translated".

### D5. A deal by hand

```mermaid
flowchart TD
  F["New deal form<br/>a product description +<br/>a phone or an email"] -->|"POST /v1/deals"| R{"Answer"}
  R -->|"422: the detail says what is missing"| F
  R -->|"201"| Q["Deal is QUALIFIED at once"]
  Q --> O{"Who made it?"}
  O -->|"salesperson"| MINE["It is theirs"]
  O -->|"manager, MD"| ASG["Usual assignment picks the salesperson"]
  MINE & ASG --> LV{"Details level"}
  LV -->|"basic"| PN["Pricing needed: the salesperson<br/>quotes it by hand, D6"]
  LV -->|"full"| AQ["The automatic quotation, D6"]
```

### D6. The quote: request, problems, quote by hand

```mermaid
flowchart TD
  RQ["Request quote<br/>POST /v1/deals/{id}/quotes"] --> R{"Answer"}
  R -->|"201 a quote version"| WAIT["Approval 1 waits<br/>badge: Quotation in progress"]
  R -->|"422 with requirement_id, sku and reason:<br/>line_not_matched, line_no_quantity,<br/>priced_by_hand, price_missing,<br/>below_moq, outside_tiers"| FIX{"Fix the line<br/>or quote by hand?"}
  FIX -->|"line_not_matched"| PICK["Item picker:<br/>PATCH .../requirements/{requirement_id}"]
  PICK --> RQ
  FIX -->|"by hand"| QM["POST /v1/deals/{id}/quotes/manual<br/>prices typed by the salesperson"]
  QM --> MIN{"At or above the minimum?"}
  MIN -->|"yes"| WAIT
  MIN -->|"no, or no minimum known"| MGR["Manager first, then Approval 1"]
  MGR --> WAIT
  WAIT --> D7["Approval screen: D7"]
  REV["Revise quote<br/>POST /v1/deals/{id}/quotes/revise<br/>with freight, delivery, terms"] --> WAIT
```

* After the final quote, `quotes/revise` answers `422 reason: stage` until the deal is moved back to NEGOTIATION.
* The quote PDF the buyer got: `GET /v1/quote-versions/{version_id}/pdf`. Quote costs: `GET
  /v1/quote-versions/{version_id}/costs`, MD only, not on the v1 screens.

### D7. The approval screen (Approval 1, revisions, Approval 2, special price)

```mermaid
flowchart TD
  OPEN["GET /v1/quote-versions/{version_id}<br/>lines, cartons, terms, delivery, totals,<br/>the buyer's currency + AED once"] --> DEC{{"Person decides, MFA<br/>POST /v1/approvals/{id}/decision"}}
  DEC -->|"approve"| SENT["Quote sent to the buyer<br/>on the deal's channels"]
  DEC -->|"correct + note"| BACK["Back to the AI or the salesperson<br/>to correct, a new version comes"]
  DEC -->|"reject + note"| REJ["Version rejected"]
  SENT --> K{"kind"}
  K -->|"initial, revision, counter"| QU["Deal: QUOTATION, or stays NEGOTIATION"]
  K -->|"final (Approval 2)"| RC["Deal: READY_TO_CLOSE<br/>the salesperson takes the channel"]
  K -->|"special_price, manager or MD"| SP["Price unlocked for this version:<br/>now the salesperson approves the quote"]
  MGR(["Manager, MD"]) -->|"GET /v1/approvals"| LIST["Approvals open with SLA deadlines,<br/>or decided"]
  LIST --> OPEN
```

* A reject or a correction needs a note. `409` = the approval was already decided: reload.
* Show the names, not ids: `decided_by_name`, `approver_name`, and on each version `sent_at` and `sent_channels`.

### D8. Below the minimum: the special price

```mermaid
flowchart TD
  B["Buyer pushes below the minimum"] --> AI["AI gives a holding line,<br/>the chat goes on"]
  AI -.->|"alerts: 0, 30, 60, 120 min"| INB["Inbox below_minimum<br/>salesperson and manager"]
  INB --> M{{"Manager or MD, MFA"}}
  M -->|"set a special price<br/>POST /v1/deals/{id}/offer"| OK["The AI may state that price"]
  M -->|"decline<br/>POST /v1/deals/{id}/offer/decline"| NO["Inbox tell_buyer_decline:<br/>the salesperson tells the buyer"]
  SALES(["Salesperson"]) -.->|"may propose one,<br/>the manager approves it in D7"| M
```

### D9. A change request card

```mermaid
stateDiagram-v2
  [*] --> open: the AI raises it from the buyer's words
  open --> in_progress: Take it
  in_progress --> resolved: the revised version approved and sent
  open --> resolved: the revised version approved and sent
  open --> declined: Decline with a reason
  in_progress --> declined: Decline with a reason
  resolved --> [*]
  declined --> [*]
```

| Button | Endpoint |
|---|---|
| list (oldest due first), counts | `GET /v1/change-requests`, `GET /v1/change-requests/counts` |
| open the card (buyer's words, current vs requested) | `GET /v1/change-requests/{cr_id}` |
| Take it | `POST /v1/change-requests/{cr_id}/start` |
| Revise quote (goes to Approval 1, D7) | `POST /v1/change-requests/{cr_id}/revise` |
| Resolved, new version sent | `POST /v1/change-requests/{cr_id}/resolve` |
| Decline (the buyer is told the reason) | `POST /v1/change-requests/{cr_id}/decline` |

### D10. From the final quote to WON

```mermaid
flowchart TD
  AG["Buyer agrees"] --> AI{"Could the AI make<br/>the final quote?"}
  AI -->|"yes, usually"| FV["Final version drafted"]
  AI -->|"no: agreed on the phone, taken-over channel ...<br/>inbox final_quote_needed"| MK["Make the final quote<br/>POST /v1/deals/{id}/final-quote"]
  MK --> FV
  FV --> A2{{"Approval 2, MFA: D7"}}
  A2 -->|"approve"| RC["READY_TO_CLOSE<br/>Order locked: final quote sent"]
  RC -->|"buyer reopens the price"| NEG["Stage back to NEGOTIATION"]
  RC -.->|"2 working days, no payment"| REM["Inbox closing_reminder"]
  RC --> PAY["Record payment, optional<br/>POST /v1/deals/{id}/payments (MFA)"]
  RC --> WON{{"Mark WON, MFA<br/>POST /v1/deals/{id}/won<br/>advance and re-order date optional"}}
  PAY --> WON
  WON --> ORD["WON, order created: D11"]
```

* Nothing about payment in quotes or AI messages: payment is the salesperson's, by hand.

### D11. Orders

```mermaid
stateDiagram-v2
  [*] --> in_production: Mark WON creates it
  in_production --> ready
  ready --> shipped
  shipped --> delivered
  in_production --> cancelled: manager or MD
  ready --> cancelled: manager or MD
  delivered --> [*]
  cancelled --> [*]
```

* List: `GET /v1/orders` (a salesperson: their own). Update: `PATCH /v1/deals/orders/{order_id}` `{status,
  on_date, tracking_ref}` (the tracking number is optional, #402). WON takes the stock down, a cancel gives it back
  (#396). The buyer is told when that is set up.

### D12. LOST, reopen, win-back

```mermaid
flowchart TD
  L["Mark LOST<br/>POST /v1/deals/{id}/stage, to LOST,<br/>lost_reason + lost_note"] --> LOST["LOST"]
  SYS["No reply after the last follow-up"] -.->|"inbox lost_proposal"| L
  LOST -.->|"3 days later"| WB["Inbox winback"]
  WB --> G["GET /v1/deals/{id}/winback<br/>status: drafting, ready, write, sent, skipped"]
  G -->|"ready: edit the draft"| S["POST /v1/deals/{id}/winback<br/>action send, text"]
  G -->|"not this time"| K["POST /v1/deals/{id}/winback<br/>action skip"]
  S -->|"422 unapproved_price, opt_out,<br/>template, no_address ..."| G
  LOST --> RO{{"Reopen, manager or MD, MFA<br/>POST /v1/deals/{id}/reopen"}}
  RO --> BACK["Back to the stage it was lost from<br/>AI paused until a person resumes it"]
```

### D13. Takeover, the AI and follow-ups

```mermaid
flowchart LR
  DP["Deal page"] --> T1["Take over chat, one channel or all<br/>POST /v1/deals/{id}/channels/takeover"]
  T1 --> Q["The AI is quiet on that channel<br/>a buyer message there becomes a staff notice"]
  Q --> T2["Give back to AI<br/>POST /v1/deals/{id}/channels/release"]
  DP --> AIP["Pause or resume the AI on every buyer channel<br/>POST /v1/deals/{id}/ai, enabled"]
  DP --> F1["Pause follow-ups<br/>POST /v1/deals/{id}/followups/pause"]
  F1 --> F2["Resume follow-ups: a new day 2, 5, 10, 17, 24 run<br/>POST /v1/deals/{id}/followups/resume"]
  MGR(["Manager, MD"]) --> TK["Take over the whole deal<br/>POST /v1/deals/{id}/takeover"]
  TK --> RD["Salesperson: read only"]
  RD --> HB["Hand back<br/>POST /v1/deals/{id}/handback"]
  MGR --> RA["Reassign<br/>POST /v1/deals/{id}/reassign"]
  MGR --> QR["Keep refreshing this quote<br/>PUT /v1/deals/{id}/quote-refresh"]
```

* The website chat is never taken over or paused. No channel is taken over by itself.
* Who covers an away colleague: `GET /v1/users/backups`; going away: `PUT /v1/users/{user_id}/availability`.

### D14. Replying to the buyer and calling

```mermaid
flowchart LR
  R["Reply box on the deal page"] -->|"POST /v1/deals/{id}/messages<br/>text + client_key (a new UUID per message)"| A{"Answer"}
  A -->|"200"| OK["Sent on the same channel and company number,<br/>signed with the salesperson's name"]
  A -->|"422 window_closed: WhatsApp 24 h passed"| RT["Offer: Send the re-open message<br/>same call with reopen_template true"]
  A -->|"422 unapproved_price, amounts"| RV["Tell the salesperson: revise the quote instead"]
  A -->|"422 opt_out"| OO["The buyer said stop on that channel"]
  C["Call button"] -->|"POST /v1/deals/{id}/call + client_key"| CA{"Answer"}
  CA -->|"200"| RING["The salesperson's phone rings first,<br/>then the buyer, from the company number"]
  CA -->|"422 no_staff_phone, no_address, opt_out"| CE["Show detail"]
  PC["Shared my own number with the buyer"] -->|"POST /v1/deals/{id}/personal-contact-shared"| NOTE["Recorded on the timeline"]
```

### D15. Contacts and companies

```mermaid
flowchart TD
  S["Search contacts<br/>GET /v1/contacts"] --> C["Contact page<br/>GET /v1/contacts/{contact_id}<br/>double tick, deals, expired details"]
  C -->|"edit name, channel, time zone,<br/>phone, email, Telegram + note<br/>PATCH /v1/contacts/{contact_id}"| R{"Answer"}
  R -->|"200"| C
  R -->|"409: another buyer holds this phone or email"| CL["These details now belong to this buyer<br/>POST /v1/contacts/{contact_id}/claim-details<br/>note required"]
  CL --> C
  C -->|"manager, MD, MFA"| DEL["DELETE /v1/contacts/{contact_id}<br/>soft delete"]
  CO["Companies<br/>GET /v1/companies, POST"] --> C1["GET /v1/companies/{company_id}<br/>PATCH, DELETE (manager, MD, MFA)"]
```

### D16. A buyer's stop, and deleting a buyer's data

```mermaid
flowchart TD
  STOP["The buyer said stop to the salesperson"] -->|"POST /v1/deals/{id}/opt-out<br/>with the buyer's own reason"| BADGE["Opted out badge<br/>messages to that buyer refused"]
  UNC["An unclear stop outside a conversation"] -.->|"inbox optout_review"| REVIEW["Salesperson decides:<br/>opt-out, or Done"]
  REQ["Buyer asks to delete their data"] -.->|"every channel stops,<br/>the manager is alerted"| ER{{"Manager or MD, MFA<br/>POST /v1/deals/{id}/buyer/erase"}}
  ER --> HID["Buyer and deals hidden,<br/>in Deleted items for 30 days, then final"]
```

* The AI may add a stop, never remove one. A stop counts only on the channel it was said on.

### D17. Products and price tiers (one at a time)

```mermaid
flowchart TD
  L["Products<br/>GET /v1/products"] --> P["Product<br/>GET /v1/products/{product_id}"]
  L --> ADD["Add product, manager or MD, MFA<br/>POST /v1/products"]
  ADD --> P
  P --> ED["Edit MOQ, delivery days, pieces per unit,<br/>units per carton, quotable, MFA<br/>PATCH /v1/products/{product_id}"]
  P --> H["History<br/>GET /v1/products/{product_id}/history"]
  P --> T["Price tiers<br/>GET /v1/products/{product_id}/price-tiers"]
  T --> TA["Add a tier, MFA<br/>POST .../price-tiers"]
  T --> TC["Change or delete a tier, MFA<br/>PATCH, DELETE /v1/price-tiers/{tier_id}"]
  TA & TC --> R{"Answer"}
  R -->|"422 tier_overlap, tier_id"| HL["Highlight the overlapping tier"]
  R -->|"200"| T2["Reload the tiers"]
  L --> UP["Unpriced products, manager, MD<br/>GET /v1/products/unpriced"]
  L --> OUT["Quotes with outdated prices<br/>GET /v1/quotes/outdated"]
  OUT -->|"one click, MFA<br/>POST /v1/quotes/outdated/reprice"| RS["Updated quotes sent;<br/>skipped ones listed with the reason"]
```

### D18. Excel uploads: check first, then apply

```mermaid
flowchart TD
  subgraph WB["Product workbook"]
    W1["Download current catalogue<br/>GET /v1/catalogue/workbook"] --> W2["Staff edit cells"]
    W2 --> W3["POST /v1/catalogue/workbook/preview<br/>saves nothing: errors, warnings, changes, token"]
    W3 -->|"ok false: fix the file"| W2
    W3 -->|"ok true"| W4["POST /v1/catalogue/workbook/apply?token=...<br/>the SAME file"]
    W4 -->|"409: catalogue changed"| W3
    W4 -->|"200"| W5["Saved; website texts go to the CMS as drafts"]
  end
  subgraph PL["Price list"]
    P1["GET /v1/price-list/export"] --> P2["POST /v1/price-list/import?dry_run=true<br/>tiers old and new, errors, expiring quotes"]
    P2 -->|"needs_confirm"| P3["Extra confirm: a big price move"]
    P2 --> P4["POST /v1/price-list/import<br/>confirm=true when asked"]
    P3 --> P4
    P4 -->|"422 price_list_rows, price_list_big_change"| P2
  end
  HIS["Import history<br/>GET /v1/catalogue/imports<br/>GET /v1/price-list/history"]
  W5 --> HIS
  P4 --> HIS
```

* Both uploads: manager, MD or admin, with the two-step sign-in (MFA).
* Keep the uploaded file in browser memory between the check and apply; send `file_name` with it.

### D19. ERP items as the products' variants

```mermaid
flowchart TD
  F["ERP stock file from AppSoft"] -->|"POST /v1/catalogue/erp-import?dry_run=true"| CHK["Report: no website link, links to confirm,<br/>no_category rows, new CMS draft products"]
  CHK -->|"POST /v1/catalogue/erp-import"| SAVED["Imported; stock updated"]
  SAVED --> LIST["ERP items screen<br/>GET /v1/catalogue/erp-items<br/>show the Excel row as it is"]
  LIST --> FS["Manager: for sale on or off<br/>PUT /v1/catalogue/products/{sku}/for-sale"]
  LIST --> WL["Admin or manager: link to a website product<br/>PUT /v1/catalogue/products/{sku}/website-link"]
  LIST --> VAR["A website product's variants<br/>GET /v1/catalogue/website-products/{cms_product_id}/variants"]
  MGR(["Manager, MD, MFA"]) --> COST["ERP costs<br/>GET /v1/catalogue/erp-costs"]
```

### D20. Stock, FX rates and material rates

```mermaid
flowchart LR
  ST["Stock table<br/>GET /v1/stock"] --> SP["Set a quantity, manager or admin<br/>PUT /v1/stock"]
  ST --> SH["One item's changes<br/>GET /v1/stock/{stock_id}/history"]
  FX["FX rates, automatic daily<br/>GET /v1/fx-rates"] --> FO["Manager's rate for a day, MFA<br/>POST /v1/fx-rates"]
  MR["Material rate proposals<br/>GET /v1/price-proposals"] --> A["Approve, MFA<br/>POST /v1/price-proposals/{rate_id}/approve"]
  MR --> R["Reject, MFA<br/>POST /v1/price-proposals/{rate_id}/reject"]
  MR --> FR["How old each rate is<br/>GET /v1/materials/freshness"]
```

### D21. Dashboards and exports

```mermaid
flowchart LR
  S(["sales"]) --> D1["GET /v1/dashboards/salesperson"]
  M(["manager"]) --> D2["GET /v1/dashboards/manager"]
  M --> D0["GET /v1/dashboard/summary"]
  MD(["md"]) --> D3["GET /v1/dashboards/md"]
  MD --> D2
  ANY(["sales, manager, MD, admin"]) --> EX["GET /v1/exports/{entity}?format=csv or xlsx<br/>deals, contacts, companies, orders, products"]
```

* An unknown query parameter answers `422 unknown_parameter` with `fields`: show it.

### D22. Users (manager, MD, admin)

```mermaid
flowchart LR
  L["Users screen<br/>GET /v1/users<br/>MFA state, lock state, temp_password_expires_at"]
  L --> ADD["Add user, MFA<br/>POST /v1/users"]
  L --> NP["New one-time password, MFA<br/>POST /v1/users/{user_id}/one-time-password"]
  ADD & NP --> OTP["One-time password shown once,<br/>valid 24 h: B2"]
  L --> ED["Edit role, active, phone, languages,<br/>countries, categories, MFA<br/>PATCH /v1/users/{user_id}"]
  L --> RM["Lost authenticator, MFA<br/>POST /v1/users/{user_id}/reset-mfa"]
  L --> LK["Locked PCs and Unlock: B6"]
  L --> DEL["Delete, MFA<br/>DELETE /v1/users/{user_id}"]
  DEL --> R{"Answer"}
  R -->|"refused: md_protected, or your own account"| NO["Show detail"]
  R -->|"done: soft delete"| DI["In Deleted items: D25"]
```

### D23. Settings, message texts and company details

```mermaid
flowchart LR
  S["Settings<br/>GET /v1/settings"] --> S1["Change one value, MFA<br/>PUT /v1/settings/{key}"]
  FF["Feature switches<br/>GET /v1/feature-flags"] --> F1["Switch on or off, MFA<br/>PUT /v1/feature-flags/{key}"]
  TX["Message texts<br/>GET /v1/texts"] --> T1["Edit the English, manager or MD, MFA<br/>PUT /v1/texts/{key}"]
  T1 --> TR{"Answer"}
  TR -->|"422 invalid_text"| T2["Keep the placeholders"]
  TR -->|"200"| T3["Live in 30 s, translating"]
  TX --> RS["Back to built-in, MFA<br/>POST /v1/texts/{key}/reset"]
  TX --> TH["History<br/>GET /v1/texts/{key}/history"]
  TX --> TM["Translate all missing, MFA<br/>POST /v1/texts/translate-missing"]
  CO["Company details<br/>GET /v1/company"] --> C1["Edit, MFA; a bank change<br/>alerts the MD and the manager<br/>PATCH /v1/company"]
  CO --> C2["Logo, MFA<br/>PUT or DELETE /v1/company/logo"]
```

### D24. Channels, templates, kill switch and DEBUG logs

```mermaid
flowchart TD
  CA["Company numbers and mailboxes<br/>GET /v1/admin/channel-accounts"] --> CA1["Add or change, MFA<br/>POST, PATCH .../{account_id}"]
  MT["Message templates, every version<br/>GET /v1/admin/message-templates"] -->|"MFA: PUT"| SUB["WhatsApp: a new version submitted to Meta<br/>email: live at once"]
  SUB -->|"Meta's decision, MFA<br/>POST .../{template_id}/status"| LIVE["approved: live, the old one superseded"]
  KS["Kill switch<br/>GET /v1/admin/kill-switch"] --> K1["Set the level, MFA: off, marketing,<br/>calls, text_only, hold<br/>PUT /v1/admin/kill-switch"]
  KS --> K2["One channel on or off, MFA<br/>PUT .../channels/{channel}"]
  ADM(["admin only, MFA"]) --> DBG["DEBUG logs window<br/>GET, POST, DELETE /v1/admin/logging/debug"]
```

### D25. Deleted items (manager, MD)

```mermaid
flowchart TD
  DEL["Any soft delete:<br/>deal, line, contact, company,<br/>product, tier, user, task"] --> LIST["Deleted items<br/>GET /v1/deleted"]
  LIST --> ONE["One item in full<br/>GET /v1/deleted/{kind}/{row_id}"]
  ONE --> HIS["Its history<br/>GET /v1/deleted/{kind}/{row_id}/history"]
  ONE -->|"Restore, MFA<br/>POST /v1/deleted/{kind}/{row_id}/restore"| BACK["Back in every list"]
```

* Never deleted: a deal with an order or a payment, a contact with open deals, your own account, the MD. Sent
  quotes, given approvals, the audit history, consent proofs and messages are read only.
* Soft delete of a task: `DELETE /v1/tasks/{task_id}` (manager, MD, MFA).

### D26. Notifications

```mermaid
flowchart TD
  EV["Approval waiting, special price,<br/>buyer message on a taken channel ..."] --> IN["In-app list<br/>GET /v1/notifications, 50 a page"]
  IN --> RD["Mark read<br/>POST /v1/notifications/read"]
  SW["The CRM's service worker"] -->|"GET /v1/push/public-key"| K["VAPID key"]
  K -->|"POST /v1/push/subscriptions"| BR["Browser notifications on"]
  BR -->|"POST /v1/push/subscriptions/remove"| OFF["off"]
  EV -.-> TG["Telegram, WhatsApp, email alerts<br/>per the user's alert channels"]
```

---

## E. CMS screens (Nishath)

Sign-in is the same as the CRM (B1 to B8). Roles: content editor, admin, manager, MD; deleted items only manager
and MD.

### E1. Edit a document and publish it

```mermaid
flowchart TD
  C["Content types<br/>GET /v1/cms/collections<br/>each with its JSON Schema: draw the form"] --> L["Documents of one type<br/>GET /v1/cms/collections/{collection}"]
  L --> D["One document<br/>GET .../{collection}/{key}<br/>draft with revision, live version"]
  D --> E["Edit the form"]
  E -->|"PUT .../{collection}/{key} with revision"| R{"Answer"}
  R -->|"409: a colleague saved meanwhile"| D
  R -->|"422 cms_price, cms_invalid, cms_locale ..."| E
  R -->|"200 draft saved"| PV["Preview<br/>POST /v1/cms/preview-token<br/>open url on the website, 30 min"]
  PV --> PB["Publish<br/>POST .../{collection}/{key}/publish"]
  R --> PB
  PB --> LIVE["Website live in about a minute: C10<br/>the AI's site map and knowledge updated too"]
```

* No prices in content: `422 cms_price`. Each document is `{"en": {...}, "ar": {...}}`; English is complete,
  Arabic holds what is translated.

### E2. Versions, unpublish, discard

```mermaid
flowchart TD
  D["A document"] --> V["Versions<br/>GET .../{key}/versions"]
  V --> V1["One version in full<br/>GET .../versions/{number}"]
  V1 -->|"POST .../versions/{number}/restore"| DR["Copied into the draft:<br/>publish it to go live (E1)"]
  D -->|"POST .../{key}/unpublish"| OFF["Off the website, versions kept"]
  D -->|"DELETE .../{key}/draft"| GONE["Draft thrown away<br/>never-published document disappears"]
  D -->|"DELETE .../{collection}/{key}"| SD["Soft delete: E5"]
```

### E3. Upload a media file (three steps)

```mermaid
sequenceDiagram
  participant UI as CMS screen
  participant API as Kairox API
  participant FS as File store
  UI->>API: POST /v1/cms/media/uploads (name, type, size, sha256)
  API-->>UI: asset id, upload_url, headers
  UI->>FS: PUT the file to upload_url with those headers
  FS-->>UI: 200
  UI->>API: POST /v1/cms/media/{asset_id}/confirm
  API-->>UI: the file is in the library
  Note over UI: limits: image 15 MB, video 95 MB, PDF 30 MB, GLB 50 MB. 503: storage not set, show detail
```

* Library: `GET /v1/cms/media`. Alt text and file name: `PATCH /v1/cms/media/{asset_id}`. Where a file is used:
  `GET /v1/cms/media/{asset_id}/usage`.

### E4. Lists: order, bulk actions, search

```mermaid
flowchart LR
  L["A list"] --> O["Drag and drop the order<br/>PUT /v1/cms/order/{collection}"]
  L --> B["Select many: publish, unpublish, delete<br/>POST .../{collection}/bulk"]
  S["Search box<br/>GET /v1/cms/search"] --> D["Open the document: E1"]
```

### E5. Deleted documents and files (manager, MD)

```mermaid
flowchart TD
  DL["GET /v1/cms/deleted"] --> ONE["GET /v1/cms/deleted/{collection}/{key}<br/>every version, who, when, why"]
  ONE -->|"POST .../restore"| DRAFT["Back as a DRAFT: publish to go live"]
  MD["GET /v1/cms/media/deleted"] -->|"POST /v1/cms/media/{asset_id}/restore"| LIB["Back in the library"]
  DEL["DELETE /v1/cms/media/{asset_id}"] --> MD
```

---

## F. No screen (for context only)

### F1. Webhooks, the unsubscribe page, health

```mermaid
flowchart LR
  META["Meta WhatsApp"] -->|"GET and POST /webhooks/whatsapp, signed"| API["Kairox API"]
  TGB["Telegram bot"] -->|"POST /webhooks/telegram"| API
  TEL["Telnyx calls"] -->|"POST /webhooks/telnyx/gather and status, URL token"| API
  BUY(["Buyer's email link"]) -->|"GET page, POST stop<br/>/v1/public/unsubscribe"| API
  MON["Monitoring"] -->|"GET /healthz, /healthz/beat"| API
  ANY["Other services"] -->|"GET /.well-known/jwks.json"| API
  API --> CRM["Shows up in the CRM:<br/>inbox, timeline, pipeline"]
```

---

## Appendix. Every endpoint and its diagram

The same 215 routes as `endpoints.json`, in its order. MFA = the two-step sign-in is needed.

| Method | Path | Who | MFA | Diagram |
|---|---|---|---|---|
| POST | `/v1/auth/login` | public |  | B1 |
| POST | `/v1/auth/mfa/totp` | public |  | B1 |
| POST | `/v1/auth/mfa/email/send` | public |  | B1 |
| POST | `/v1/auth/mfa/email/verify` | public |  | B1 |
| POST | `/v1/auth/refresh` | public |  | B3 |
| POST | `/v1/auth/logout` | public |  | B4 |
| GET | `/v1/auth/me` | any staff |  | B1, D1 |
| GET | `/v1/auth/me/telegram-link` | any staff |  | D1 |
| POST | `/v1/auth/totp/enrol` | any staff |  | B2 |
| POST | `/v1/auth/totp/confirm` | any staff |  | B2 |
| POST | `/v1/auth/password` | any staff |  | B2 |
| POST | `/v1/auth/password/reset/start` | public |  | B5 |
| POST | `/v1/auth/password/reset/finish` | public |  | B5 |
| GET | `/v1/users` | admin, manager, md |  | D22 |
| POST | `/v1/users` | admin, manager, md | yes | B2, D22 |
| GET | `/v1/users/backups` | sales, manager, admin, md |  | D13 |
| PATCH | `/v1/users/{user_id}` | admin, manager, md | yes | D22 |
| DELETE | `/v1/users/{user_id}` | admin, manager, md | yes | D22 |
| POST | `/v1/users/{user_id}/reset-mfa` | admin, manager, md | yes | B6, D22 |
| POST | `/v1/users/{user_id}/unlock` | admin, manager, md | yes | B6 |
| GET | `/v1/users/{user_id}/lockouts` | admin, manager, md |  | B6 |
| POST | `/v1/users/{user_id}/one-time-password` | admin, manager, md | yes | B2, D22 |
| GET | `/v1/deals` | sales, manager, admin, md |  | D3 |
| POST | `/v1/deals` | sales, manager, admin, md |  | D5 |
| GET | `/v1/deals/buyers` | sales, manager, admin, md |  | D3 |
| GET | `/v1/deals/{deal_id}` | sales, manager, admin, md |  | D4 |
| DELETE | `/v1/deals/{deal_id}` | manager, md | yes | D25 |
| GET | `/v1/deals/{deal_id}/timeline` | sales, manager, admin, md |  | D4 |
| POST | `/v1/deals/{deal_id}/notes` | sales, manager, admin, md |  | D4 |
| GET | `/v1/deals/{deal_id}/quotes` | sales, manager, admin, md |  | D4 |
| POST | `/v1/deals/{deal_id}/quotes` | sales, manager, admin, md |  | D6 |
| POST | `/v1/deals/{deal_id}/stage` | sales, manager, admin, md |  | A3, D4, D12 |
| POST | `/v1/deals/{deal_id}/requirements` | sales, manager, admin, md |  | D4, D6 |
| PATCH | `/v1/deals/{deal_id}/requirements/{requirement_id}` | sales, manager, admin, md |  | D4, D6 |
| DELETE | `/v1/deals/{deal_id}/requirements/{requirement_id}` | sales, manager, admin, md |  | D4, D6 |
| POST | `/v1/deals/{deal_id}/quotes/revise` | sales, manager, admin, md |  | D6 |
| POST | `/v1/deals/{deal_id}/ai` | sales, manager, admin, md |  | D13 |
| POST | `/v1/deals/{deal_id}/channels/takeover` | sales, manager, admin, md |  | D13 |
| POST | `/v1/deals/{deal_id}/channels/release` | sales, manager, admin, md |  | D13 |
| POST | `/v1/deals/{deal_id}/followups/pause` | sales, manager, admin, md |  | D13 |
| POST | `/v1/deals/{deal_id}/followups/resume` | sales, manager, admin, md |  | D13 |
| PUT | `/v1/deals/{deal_id}/quote-refresh` | manager, md |  | D13 |
| POST | `/v1/deals/{deal_id}/offer/decline` | manager, md | yes | D8 |
| POST | `/v1/deals/{deal_id}/final-quote` | sales, manager, admin, md |  | D10 |
| POST | `/v1/deals/{deal_id}/offer` | manager, md | yes | D8 |
| POST | `/v1/deals/{deal_id}/reopen` | manager, md | yes | A3, D12 |
| POST | `/v1/deals/{deal_id}/personal-contact-shared` | sales, manager, admin, md |  | D14 |
| POST | `/v1/deals/{deal_id}/messages` | sales, manager, admin, md |  | D14 |
| GET | `/v1/deals/{deal_id}/winback` | sales, manager, admin, md |  | D12 |
| POST | `/v1/deals/{deal_id}/winback` | sales, manager, admin, md |  | D12 |
| POST | `/v1/deals/{deal_id}/call` | sales, manager, admin, md |  | D14 |
| POST | `/v1/deals/{deal_id}/opt-out` | sales, manager, admin, md |  | D16 |
| POST | `/v1/deals/{deal_id}/buyer/erase` | manager, md | yes | D16 |
| POST | `/v1/deals/{deal_id}/payments` | sales, manager, md | yes | D10 |
| POST | `/v1/deals/{deal_id}/won` | sales, manager, md | yes | D10 |
| PATCH | `/v1/deals/orders/{order_id}` | sales, manager, md |  | D11 |
| POST | `/v1/deals/{deal_id}/reassign` | manager, md |  | D13 |
| POST | `/v1/deals/{deal_id}/takeover` | manager, md |  | D13 |
| POST | `/v1/deals/{deal_id}/handback` | manager, md |  | D13 |
| POST | `/v1/deals/{deal_id}/quotes/manual` | sales, manager, admin, md |  | D6 |
| GET | `/v1/quote-versions/{version_id}` | sales, manager, admin, md |  | D7 |
| GET | `/v1/quote-versions/{version_id}/pdf` | sales, manager, admin, md |  | D6 |
| GET | `/v1/quote-versions/{version_id}/costs` | md |  | D6 |
| GET | `/v1/approvals` | manager, md |  | D7 |
| GET | `/v1/quotes/outdated` | manager, md |  | D17 |
| POST | `/v1/quotes/outdated/reprice` | manager, md | yes | D17 |
| POST | `/v1/approvals/{approval_id}/decision` | sales, manager, md | yes | D7 |
| GET | `/v1/change-requests` | sales, manager, admin, md |  | D9 |
| GET | `/v1/change-requests/counts` | sales, manager, admin, md |  | D9 |
| GET | `/v1/change-requests/{cr_id}` | sales, manager, admin, md |  | D9 |
| POST | `/v1/change-requests/{cr_id}/start` | sales, manager, admin, md |  | D9 |
| POST | `/v1/change-requests/{cr_id}/revise` | sales, manager, admin, md |  | D9 |
| POST | `/v1/change-requests/{cr_id}/resolve` | sales, manager, admin, md |  | D9 |
| POST | `/v1/change-requests/{cr_id}/decline` | sales, manager, admin, md |  | D9 |
| GET | `/v1/inbox` | sales, manager, admin, md |  | D2 |
| POST | `/v1/tasks/{task_id}/done` | sales, manager, admin, md |  | D2 |
| POST | `/v1/tasks/done` | sales, manager, admin, md |  | D2 |
| GET | `/v1/products/{product_id}/price-tiers` | sales, manager, admin, md |  | D17 |
| POST | `/v1/products/{product_id}/price-tiers` | manager, admin, md | yes | D17 |
| PATCH | `/v1/price-tiers/{tier_id}` | manager, admin, md | yes | D17 |
| DELETE | `/v1/price-tiers/{tier_id}` | manager, admin, md | yes | D17 |
| POST | `/v1/price-list/import` | manager, admin, md | yes | D18 |
| GET | `/v1/price-list/export` | sales, manager, admin, md |  | D18 |
| GET | `/v1/products/{product_id}/history` | sales, manager, admin, md |  | D17 |
| GET | `/v1/price-list/history` | sales, manager, admin, md |  | D18 |
| GET | `/v1/stock` | sales, manager, admin, md |  | D20 |
| PUT | `/v1/stock` | manager, admin, md |  | D20 |
| GET | `/v1/stock/{stock_id}/history` | sales, manager, admin, md |  | D20 |
| GET | `/v1/catalogue/workbook` | manager, md, admin | yes | D18 |
| POST | `/v1/catalogue/workbook/preview` | manager, md, admin | yes | D18 |
| POST | `/v1/catalogue/workbook/apply` | manager, md, admin | yes | D18 |
| GET | `/v1/catalogue/imports` | manager, admin, md |  | D18 |
| POST | `/v1/catalogue/erp-import` | manager, admin, md |  | D19 |
| GET | `/v1/catalogue/erp-items` | manager, admin, md |  | D19 |
| PUT | `/v1/catalogue/products/{sku}/for-sale` | manager, md |  | D19 |
| GET | `/v1/catalogue/erp-costs` | manager, md | yes | D19 |
| PUT | `/v1/catalogue/products/{sku}/website-link` | manager, admin, md |  | D19 |
| GET | `/v1/catalogue/website-products/{cms_product_id}/variants` | sales, manager, admin, md |  | D19 |
| GET | `/v1/price-proposals` | manager, md |  | D20 |
| POST | `/v1/price-proposals/{rate_id}/approve` | manager, md | yes | D20 |
| POST | `/v1/price-proposals/{rate_id}/reject` | manager, md | yes | D20 |
| GET | `/v1/materials/freshness` | manager, md |  | D20 |
| GET | `/v1/settings` | admin, manager, md |  | D23, B6 |
| PUT | `/v1/settings/{key}` | admin, manager, md | yes | D23, B6 |
| GET | `/v1/feature-flags` | admin, manager, md |  | D23 |
| PUT | `/v1/feature-flags/{key}` | admin, manager, md | yes | D23 |
| PUT | `/v1/users/{user_id}/availability` | sales, manager, admin, md |  | D13 |
| GET | `/v1/dashboard/summary` | manager, md |  | D21 |
| GET | `/v1/company` | admin, md, manager |  | D23 |
| PATCH | `/v1/company` | admin, md, manager | yes | D23 |
| PUT | `/v1/company/logo` | admin, md, manager | yes | D23 |
| DELETE | `/v1/company/logo` | admin, md, manager | yes | D23 |
| GET | `/v1/admin/kill-switch` | admin, manager, md |  | D24 |
| PUT | `/v1/admin/kill-switch` | admin, manager, md | yes | D24 |
| PUT | `/v1/admin/kill-switch/channels/{channel}` | admin, manager, md | yes | D24 |
| GET | `/v1/contacts` | sales, manager, admin, md |  | D15 |
| GET | `/v1/contacts/{contact_id}` | sales, manager, admin, md |  | D15 |
| PATCH | `/v1/contacts/{contact_id}` | sales, manager, admin, md |  | D15 |
| DELETE | `/v1/contacts/{contact_id}` | manager, md | yes | D15 |
| POST | `/v1/contacts/{contact_id}/claim-details` | sales, manager, admin, md |  | D15 |
| GET | `/v1/companies` | sales, manager, admin, md |  | D15 |
| POST | `/v1/companies` | sales, manager, admin, md |  | D15 |
| GET | `/v1/companies/{company_id}` | sales, manager, admin, md |  | D15 |
| PATCH | `/v1/companies/{company_id}` | sales, manager, admin, md |  | D15 |
| DELETE | `/v1/companies/{company_id}` | manager, md | yes | D15 |
| GET | `/v1/products` | sales, manager, admin, md |  | D17 |
| POST | `/v1/products` | manager, md | yes | D17 |
| GET | `/v1/products/unpriced` | manager, md |  | D17 |
| GET | `/v1/products/{product_id}` | sales, manager, admin, md |  | D17 |
| PATCH | `/v1/products/{product_id}` | manager, md | yes | D17 |
| DELETE | `/v1/products/{product_id}` | manager, md | yes | D17 |
| GET | `/v1/orders` | sales, manager, admin, md |  | D11 |
| GET | `/v1/fx-rates` | manager, md |  | D20 |
| POST | `/v1/fx-rates` | manager, md | yes | D20 |
| GET | `/v1/dashboards/salesperson` | sales, manager, admin, md |  | D21 |
| GET | `/v1/dashboards/manager` | manager, md |  | D21 |
| GET | `/v1/dashboards/md` | md |  | D21 |
| GET | `/v1/exports/{entity}` | sales, manager, admin, md |  | D21 |
| GET | `/v1/texts` | manager, md, admin |  | D23 |
| PUT | `/v1/texts/{key}` | manager, md | yes | D23 |
| POST | `/v1/texts/{key}/reset` | manager, md | yes | D23 |
| GET | `/v1/texts/{key}/history` | manager, md, admin |  | D23 |
| POST | `/v1/texts/translate-missing` | manager, md | yes | D23 |
| GET | `/v1/notifications` | sales, manager, admin, md |  | D26 |
| POST | `/v1/notifications/read` | sales, manager, admin, md |  | D26 |
| GET | `/v1/push/public-key` | sales, manager, admin, md |  | D26 |
| POST | `/v1/push/subscriptions` | sales, manager, admin, md |  | D26 |
| POST | `/v1/push/subscriptions/remove` | sales, manager, admin, md |  | D26 |
| DELETE | `/v1/tasks/{task_id}` | manager, md | yes | D25 |
| GET | `/v1/deleted` | manager, md |  | D25 |
| GET | `/v1/deleted/{kind}/{row_id}` | manager, md |  | D25 |
| GET | `/v1/deleted/{kind}/{row_id}/history` | manager, md |  | D25 |
| POST | `/v1/deleted/{kind}/{row_id}/restore` | manager, md | yes | D25 |
| GET | `/webhooks/whatsapp` | Meta |  | F1 |
| POST | `/webhooks/whatsapp` | Meta |  | F1 |
| POST | `/webhooks/telegram` | public |  | F1 |
| POST | `/webhooks/telnyx/gather/{attempt_id}` | Telnyx |  | F1 |
| POST | `/webhooks/telnyx/status/{attempt_id}` | Telnyx |  | F1 |
| GET | `/v1/public/unsubscribe` | The buyer |  | F1 |
| POST | `/v1/public/unsubscribe` | The buyer |  | F1 |
| POST | `/v1/public/sessions` | A website visitor |  | B9, C2 |
| POST | `/v1/public/sessions/{session_id}/renew` | website session |  | B9 |
| POST | `/v1/public/sessions/{session_id}/messages` | website session |  | C3, C4 |
| POST | `/v1/public/sessions/{session_id}/voice` | website session |  | C8 |
| POST | `/v1/public/sessions/{session_id}/identify` | website session |  | C6 |
| POST | `/v1/public/sessions/{session_id}/contact` | website session |  | C6 |
| POST | `/v1/public/sessions/{session_id}/events` | website session |  | C5 |
| POST | `/v1/public/enquiries` | public |  | C7 |
| GET | `/v1/admin/channel-accounts` | admin, manager, md |  | D24 |
| POST | `/v1/admin/channel-accounts` | admin, manager, md | yes | D24 |
| PATCH | `/v1/admin/channel-accounts/{account_id}` | admin, manager, md | yes | D24 |
| GET | `/v1/admin/message-templates` | admin, manager, md |  | D24 |
| PUT | `/v1/admin/message-templates` | manager, md, admin | yes | D24 |
| POST | `/v1/admin/message-templates/{template_id}/status` | manager, md, admin | yes | D24 |
| GET | `/v1/admin/logging/debug` | admin | yes | D24 |
| POST | `/v1/admin/logging/debug` | admin | yes | D24 |
| DELETE | `/v1/admin/logging/debug` | admin | yes | D24 |
| GET | `/v1/content/site` | public |  | C10 |
| GET | `/v1/content/manifest` | public |  | C10 |
| GET | `/v1/content/pages/{slug}` | public |  | C10 |
| GET | `/v1/content/families` | public |  | C10 |
| GET | `/v1/content/products` | public |  | C10 |
| GET | `/v1/content/products/{product_id}` | public |  | C10 |
| GET | `/v1/content/collections/{collection}` | public |  | C10 |
| GET | `/v1/content/sitemap` | public |  | C10 |
| GET | `/v1/content/redirects` | public |  | C10 |
| GET | `/v1/cms/collections` | content_editor, admin, manager, md |  | E1 |
| GET | `/v1/cms/collections/{collection}` | content_editor, admin, manager, md |  | E1 |
| POST | `/v1/cms/collections/{collection}/bulk` | content_editor, admin, manager, md |  | E4 |
| PUT | `/v1/cms/order/{collection}` | content_editor, admin, manager, md |  | E4 |
| GET | `/v1/cms/search` | content_editor, admin, manager, md |  | E4 |
| GET | `/v1/cms/collections/{collection}/{key}` | content_editor, admin, manager, md |  | E1 |
| PUT | `/v1/cms/collections/{collection}/{key}` | content_editor, admin, manager, md |  | E1 |
| DELETE | `/v1/cms/collections/{collection}/{key}` | content_editor, admin, manager, md |  | E2, E5 |
| POST | `/v1/cms/collections/{collection}/{key}/publish` | content_editor, admin, manager, md |  | E1 |
| POST | `/v1/cms/collections/{collection}/{key}/unpublish` | content_editor, admin, manager, md |  | E2 |
| DELETE | `/v1/cms/collections/{collection}/{key}/draft` | content_editor, admin, manager, md |  | E2 |
| GET | `/v1/cms/deleted` | manager, md |  | E5 |
| GET | `/v1/cms/deleted/{collection}/{key}` | manager, md |  | E5 |
| POST | `/v1/cms/deleted/{collection}/{key}/restore` | manager, md |  | E5 |
| GET | `/v1/cms/collections/{collection}/{key}/versions` | content_editor, admin, manager, md |  | E2 |
| GET | `/v1/cms/collections/{collection}/{key}/versions/{number}` | content_editor, admin, manager, md |  | E2 |
| POST | `/v1/cms/collections/{collection}/{key}/versions/{number}/restore` | content_editor, admin, manager, md |  | E2 |
| POST | `/v1/cms/preview-token` | content_editor, admin, manager, md |  | E1 |
| GET | `/v1/cms/media` | content_editor, admin, manager, md |  | E3 |
| GET | `/v1/cms/media/deleted` | manager, md |  | E5 |
| GET | `/v1/cms/media/{asset_id}/usage` | content_editor, admin, manager, md |  | E3 |
| POST | `/v1/cms/media/uploads` | content_editor, admin, manager, md |  | E3 |
| POST | `/v1/cms/media/{asset_id}/confirm` | content_editor, admin, manager, md |  | E3 |
| PATCH | `/v1/cms/media/{asset_id}` | content_editor, admin, manager, md |  | E3 |
| DELETE | `/v1/cms/media/{asset_id}` | content_editor, admin, manager, md |  | E5 |
| POST | `/v1/cms/media/{asset_id}/restore` | manager, md |  | E5 |
| GET | `/healthz` | public |  | F1 |
| GET | `/healthz/beat` | public |  | F1 |
| GET | `/.well-known/jwks.json` | public |  | F1 |
