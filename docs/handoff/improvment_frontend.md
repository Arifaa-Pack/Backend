# Frontend improvements from the 19 Dec walk-through (CRM, CMS, website)

**For:** Nishath (CRM and CMS screens) and Rizwan (website). **From:** the backend team, on Hamthan's request of
19 Dec. **Scope:** usability only. No product flow, AI chat, AI tool, agent, guard or restriction changes because
of this document (Hamthan's rule); where an item needs the backend, its status is given.

## 1. What was tested, and how

| | |
|---|---|
| CRM | `Arifaa-Pack/CRM`, branch `vercel_version1`, commit `062a21a` (Nishath, 19 Dec; her `Nishath` branch stopped on 2 Dec and is already inside it) |
| CMS | `Arifaa-Pack/CMS`, branch `vercel_version1`, commit `e79fecc` (Nishath, 19 Dec) |
| Website | `Arifaa-Pack/Website`, branch `rizwan`, commit `e3261c9` (Rizwan, 18 Dec) |
| Backend | `Arifaa-Pack/Backend`, branch `Debug_Logs`, after the final live test of 19 Dec (all ten scenarios pass) |
| How | Each frontend with `npm run dev` against the local test stack (API on port 38000). A real Chrome, driven by `live-test/scripts/fe_usability.mjs`, signs in like a person (password, then the code from the email), opens every page as the **manager**, the **salesperson** and (CMS) the **MD**, and records a screenshot, the browser console errors and every API call that failed. The deals are the ones the final live test made (D-2026-00078 is an e-mail buyer who changed the order after it was locked, then asked us to stop e-mailing). |

Each item below gives the **page and field**, **what the user sees**, **why it matters** and **what to do**. The
priority: **P1** blocks a release or shows wrong information; **P2** confuses the user; **P3** polish.

## 2. Must fix first (P1)

### 2.1 The CRM production build fails

`npm run build` on `vercel_version1` stops at the page `/deals/[id]`:

```
Error: Route "/deals/[id]": Next.js encountered URL data `usePathname()` in a Client Component outside of <Suspense>
Export encountered an error on /(dashboard)/deals/[id]/page: /deals/[id], exiting the build.
```

**Why:** `next.config.ts` has `cacheComponents: true`; on 18 Dec the dashboard layout lost its `<CrmOnly>` wrapper
and `TopBar` started calling `usePathname()` (to hide the search box on some pages). A client hook that reads the URL
must sit inside `<Suspense>` when the page is prerendered. **Do:** in `src/app/(dashboard)/layout.tsx` wrap
`<Sidebar />` and `<TopBar />` in `<Suspense fallback={null}>` (both call `usePathname()`), or put the restored
`<CrmOnly>` (2.2) around them inside a `<Suspense>`. Then `npm run build` must pass before any deploy. The same
warning shows in the browser console on every deal page in dev.

`npx tsc --noEmit` also reports `src/app/(dashboard)/requests/[id]/page.tsx`: `"/requests/[id]"` is not a known
route for `PageProps`. Run `npx next typegen` (or a build) so the route types exist, then check the file types
cleanly; the page follows the same pattern as the deal page.

### 2.2 Content editors can open the CRM again

The 17 Dec `CrmOnly` wrapper was removed from the dashboard layout on 18 Dec. It showed a content editor "This
account uses the CMS" with a Log out button. **Why:** a content editor has no CRM rights; without the wrapper they
land in the CRM shell and every page answers 403. **Do:** put `CrmOnly` back (it is still in the git history of
`Hamthan_Fix`, `src/store/session.tsx`).

### 2.3 The quote shows a rounded piece price instead of the price per unit

![Deal page, the quote: "AED 0.11" per piece for 60,000 pcs, and "Agreed with buyer: 60,000 @ AED 0.112700"](improvment_frontend_images/crm_deal_quote.png)

**Page:** deal page, Quote card, column **UNIT PRICE**, and the line **Agreed with buyer**. **What the user sees:**
`60,000 pcs × AED 0.11 = AED 6,762.00` (0.11 × 60,000 is 6,600, so the line does not add up), and "Agreed with
buyer: 60,000 @ AED 0.112700". **Why:** this product is sold per unit of 500 pcs (#151, #282); the buyer was told
"AED 56.35 per unit of 500 pcs", and the salesperson must see the same figure. **Do:** when a line has
`pieces_per_unit > 1`, show **QTY** as `120 units (60,000 pcs)` (`units` and `quantity`) and **UNIT PRICE** as
`AED 56.35 per unit of 500 pcs` (`unit_pack_price`); keep the piece price only for items sold by the piece. The
same for "Agreed with buyer". The fields are already in `QuoteLineOut` (`pieces_per_unit`, `units`,
`unit_pack_price`).

### 2.4 Internal notes are drawn as messages the AI sent to the buyer

![Deal page, Activity: "Buyer stopped our e-mails (the other channels go on)" drawn as a black AI e-mail bubble](improvment_frontend_images/crm_deal_top.png)

**Page:** deal page, **Activity**. **What the user sees:** the last bubble "AI · Email: Buyer stopped our e-mails
(the other channels go on)" looks like an e-mail the AI sent to the buyer. **Why:** it is an internal note
(timeline `kind: "opt_out"`, `direction: "internal"`); nobody received it. A salesperson reading it as sent would
think we e-mailed a buyer who asked us to stop. **Do:** every timeline line with `direction: "internal"` (opt-outs,
change-request notes, negotiation notes, agreements, handoffs) is a grey centred **system line**, like the
"AI change request (quantity) for ..." line above it, never a chat bubble; only `direction: "in"` and `"out"` are
bubbles.

### 2.5 The salesperson's screens call manager-only APIs

**Pages:** every CRM page signed in as a **salesperson**. **What the browser shows:** `403` on `GET /v1/users` (every
page), `GET /v1/approvals?status=open` and `?status=decided` (deal page), and on the Catalog `GET /v1/quotes/outdated`,
`GET /v1/products/unpriced`, `GET /v1/catalogue/erp-items`. As the **manager**, the Personal Information page calls
`GET /v1/dashboards/md` (MD only) and gets `403`. **Why:** each refused call is an error in the console, a wasted
request, and in some places an empty box or a spinner the user cannot explain. **Do:** call an API only for the roles
its "Who" line in `CRM_API.md` names (the session has the role): `/v1/users` for admin, manager and MD; the
approvals lists for manager and MD (a salesperson sees their own approvals on the deal, `DealDetail`); the
catalogue maintenance lists for manager and MD; the MD board for the MD only. For "who covers me" a salesperson needs
a list of colleagues: use `GET /v1/users/backups` (BE-12, built 19 Dec: any signed-in staff; the active salespeople and managers, never the caller; id, name and role).

### 2.6 The salesperson sees tools they cannot use: ERP costs, import, add product

![Catalog as a salesperson: the ERP COSTS tab, Import / export and Add product are shown](improvment_frontend_images/crm_catalog_sales.png)

**Page:** Catalog, signed in as a salesperson. **What the user sees:** the tabs **ERP ITEMS** and **ERP COSTS**, the
buttons **Import / export** and **Add product**. **Why:** costs are for the manager and the MD only (#92); the other
three are manager / MD actions, so for a salesperson they fail with 403. **Do:** hide the ERP COSTS and ERP ITEMS
tabs, Import / export and Add product for the `sales` role (keep CSV / Excel of the list).

## 3. CRM, page by page

### 3.1 A deal the salesperson cannot open

![A salesperson opening a NEW deal that has no salesperson yet](improvment_frontend_images/crm_sales_unassigned_deal.png)

**What the user sees:** "This deal doesn't exist or isn't assigned to you." **Why:** since 19 Dec the backend says
why (`403` with `reason`): `not_assigned` ("this deal has no salesperson yet: it is assigned when it is qualified;
the manager or the MD can open it now") or `other_salesperson`. The current text makes a new lead look like an error.
**Do (P2):** show the backend's message for these two reasons; keep "doesn't exist" only for `404`.

### 3.2 Deal page, the rest

![Deal page, product and contact](improvment_frontend_images/crm_deal_product_contact.png)

| Field | What the user sees | Do | Priority |
|---|---|---|---|
| **SALESPERSON** tile | "Sara Test S..." cut off | Let the tile wrap to two lines, or show the first name and the full name on hover | P3 |
| **CONTACT** card, PHONE / WHATSAPP | a grey ✕ when the buyer gave none | ✕ reads as "wrong"; show "Not given" (the ✓ / ✓✓ marks stay for given and confirmed values) | P2 |
| Under the reply box | two small grey links "Buyer asked to stop?" and "I shared my personal contact" | Make them labelled buttons with one line of help each ("Record a stop the buyer asked for by phone or in person"; "Record that you gave the buyer your own number") | P2 |
| **Activity** | an e-mail's subject repeats in every buyer bubble ("Re: 650 ml containers ... (0706)") | Show the subject once per thread (first message, or when it changes) | P3 |
| Header | the 19 Dec "Order locked: waiting for your approval" note (FRONTEND_CHANGES_16DEC "19 Dec" item 6) is not there | Show it next to the approval card while the final quote waits for Approval 2 | P2 |
| Console | `An empty string ("") was passed to the href attribute` (4 times) | Render no link (or `href={undefined}`) when the target is missing | P3 |

### 3.3 Leads, "By buyer"

![Leads by buyer: OWNER header broken over two lines, owner and last-active cut off](improvment_frontend_images/crm_leads_by_buyer.png)

| Field | What the user sees | Do | Priority |
|---|---|---|---|
| **OWNER** | the header breaks as "OWNE / R"; names cut to "Sara...", "Ham..." | Give OWNER and LAST ACTIVE a minimum width (about 120 px); the header never breaks inside a word | P2 |
| **STAGE** | "Quotation in ..." | Minimum width, or the short stage name with the full one on hover | P3 |
| **EMAIL**, **COMPANY** | cut without a way to read them | `title` (hover) with the full value on every cut cell | P3 |
| **PHONE** | "—" on almost every row (most buyers come by e-mail, chat or Telegram) | Show one **Contact** column with the buyer's channel and value (the `preferred_channel` first) instead of a mostly empty Phone column | P3 |
| **DEALS** | the number only | Make it a link to that buyer's deals (`GET /v1/deals?contact_id=`, done) | P3 |
| Mobile | the card shows the name, company, stage and time | Add the deal number and product (they are in `products`) so a salesperson can tell two orders of one buyer apart | P3 |

### 3.4 Overview (home)

![Overview: labels cut off in the cards](improvment_frontend_images/crm_overview.png)

| Field | What the user sees | Do | Priority |
|---|---|---|---|
| **Open deals by stage** | the labels "Quote Negotiation Ready" run together | Shorter labels or a slight angle; the full name on hover | P3 |
| **Deal results** | "Quotes sent 0 · Response 2 min · 30 ..." cut | Two lines | P3 |
| **Inbox by type** | "Change re...", "Quote app...", "Below mini..." | Full labels (the legend has room for two lines) | P3 |
| **Waiting for you**, BUYER / TYPE | "Checkpoint Buyer · D...", "Quote app..."; one row's WHAT is "ai review" in lower case | Hover text on cut cells; the WHAT text with a capital ("AI review") | P3 |
| Console | `Next.js encountered the unstable value Date.now() in a Client Component` on `/` | Read the time inside an effect or the `useNow` hook (not during render) | P3 |

### 3.5 Personal Information (the dashboards page)

![The dashboards page is called "Personal Information"](improvment_frontend_images/crm_personal_information.png)

**What the user sees:** the menu item and title "Personal Information" over sales figures (waiting for me, quotes
sent, deals won, team approvals). **Why:** "Personal Information" reads as the user's profile; the profile is
**Account**. The manager also sees "Deals won 0" here while the Overview shows "Won 9": the first is the manager's own
deals, the second the team's, and nothing says so. **Do (P2):** call the page "My dashboard" (or "Performance"); label
the first row "My deals" and the second "Team"; for the manager add the team's quotes sent and deals won (the
manager board, `GET /v1/dashboards/manager`), and do not call the MD board (2.5). The previous-period comparison
(BE-10) is queued in the backend.

### 3.6 Contacts

![Contacts: an anonymous website visitor shows as "—"](improvment_frontend_images/crm_contacts.png)

| Field | What the user sees | Do | Priority |
|---|---|---|---|
| Console | `<button> cannot be a descendant of <button>` (a hydration error) | A `<button>` is drawn inside another `<button>` on this page (React names both in the console); make the outer one a `<div role="button">` or a link, and keep one real button | P2 |
| **NAME** of a website visitor who gave no name | "—" | "Website visitor (no name yet)" and the first message's date, as the pipeline does ("Buyer (name not given)") | P3 |
| **ALL** tab | staff and buyers mixed | Open on **Client** by default; staff are under Settings, Users | P3 |

### 3.7 Login (CRM and CMS)

| Field | What the user sees | Do | Priority |
|---|---|---|---|
| Code step, e-mail | "An emailed code can't approve quotes" | Remove the line: since 17 Dec (#333) the e-mailed code and the authenticator are the same two-step sign-in with the same rights; an approval with an e-mailed code works (the final live test approved every quote that way) | P1 |
| Sign-in button before the page has loaded | a click before the page is ready only reloads the login page, with no message | Disable the **Login** button until the form is ready (it is a client form), so a fast click is never lost | P3 |

### 3.8 Tables everywhere (CRM and CMS)

Rows open with a click handler (`router.push`), not a link. **Why:** a user cannot open a deal or a CMS page in a new
tab (middle click, Ctrl+click), and a keyboard user cannot reach the row. **Do (P3):** make the first cell of each
row a `<Link>` to the page, keep the row click for the mouse.

### 3.9 Settings, Inventory, Orders, Requests, Inbox

These opened without errors for the manager. Orders and Requests gain fields from the backend list (BE-07 order
columns, BE-21 request paging (BE-22 filters are built), BE-24 deleted-items paging, BE-27 setting labels and units); each
arrives through `make handoff` (CRM_API.md, OpenAPI, Postman) when it is built.

## 4. CMS

![CMS, Products: every row reads "Aluminium Container & Lid"](improvment_frontend_images/cms_products.png)

| Field | What the user sees | Do | Priority |
|---|---|---|---|
| **Products**, NAME | 78 rows, most called "Aluminium Container & Lid": the editor cannot tell them apart | Add the reference (the document key / SKU) and the size under the name; a thumbnail when the backend gives one (`thumbnail` in DocumentSummary, queued) | P1 |
| **Products**, STATUS | every row "Live, with unpublished changes" (ERP import drafts) | A filter "Has unpublished changes", and in the row a short hint of who changed it (`updated_by`, queued) | P2 |
| **Select all** | checkboxes, but no action | Show the bulk actions only when the backend's bulk endpoint is there (queued); until then hide the checkboxes | P2 |
| Sign-in | works; the "Set up the authenticator app after signing in" hint shows at every sign-in to anyone without an authenticator | Show it once, with a link to Account | P3 |

## 5. Website (Rizwan)

The home page and the mobile home page opened without console errors or failed calls; the chat was tested end to
end by the final live test (all website scenarios pass). Nothing new to build; the 19 Dec items are in
`FRONTEND_CHANGES_16DEC.md` "19 Dec".

![Website home](improvment_frontend_images/web_home.png)

## 6. The frontend team's backend list of 19 Dec: what was refused, and why

The whole list, item by item, is in `FRONTEND_REQUESTS_19DEC.md`. These are the items **not built**, each with its
reason (Hamthan's rule: usability only; no flow, AI, guard or restriction changes):

| Item | Request | Why it is not built |
|---|---|---|
| BE-06 | Add one product with a form | The catalogue comes from the ERP list (D61, #173, #283); a one-product form would make items with no ERP link: no stock and no website variant match. Add new items in the ERP export or the product workbook. |
| BE-09 (4) | A minimum stock per item | No per-item minimum exists, and Arifa has given none; it needs Arifa's levels first (OPEN_QUESTIONS part 1.10). |
| BE-14 | Negotiate in the stock unit; check against stock | It is the AI's negotiation, excluded from this document. Already decided: quantities and prices are talked per unit (the ERP pack) with 2 decimals (#151, #282), and the buyer never hears stock levels (#91). For the screen: show `unit` with `pieces_per_unit` from the requirement and the quote line (2.3). |
| BE-17, BE-18, BE-19 | AI loops; review the AI log; new AI extraction fields | AI behaviour, tools and agents are excluded by Hamthan's rule. The live tests check every message in the timeline. |
| BE-25 (part) | Page visitors on the MD board | Page visitors are not counted anywhere in the system: there is no web analytics in v1. The other MD board figures (won deals, best sellers, sales by hour / day / month, escalations, website deals) are queued. |
| BE-28 | Hide the minimum price and FX from sales | A restriction: Hamthan decides; not changed by this document. |
| BE-30 | Attachments on a deal | A new feature (storage, size limits, retention, virus scanning): Hamthan's decision. |
| CMS packing field | One field for packing | Touches the units rule (#282, #284); waits for Hamthan. |
| CMS rich text | Rich text in content | Needs one agreed format checked by the backend and drawn by the website (Hamthan + Rizwan). |

**Built for you on 19 Dec** (use them now): BE-11 deal search with `company_name`, `value` and `q`; BE-13
`company_id` filter; BE-15 `reason: "mfa_required"`; BE-23 buyer and company on requests and inbox items; BE-26
`created_at` on deals; BE-32 `POST /v1/tasks/done {ids}`; BE-12 `GET /v1/users/backups`; BE-22 filters on `GET /v1/change-requests` (`type`, `assigned_to`, `escalated`, `q`); and from the final test the `not_assigned` /
`other_salesperson` reasons (3.1). **Queued** (built in the order of FRONTEND_REQUESTS_19DEC.md, each announced
through the regenerated API documents): BE-03, 05, 07, 08 (1), 09 (1-3), 10, 20, 21 (paging changes the answer's shape: agreed with Nishath first), 24, 25, 27, 29 and the
CMS rows marked Build.

## 7. How to check your fix

1. `npm run build` passes (2.1).
2. Sign in as `sales`, open every page with the browser console open: no `403` and no red errors (2.5).
3. Open a deal whose product is sold per unit (for example the 650 ml container, 500 pcs per unit): the quote line
   reads in units and the total adds up (2.3).
4. On a deal where the buyer asked to stop, the stop shows as a grey system line (2.4).
5. Run the walk-through again: `node live-test/scripts/fe_usability.mjs` from the backend repo
   (`live-test/RUN_FROM_SCRATCH.md` section 10a) and compare the screenshots.
