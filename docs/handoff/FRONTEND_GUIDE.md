# Frontend guide: connecting the Arifa Pack website to the Kairox backend

For the developer of the Arifa Pack website (Next.js, `Arifa-Pack` repo). It lists, in order, what to change so
that the site reads its content from the CMS and the assistant moves the page, takes contact details from the
chat with consent and turns visitors into leads. The 15-17 Dec changes (no contact card, the greeting, the thinking
steps, the 25-second limit, the Telegram card, real errors) are in `FRONTEND_CHANGES_16DEC.md` section 1, built in
the backend on 16-17 Dec. Every step ends with a check you can run yourself. Read alongside
`WEBSITE_API.md` (the assistant), `CMS_API.md` (content) and the two Postman collections `Kairox-Website` and
`Kairox-CMS`.

Status of the site this guide was checked against: commit `cffcb97` (26 Nov), in the live test of 2 Dec
against the real backend and real Claude. The test saw steps 1, 2, 3, 5 and 7 below working, and step 4 is in
the code (the form was not submitted); step 6 (voice) could not be tested, the test stack has no voice server. What
is still to do (WEB-01, WEB-06, WEB-07, WEB-08) is in `E2E_TEST_REPORT.md` section 4 and `WEBSITE_API.md` §5; use
the checks below to keep it working.

---

## 0. Environment

| Variable | Value | Notes |
|---|---|---|
| `NEXT_PUBLIC_ARIFA_API_URL` | `https://api.arifapack.com` (production), `http://localhost:38000` (the live test stack), `http://localhost:4011` (mock) | already used by `arifaApi.ts` |
| `NEXT_PUBLIC_TURNSTILE_SITE_KEY` | the Cloudflare Turnstile site key | empty only against a local backend |
| `KX_REVALIDATE_SECRET` (server only) | the same value as the backend's `KX_APP_WEBSITE_REVALIDATE_SECRET` | for `/api/revalidate` (step 2) |
| `NEXT_PUBLIC_MEDIA_URL` | the public URL of the media bucket (server v1: `https://files.<domain>/<bucket>`, #360) | for the image loader (step 2) |

The backend must list the site's origin in `KX_APP_CORS_PUBLIC_ORIGINS`. Call `/v1/public/*` and
`/v1/content/*` from the browser **without credentials** (the session token goes in `Authorization`).

Mock without a backend: `npx @stoplight/prism-cli mock docs/handoff/openapi/openapi-website.json --port 4011`
(and `openapi-cms.json` on another port).

**Fill a dev stack with realistic data (#259):** the backend repo's `live-test/RUN_FROM_SCRATCH.md` sections 1-4
start the authentic local stack (the server's own image, Docker project `kxlocal`, API on `http://localhost:38000`).
Section 5 fills it in one command, from the backend repo's root:
`powershell -ExecutionPolicy Bypass -File data\load_data.ps1 -Project kxlocal` (PowerShell 7 on macOS / Linux:
`pwsh data/load_data.ps1 -Project kxlocal`). It publishes the website's content in the CMS, which also fills the
assistant's site map and knowledge base (without them the assistant cannot move the pages), and loads Arifa's ERP
stock list (without costs) and made-up test prices, so the chat can quote. About two minutes; safe to run again.
What each file is: the backend's `data/README.md`.

**Check:** Postman `Kairox-Website` → *1. Start a website chat session* returns `201` from your machine.

---

## 1. Send the visitor's place, and do the assistant's actions

This is the change with the most effect: the assistant then knows the page and moves it. **Done in the current
site** (`cffcb97`): `siteContext()` in `src/lib/arifaApi.ts` goes with every message and event, and the actions
are mapped onto the site's own (`show_family` → family, `show_product` → product, `fill_enquiry` → quote,
`factory_tour` → factory, `navigate` / `scroll_to` → the page of the locale). (The 20 Nov patch in
`website-adapter/` is history: it no longer applies, do not apply it.)

Keep doing:
* do each action `id` once (the instant layer and the AI may send the same intent);
* use `resolved.path_ar` on Arabic pages, `resolved.path_en` otherwise;
* run the actions one after another, and stop the queue when the visitor scrolls or clicks;
* `show_product` (1 Dec, OPEN_QUESTIONS #90): `view: "page"` opens the full product page `/products/<id>`,
  `view: "quick"` the quick view `/products?p=<id>`. The CMS switch `site.product_pages` decides which: on →
  the product page (or another dedicated page), off → the quick view. Arifa's switch will be **on**, so the
  site must render `/products/<id>` and `/ar/products/<id>`. The backend sets `view` from the switch (WP-D14,
  2 Dec).

**Check (live test 20 Nov):** "show me kitchen foil" on the home page opens `/products?family=foil`; "do you
have 8325?" opened the 8325 quick view (with `product_pages` on, #90, it opens the 8325 product page); "where are your certificates?" goes to `/quality#documents`; Arabic
"أرني حاويات ألمنيوم" on `/ar` opens the containers in Arabic. Test cases for every phrase:
`vectors/site-nav.json`. **Since 26 Dec (#379)** only a product number ("do you have 8325?") moves the page at once; the
other examples move it some seconds later, when the assistant has read them (`expect` and `later` in the test cases).

---

## 2. Stream the turn (the page moves in under a fifth of a second)

With the JSON answer the page moves only when the whole reply is written (3 to 19 s in the live test). With
`Accept: text/event-stream` the first `action` event arrives in 15 to 150 ms. **Keep the stream open while the
page moves:** the reply text comes after the actions, and a full page load (`window.location.href = …`) ends the
stream, so the visitor never sees the reply (live test 2 Dec, WEB-01). Navigate client-side (`router.push`, the
assistant panel in the root layout), or start a full page load only after the `done` event:

```ts
const r = await fetch(`${BASE}/v1/public/sessions/${id}/messages`, {
  method: 'POST',
  headers: { 'content-type': 'application/json', accept: 'text/event-stream', authorization: `Bearer ${token}` },
  body: JSON.stringify({ text, language, context: siteContext() }),
});
const reader = r.body!.pipeThrough(new TextDecoderStream()).getReader();
let buf = '';
for (;;) {
  const { value, done } = await reader.read();
  if (done) break;
  buf += value;
  let i;
  while ((i = buf.indexOf('\n\n')) >= 0) {
    const block = buf.slice(0, i); buf = buf.slice(i + 2);
    const event = /^event: (.*)$/m.exec(block)?.[1];
    const data = JSON.parse(/^data: (.*)$/m.exec(block)?.[1] || '{}');
    if (event === 'action') queueAction(data);          // move the page now
    else if (event === 'delta') appendToBubble(data.text); // the reply, a sentence at a time
    else if (event === 'done') finish(data);             // { language, handed_over }
    else if (event === 'error') showError(data);         // { status, code, message }: as WEBSITE_API.md §4
  }
}
```

**Check:** in the browser's network tab the first `event: action` arrives before any `delta`.

---

## 3. A text box in the assistant panel

The panel has the microphone and suggestion chips only. A visitor without a microphone (on a laptop, in an
office, or who prefers to type) cannot ask anything. The design (AS-02) and accessibility (§9) both ask for a
text box. Add an input under the chat log; on Enter, show the bubble and call the same `handle(text)` the
microphone's final transcript uses. While a voice call is on, send the typed text on the LiveKit data channel
instead (`kx.chat.in`, step 6), so voice and text stay one conversation.

**Check:** type "show me cling film" and press Enter: the page opens the cling film family.

---

## 4. The enquiry desk sends to the backend (instead of `mailto:`)

`POST /v1/public/enquiries` with the desk's own field names: `family[]`, `products[]` (the enquiry list),
`detail`, `size`, `quantity`, `often`, `region`, `city`, `name`, `company`, `trade`, `channel`, `email`,
`phone`, `extra`, `message`, `locale`, `whatsapp_opt_in`, `email_opt_in`, `consent_wording`. With an open chat,
also `session_id` and the session token (the enquiry joins the same deal); without one, a Turnstile token. A
phone or an email is required (`422 reason: "empty"`). Show the `reference` from the answer: "We have your
enquiry (W-3F9A2C)". The **name** stays optional (#103, 2 Dec: a verified phone or email is enough).
Keep the chat open after the form: the assistant goes on asking for the missing details until the salesperson
contacts the buyer (#85, built 2 Dec). With a chat open the answer also has `reply`: the assistant's follow-up
question; show it as an assistant message in the chat (without a chat it is `null`).

The two consent ticks are separate, never pre-ticked, and `consent_wording` is the exact sentence next to them
(the CRM keeps it as the proof of consent, SRS §8 / §22).

**Check:** Postman `Kairox-Website` → *7. Enquiry desk on the Contact page*; in the CRM the deal shows the note
"Website enquiry (Contact page)" with English labels and a salesperson.

---

## 5. The greeting and the nudges (no contact card)

> **Built 16 Dec (#176, #177):** there is no contact card any more. The assistant asks for a phone or email in
> the chat text itself and reads the answer; the visitor's own typed words are the consent. The backend no
> longer sends `ask_contact` (ignore one from an old session) and the assistant never fills the enquiry desk.
> Remove the card: `FRONTEND_CHANGES_16DEC.md` §1.1. The nudges below stay, and a new visitor gets one greeting
> after about 40 seconds (§1.4, #233, #308).
* Send `POST /v1/public/sessions/{id}/events` when the visitor moves, always with the current `context`.
  `page_view` and `product_open` only keep the place. Three events can make the assistant speak first (a
  nudge). The site runs their timers and the backend trusts them, so run them exactly like this (1 Dec,
  OPEN_QUESTIONS #86):

  | Event | Send it | Timer |
  |---|---|---|
  | `product_dwell` with `seconds` | after 20 s on one product (product page or quick view; `context.product_id` or `quick_view_id` set) | **once per product opening**; restart the timer when the visitor opens another product |
  | `enquiry_add` | when the visitor adds a product to the enquiry list (`context.enquiry_list` updated) | none |
  | `idle` with `seconds` | after 45 s without a move on Contact (`context.page: "contact"`) | restart it on **any** scroll, click or typing |

  Send **no** event while the assistant is answering (from sending a message until the stream's `done`, or
  until the JSON answer arrives) and **none during a voice call**. When the answer has a `reply`, show it as
  an assistant message and do its `actions`; usually it is empty.
* The backend decides whether to nudge (built 2 Dec, #86): never before the visitor has written or spoken;
  each kind (product, enquiry list, Contact) at most once a visit; at least 90 s after the latest visitor
  message or assistant reply; never while a voice session may be open (from asking for a voice room until its
  token expires); English and Arabic visits only. A visitor who opted out is never nudged (#118). Nudges
  written by the AI to fit the page and the conversation come in **v2** (#86).
* Cope with an empty answer (1 Dec, OPEN_QUESTIONS #113). The website assistant never goes silent (built 2 Dec):
  an open request gets a holding line and a follow-up question, and the nudges go on, except for a visitor who
  opted out. An empty `reply` still happens (no nudge due, an opt-out; the website chat itself is never taken
  over, 2 Dec), so keep handling it: show nothing new, never an error.

**Check:** chat once, wait 90 s, then stay 25 s on a product: the assistant offers the product's sizes and packing,
once (the site sends one `product_dwell` for that opening; the same product later gives no second product
nudge).

---

## 6. Voice: actions and captions on the LiveKit data channel

`voiceRoom()` already joins the room. Add a listener and two senders (`livekit-client`):

```ts
room.on(RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
  const data = JSON.parse(new TextDecoder().decode(payload));
  if (topic === 'kx.site.actions') queueAction(data);      // the same actions as the chat
  else if (topic === 'kx.captions') showCaption(data);     // { role: 'visitor' | 'assistant', text, final }
});
const send = (topic: string, data: unknown) =>
  room.localParticipant.publishData(new TextEncoder().encode(JSON.stringify(data)), { reliable: true, topic });
send('kx.site.context', siteContext());                    // when the visitor moves during a call
send('kx.chat.in', { text, context: siteContext() });      // typed during a call: answered in the call
```

Keep the room connection in the root layout and navigate with `router.push`, so a call survives a page
change. If a full page load happens, join the same room again: the recording notice is not repeated and the
assistant does not greet again.

**Check:** in a call, say "show me cling film": the family opens before the assistant finishes its sentence,
and the captions show both sides.

---

## 7. Content from the CMS

Replace the static data with the content API (`CMS_API.md` has every field):

| Today | From the CMS |
|---|---|
| `src/data/catalogue.json` | `GET /v1/content/families`, `/v1/content/products?family=`, `/v1/content/products/{id}` (also previous / next / more from the family) |
| `src/data/site.ts` | `GET /v1/content/site` (contacts, hours, social, theme colours and fonts, the assistant's texts) |
| `src/data/clients.json` | `GET /v1/content/collections/clients`, `industries`, `stories` |
| page sections | `GET /v1/content/pages/{slug}` (one block per section id; the ids are a contract with the assistant) |
| `sitemap.ts`, the old-site redirects | `GET /v1/content/sitemap`, `GET /v1/content/redirects` |

Fetch with `next: { tags: [...] }` and a 60 s fallback (`revalidate: 60`). Add `src/app/api/revalidate/route.ts`:
check `X-Kx-Signature: sha256=HMAC(secret, X-Kx-Timestamp + "." + body)` (reject a timestamp older than 5
minutes), then `revalidateTag` / `revalidatePath` for the `tags` and `paths` in the body; repeat the same
`event_id` safely. Preview: the admin's link opens `/api/draft?token=…`; in draft mode add `?preview=<token>`
to the content calls. Images: a `next/image` loader on `NEXT_PUBLIC_MEDIA_URL` (content-addressed: a new image
is a new URL, so caches never serve an old one).

```ts
// src/app/api/revalidate/route.ts
import crypto from 'node:crypto';
import { revalidatePath, revalidateTag } from 'next/cache';

export async function POST(req: Request) {
  const ts = req.headers.get('x-kx-timestamp') || '';
  const sig = req.headers.get('x-kx-signature') || '';
  const body = await req.text();
  const want = 'sha256=' + crypto.createHmac('sha256', process.env.KX_REVALIDATE_SECRET!).update(`${ts}.${body}`).digest('hex');
  const fresh = Math.abs(Date.now() / 1000 - Number(ts)) <= 300;
  const same = sig.length === want.length && crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(want));
  if (!fresh || !same) return new Response('bad signature', { status: 401 });
  const { tags = [], paths = [] } = JSON.parse(body);
  tags.forEach((t: string) => revalidateTag(t));
  paths.forEach((p: string) => revalidatePath(p));
  return Response.json({ ok: true }); // the same event_id twice is harmless
}
```

The section ids the assistant scrolls to must stay as they are (`CMS_API.md` §3). On the home page the factory
film section is `floor` (the nav links `/#floor`); the assistant's `goFactory()` uses `#factory`, the press
section. Keep both ids, and use `floor` for the film.

Five section ids are still missing on the site (1 Dec, OPEN_QUESTIONS #82); add them as DOM ids, or the
assistant cannot scroll there: HM-02 `intro` (home, the company), PR-02 `families` (products, browse by
family), PR-06 `not-listed` (products, "Not listed?"), QA-06 `see-it` (quality), CL-04 `your-business`
(clients).

**Check:** change a product's name in the CMS and publish: the product page shows it within a minute, and the
assistant uses the new name.

---

## 8. Check-list

| # | Done when | Prove it with |
|---|---|---|
| 1 | context sent, actions done | the four phrases in step 1 move the page; `/products/<id>` renders (#90) |
| 2 | SSE | the first `action` event comes before the first `delta` |
| 3 | text box | typing works without a microphone |
| 4 | enquiry desk | Postman *7. Enquiry desk on the Contact page*; the CRM deal has the English note |
| 5 | no card, greeting, nudges | no card appears; details typed in the chat reach the CRM with the visitor's own words as consent; one greeting after about 40 s for a new visitor; chat once, wait 90 s after the last reply, then stay 25 s on a product: one product nudge; no event while the assistant answers or during a call; opening the same product again later gives no second product nudge |
| 6 | voice data channel | page moves and captions during a call |
| 7 | CMS content, revalidate, preview, images, section ids | a published change shows within a minute; the five ids of step 7 are in the DOM (#82) |
| 8 | Arabic | the same checks on `/ar` pages (paths from `resolved.path_ar`) |
