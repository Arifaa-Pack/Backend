# Website API: frontend hand-off

For the developer building the **public website** (Next.js on Vercel, the 3D "Enter the factory" experience)
against a mock first. Taken from the code (`packages/kx-agent-framework/src/kx/agents/website/router.py`,
`kx/agents/website/service.py`, `kx/agents/voice/bridge.py`) and the SRS §6 (website flow), §8 (qualification), §8.1 (opt-out), D34/D36/D39. The
endpoint reference in the second half is **generated from the code**.

Companion files: `openapi-website.json` (OpenAPI 3.1 of these endpoints), `CMS_API.md` (where the page content
comes from), `CRM_API.md` (staff app).

---

> **26-27 Dec (branch `Debug_Logs`, #379, #365, #374):** only a **product number** moves the page at once; a family, a
> page, a section and the factory film are moved by the assistant itself, a little later (the test cases say which:
> `vectors/site-nav.json`). Every phone that opens the Telegram link gets the enquiries. The assistant says
> "enquiry reference ID", never "order number". No endpoint and no field changed for the website; the phone's country
> picker is on your `Hamthan_Fix` branch: `FRONTEND_CHANGES_27DEC.md` §1.
>
> **16 Dec decisions (built 16-17 Dec on branch `Debug_Logs`, owner of the website: Rizwan):** no contact card (the
> `ask_contact` action is never sent any more), Telegram on the enquiry card, the `status` event while
> the assistant works, one greeting for a new visitor, the browser remembered for 90 days, the continue link, the
> real error instead of "I'm not available", units and cartons: see `FRONTEND_CHANGES_16DEC.md` §1. Each item says
> the backend step it waits for; the endpoints below show what is built today.
>
> **4 Dec fixes (branch `Bug_Fix_1`):** renew the SAME session (`POST /v1/public/sessions/{id}/renew`) instead of starting a new visitor; deltas carry their own spacing; Telegram links in replies: see `BUGFIX1_FRONTEND_CHANGES.md` §3.

## 1. Working against a mock

```bash
npx @stoplight/prism-cli mock docs/handoff/openapi/openapi-website.json --port 4011
```

Things a mock cannot do: the Turnstile check, the real AI reply, the LiveKit room. Real API locally:
`make up && kx migrate && kx api` (base URL `http://localhost:8000`). Locally the Turnstile check is skipped
when no secret is configured; staging and production refuse to start without it.

CORS (security review M2, 19 Nov): the website's origin is listed in `KX_APP_CORS_PUBLIC_ORIGINS`, not in
`KX_APP_CORS_ORIGINS` (that one is for the CRM screens only). The website may call `/v1/public/*` and nothing
else, **without credentials**: use `fetch(url, {headers: {Authorization: "Bearer <session token>"}})`, never
`credentials: "include"`. Staff routes give the website's origin no CORS access, and `/v1/auth/*` answers it
with `403`.

---

## 2. What the website does with the API (core design)

The site shows CMS content (pages, categories, products, FAQs, certificates, the factory tour; see `CMS_API.md`)
and hosts the AI assistant. The assistant is the **same AI as on WhatsApp and email**: same rules, same price
guard, and it never states a price that is not in an approved quote (prices never appear on the website,
§7). The conversation becomes a deal in the CRM.

SRS §6 journey and the calls behind it:

| Step (§6) | What the site does |
|---|---|
| 1 Landing: one button **Enter the factory** = consent to voice; the chat icon is always available | On *Enter the factory*: `POST /v1/public/sessions` with `voice_consent: true`. On opening the chat: the same call with `voice_consent: false` (unless a session already exists). Both need the Turnstile token. |
| 1 Recording notice | Played by the voice agent itself as the first thing it says ("This conversation is with our AI assistant and may be recorded ..."); the site does not play it. |
| 2 Guided tour, 3 Language | Chat: `POST /v1/public/sessions/{id}/messages`. Voice: `POST /v1/public/sessions/{id}/voice`, then join the LiveKit room. Send the visitor's language when they switch (`language` on a message). |
| 4 Qualification | Happens inside the conversation; no form is required. |
| 5 Requirement Summary, 6 Hand-over | The backend sends the summary PDF to WhatsApp or email. When `handed_over` comes back `true`, show "Our sales team is preparing your quotation; you'll receive it on WhatsApp shortly." (or email / Telegram: the channel the buyer gave) |
| 7 Returning visitors | Only after they identify themselves: `POST /v1/public/sessions/{id}/identify` with the phone or email they typed. Never recognise anyone silently (no cookies matching, no pre-filled names). |

Languages: English, Arabic, Hindi, Tamil, Chinese, Sinhala (`en`, `ar`, `hi`, `ta`, `zh`, `si`). **Sinhala is
text-only**: `voice_available` is `false` for `si`, so hide the voice button and keep the chat.

---

## 2a. The assistant moves the page (D55, D57)

The assistant never reads the site's HTML. It knows the site from the **site map** the CMS builds
(`GET /v1/content/manifest`: pages and their section ids, the 8 families with their names in English and
Arabic and the words visitors use for them (per language), the 78 products, the 7 tour chapters). The site tells it **where the visitor is** (`context`, below)
and it answers with **site actions**: what to show, never how. The site animates each action with the
functions it already has.

| Action (`type`) | Fields | What the site does (existing code in `assistant.ts`) |
|---|---|---|
| `show_family` | `family` (containers, foil, platters, cups-trays, pots, microwave, cutlery, cling-film) | `showFamily(fam(id))` |
| `show_product` | `product_id` (e.g. `ac-8325`), `view` (`quick` or `page`; the CMS switch `site.product_pages` decides: on → `page`, off → `quick`; Arifa's will be on, 1 Dec #90) | `quick`: `showProduct(ref)`, the quick view `/products?p=<id>`; `page`: the full product page `/products/<id>`, which the site must render. The backend sets `view` from the switch (WP-D14, 2 Dec) |
| `navigate` | `page` (home, products, about, quality, clients, contact), `section?` (a DOM id) | go to `resolved.path_en` / `path_ar` (the page's locale) |
| `scroll_to` | `section` (a DOM id on this page) | `lenis.scrollTo('#' + section)` |
| `factory_tour` | `chapter?` (arrival, forming, lids, foil, packing, moulding, warehouse), `seconds?` | `goFactory()`, then seek the film to `seconds` |
| `add_to_enquiry` | `product_ids[]` | add them to the enquiry list |
| `fill_enquiry` | `fill` with the desk's own field names (`family[]`, `detail`, `size`, `quantity`, `often`, `region`, `city`, `name`, `company`, `trade`, `channel`, `message`) | `goQuote(fill)` / `arifa:quote-fill` |
| `ask_contact` | `fields[]`, `consents[]` | **not sent since 16 Dec** (#176: contact details by chat text only). The type stays in the API so an old page does not break; build nothing for it |

Every action has `id` (a hash of the intent: **do an id once**, even if it arrives twice), `layer`
(`instant` or `agent`) and `resolved` (`path_en`, `path_ar`, `anchor`: use the one of the page's locale, not
the chat language; `null` for `add_to_enquiry` and `ask_contact`). The backend checks every action against the site map before sending it: an unknown
product, family, page or section is never sent. No action carries a CSS selector, a free URL or a price.

**Three speed layers.**

| Layer | Where | Time | What |
|---|---|---|---|
| 0, optimistic | the browser, from the site map | ~0 ms | optional: the same rule as layer 1 (test cases: the `expect` of `vectors/site-nav.json`) moves the page before the request is sent |
| 1, instant | the backend, before the AI | under 100 ms (live: 15-150 ms) | **product numbers only** (26 Dec, #379): "8325", "8389 LS"; two numbers of one family open that family |
| 2, agent | the AI's own tools | 1-8 s | everything else: a family ("show me kitchen foil"), a page or a section ("where are your certificates?"), the factory film, an unclear need ("a container for 1 kg of biryani"); the `later` of the same test cases |

Send `Accept: text/event-stream` so the page moves as soon as an action is known (the JSON answer comes only
when the whole reply is written: live, 3-19 s later). Queue the actions; run the next only when the current
animation ends; cancel the queue if the visitor scrolls or clicks.

**`context` (`SiteContext`)**, sent with every message (and with `events`): `path`, `page` (home, products,
product, about, quality, clients, contact, other), `locale` (en, ar), `family` (the catalogue filter),
`product_id` (the product page open), `quick_view_id` (the quick view open), `section` (in view),
`enquiry_list[]`, `input` (text or voice). Without it the assistant cannot tell "this one" from any other.

**Streaming (SSE).** Events, in order: `action` (one site action), `delta` `{text}` (the reply, a sentence at
a time, already checked by the price guard), `done` `{language, handed_over}`; `error` `{status, code,
message}` replaces `done` when the turn fails (same codes as §4).

**Voice (LiveKit data channel, WP-C5).** A call is the same visit and the same conversation as the chat.
Topics (JSON, reliable): `kx.site.actions` (agent -> page: one action, same shape as above), `kx.captions`
(agent -> page: `{role: visitor|assistant, text, final}`, for the captions §9 asks for), `kx.chat.in`
(page -> agent: `{text, context?}`: text typed while the call is on, answered in the call, so chat and voice
never race), `kx.site.context` (page -> agent: a `SiteContext` when the visitor moves). The recording notice
plays once per visit: a page load that rejoins the room does not repeat it, and the agent does not greet again.
Keep the room connection in the root layout and move with client-side navigation (`router.push`), so a
call survives a page change.

**Nudges (1 Dec, #86).** The site runs the timers and the backend trusts them: send `product_dwell` (with
`seconds`) **once per product opening**, after 20 s on that product, and restart the timer when another product
opens; `enquiry_add` on an enquiry-list add (with the contact card when no phone or email is known); `idle`
(with `seconds`) after 45 s without a move on Contact, restarting the timer on **any** scroll, click or typing.
Send **no** event while the assistant is answering (from the message until the stream's `done`) and **none
during a voice call**. Show a `reply` as an assistant message and do its `actions`. The backend speaks first
only after the visitor has written or spoken; nudges are fixed texts in English and Arabic, so a visit in
another language gets none. Each kind (product, enquiry list, Contact) at most once a visit, at least 90 s after
the latest visitor message or assistant reply, never while a voice session may be open (from asking for a voice
room until its token expires); a visitor who opted out gets none (#86, built 2 Dec).

**History.** `website-adapter/arifa-site-actions.patch` is the change the live test of 20 Nov ran on the site
(commit `0e160eb`). The site's current code (commit `cffcb97`, 26 Nov) does all of it itself (`siteContext()`,
`context` on every message, the actions mapped onto `act()`), and the patch no longer applies: do not apply it.

---

## 3. Session and calls

1. `POST /v1/public/sessions` `{turnstile_token, language?, voice_consent, cookie_consent, country_code?,
   context?}` (`context`: the page the visit starts on) ->
   `201 {session_id, session_token, expires_at, language, voice_available}`.
   * `turnstile_token`: from the Cloudflare Turnstile widget on the page (D39).
   * Keep `session_token` in memory (or sessionStorage) and send it as `Authorization: Bearer <session_token>`
     on the other calls. It lasts 2 hours; on `401` start a new session.
2. Chat turn: `POST /v1/public/sessions/{id}/messages` `{text, language?, context?}` ->
   `{reply, language, handed_over, actions}`. `reply` can be `null` (the conversation is with a person now):
   show nothing new, or the hand-over line. (The website chat itself is never taken over or paused, #113, 2 Dec.) Show `reply` as plain text (it may contain line breaks).
   The website assistant never goes silent (#113, built 2 Dec: an open request gets a holding line and a
   follow-up question); keep handling a `null` reply all the same.
   * `context` (`SiteContext`): where the visitor is (`path`, `page`, `locale`, `family`, `product_id`,
     `quick_view_id`, `section`, `enquiry_list`, `input`). Send it with every message; omitted, the last one
     sent is used.
   * `actions` (at most 3, in order): what the assistant asks the page to do: `show_family`, `show_product`,
     `navigate`, `scroll_to`, `factory_tour`, `add_to_enquiry`, `fill_enquiry` (`ask_contact` is never sent since 16 Dec). Each has an
     `id` (the same intent always has the same id: do it once, even if it arrives twice), `layer` (`instant`
     or `agent`) and `resolved` (`path_en`, `path_ar`, `anchor`; use the one of the **page** locale; `null` for
     `add_to_enquiry` and `ask_contact`). Map them
     to the site's own functions (`showFamily`, `showProduct`, `goQuote` / `arifa:quote-fill`, `goFactory`,
     `lenis.scrollTo`). Every action was checked against the site map; none carries a selector or a price.
   * `Accept: text/event-stream` streams the turn: `event: action` (the page can move at once, before the
     reply), `event: delta` `{text}` (the reply, a sentence at a time), `event: done`
     `{language, handed_over}`, or `event: error` `{status, code, message}` instead of `done`.
   * **Keep the stream open while the page moves.** The reply's `delta` events come *after* the actions. A full
     page load (`window.location.href = …`) ends the stream, and the visitor never sees the reply (live test
     2 Dec, WEB-01). Move with client-side navigation (`router.push`, the assistant panel in the root layout, as
     for voice), or start a full page load only after `done`.
   * The same conversation continues in voice: chat and voice of one visit share one thread.
3. Voice: `POST /v1/public/sessions/{id}/voice` -> `{livekit_url, token, room, language, expires_at}`.
   Join with the LiveKit browser SDK (`livekit-client`): `room.connect(livekit_url, token)`, publish the
   microphone, play the agent's audio track. The token admits this one room only; ask for a new one if it
   expires (30 minutes). Refused with `422`:
   * `reason: "text_only"`: the language has no live voice (Sinhala) or voice is not configured: use chat;
   * `reason: "no_voice_consent"`: the session started without *Enter the factory*: start a new session with
     `voice_consent: true` after the visitor presses it.
4. Identify: `POST /v1/public/sessions/{id}/identify` `{phone?, email?, name?}` -> `{ok: true}` always (it does
   not reveal whether the buyer was known). `422 reason: "empty"` = neither a phone nor an email;
   `422 reason: "invalid"` = the phone or email does not look right.
5. Contact details from a form of the page, if you have one (the chat asks in words, #176): `POST /v1/public/sessions/{id}/contact`
   `{name?, company?, phone?, email?, whatsapp_opt_in, email_opt_in, consent_wording?}` -> `{ok: true}`
   (the same `422` reasons as identify). The two ticks are separate and never pre-ticked; send the words shown
   next to them as `consent_wording`.
6. Moves: `POST /v1/public/sessions/{id}/events` `{type, context, seconds?}` with `type` one of `page_view`,
   `product_open`, `product_dwell` (with `seconds` on the product), `enquiry_add`, `idle` (with `seconds`).
   -> `{reply, actions}`: usually empty; sometimes a short message from the assistant (show it as an
   assistant message). `page_view` and `product_open` only save the place. The assistant speaks first only
   after the visitor has written or spoken: after 20 s on a product (`context` with `product_id` or
   `quick_view_id`), on an enquiry-list add (`context.enquiry_list` updated), after 45 s idle on Contact
   (`context.page` = `contact`). The timer rules and the limits are under **Nudges** in §2a.
7. Enquiry desk (CT-01, instead of `mailto:`): `POST /v1/public/enquiries` with the desk's own fields
   (`family[]`, `products[]` = the enquiry list, `detail`, `size`, `quantity`, `often`, `region`, `city`,
   `name`, `company`, `trade`, `channel`, `email`, `phone`, `extra`, `message`, `locale`, the two opt-ins and
   `consent_wording`), plus `session_id` with the session token when a chat is open, else `turnstile_token`.
   -> `201 {ok, reference, reply}` (show "We have your enquiry (W-3F9A2C)"). A phone or an email is required
   (`422 reason: "empty"`; `reason: "invalid"` when it does not look right). The **name** stays optional (#103,
   2 Dec: a verified phone or email is enough). Keep the chat open after the form: the assistant goes on asking
   for the missing details until the salesperson contacts the buyer (#85, built 2 Dec). With a chat open,
   `reply` is its follow-up question: show it as an assistant message (`null` without a chat).

When the visitor says "stop" in voice, the agent stops talking and listens (§8.1: on voice "stop" means
"wait"); nothing for the site to do.

*(Decided 3 Dec, #140, #147; built WP-E19; replaces #118.)* **The website chat is never stopped.** A stop
counts only on the channel it is said on, so "stop" typed in the chat records nothing and the chat carries on;
a buyer who wants another channel stopped is told plainly how to stop it there (STOP on WhatsApp, /stop on
Telegram, the unsubscribe link in our e-mails). Only a request to delete their data stops every channel; the
chat then shows the one plain confirmation (the `reply`). The server does this; nothing for the site to do.

---

## 4. Limits and failures (D34, D39)

| Status | When | What to show |
|---|---|---|
| `429` | Too many requests from this IP (30 a minute) or session (12 a minute); the site as a whole is over its AI turns a minute (`KX_APP_PUBLIC_TURNS_PER_MINUTE`, 60); or this IP started too many sessions today (`KX_APP_PUBLIC_SESSIONS_PER_IP_PER_DAY`, 20) | "Please slow down" and retry after a few seconds |
| `503` | The daily AI budget is used up, or the assistant is unavailable | Offer **WhatsApp click-to-chat** (the documented last resort) |
| `200`, `handed_over: true` | The website's own share of the daily AI budget is used up (security review M6: `KX_APP_SPEND_PUBLIC_AI_SHARE`, 30 %); the reply is the safe line and the sales team takes over, while WhatsApp and email keep the AI. Voice answers `503` then | Show the reply and offer WhatsApp click-to-chat |
| `401` | Session token missing or expired | Start a new session |
| `403` | Turnstile failed, or the token belongs to another session | Reload the widget |
| `422` | See the `reason` values above; field errors come as `{"detail": [...]}` | |

Business errors use `application/problem+json` (`type`, `title`, `status`, `detail`, `reason`), the same as
the CRM API.

---

## 5. What the live tests found on the site

**2 Dec (commit `cffcb97`, against the live backend with real Claude).** The eight items the 20 Nov test asked
for are built: the text box in the assistant panel, the site actions, `context` on every message and event,
streaming (`Accept: text/event-stream`), the contact card with two unticked consent ticks, the `events`, the
content from the CMS, and the enquiry desk's `POST /v1/public/enquiries` (in the code; the form itself was not
submitted in this test). Every website request seen in the test matched this document.
Still to do (full write-up, evidence and fixes: `E2E_TEST_REPORT.md`, section 4):

| ID | Finding | What to do |
|---|---|---|
| WEB-01 | When the assistant moves to another page first, its reply is never shown: the full page load ends the stream | keep the stream open while the page moves (§3 item 2) |
| WEB-07 | The Turnstile widget is rendered with `size: 'invisible'`, which Cloudflare rejects (`src/lib/arifaApi.ts`) | drop `size`; choose invisible mode for the widget in the Cloudflare dashboard; test with the real site key |
| WEB-06 | A company typed after "from …" in the chat is not picked up for the contact | add "from <company>" after a name in `src/assistant/contactCapture.ts` |
| WEB-08 | `/clients` passes an empty `src` to 12 images (console errors) | skip a client logo whose URL is empty |

The 20 Nov item "`showProduct()` keeps the previous search (`?q=30 cm`)" was not re-checked on 2 Dec.

---
