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

## 0. What `Hamthan_Fix` already changed (19 Dec, evening)

On Hamthan's decision (#355), the backend team took your latest code, fixed what it could on a branch called
`Hamthan_Fix` in each repo, and pushed it. **Your branches are untouched.** Each `Hamthan_Fix` starts exactly at
your commit (the CMS one also has your later commit 3896887 merged in), so the difference is only our work:

| Repo | Your branch → `Hamthan_Fix` | See the difference |
|---|---|---|
| CRM | `vercel_version1` 062a21a → `Hamthan_Fix` 6a19510 (6 commits) | `git diff origin/vercel_version1..origin/Hamthan_Fix`, or GitHub "Compare" |
| CMS | `vercel_version1` 03967a2 → `Hamthan_Fix` 26ae99e (2 commits), then your 3896887 merged in: 9f93449 | `git diff origin/vercel_version1..origin/Hamthan_Fix` |
| Website | `rizwan` e3261c9 → `Hamthan_Fix` 8990872 (1 commit) | `git diff origin/rizwan..origin/Hamthan_Fix` |

Pull it, build it, compare it with your own version of each fix, and keep whichever is better. Every branch passes
`npx tsc --noEmit`, `npx eslint src` and `npm run build`. Item by item:

| Item (section below) | What `Hamthan_Fix` does | Files |
|---|---|---|
| **CRM** 2.1 build fails | `Sidebar` and `TopBar` sit in `<Suspense fallback={null}>`; the Overview reads today with `useNow` (no `Date.now()` while rendering); `npm run build` passes | `app/(dashboard)/layout.tsx`, `TodayDashboard.tsx` |
| 2.1, follow-up: hydration | the `<Suspense>` lets the bar and sidebar hydrate after the page, which gave "Hydration failed" on four pages; `HydrationSafeSession` shows them the session as the server drew it until they hydrate, and `PageTitle` waits until the bar has mounted | `store/session.tsx`, `PageTitle.tsx`, `TopBar.tsx`, `layout.tsx` |
| 2.2 content editors in the CRM | `CrmOnly` is back: "This account uses the CMS" with Log out | `store/session.tsx`, `layout.tsx` |
| 2.3 piece price | `quantityText` / `priceText`: "120 units (60,000 pcs)" and "AED 56.35 per unit of 500 pcs" in the comparison and the request result; in the quote table each on two lines ("120 units" over a grey "60,000 pcs", "AED 56.35" over "per unit of 500 pcs") so the Total column stays inside the card. The backend's "Agreed with buyer" line now reads per unit as well (2f93d54) | `quote/QuoteLines.tsx`, `QuoteCompare.tsx`, `requests/RequestCard.tsx` |
| 2.4 internal lines as bubbles | every `direction: "internal"` line is a grey system line; a staff note reads "Note by <name>: …" (`actor_name`); the channel shows on system lines; a **team note** box posts `POST /v1/deals/{id}/notes` (BE-29) | `deal/ActivityChat.tsx`, `lib/api/crm.ts` |
| 2.5 / 2.6 manager-only calls and tools | `roles.ts` gains an `ONLY` map from the "Who" lines (staff list, approvals, ERP items / costs, unpriced, repricing, product edit, workbook, manager / MD boards); `can()` checks it first. "Who covers me" reads `GET /v1/users/backups` | `config/roles.ts`, `account/AccountScreen.tsx`, `lib/api/admin.ts` |
| 3.1 closed deal | `not_assigned` / `other_salesperson` show the backend's message as a sentence (capital first letter, full stop); "doesn't exist" only for 404 | `deal/DealDetail.tsx` |
| 3.2 deal page | the empty `href` console error is gone (a stat card without a link was a `div` with `href=""`, also on every board); "Not given" instead of ✕; labelled **Record a stop** / **I shared my personal contact** buttons with help lines; "Order locked: waiting for your approval" next to the open approval | `DealDetail.tsx`, `BuyerConversation.tsx`, `QuotePanel.tsx` |
| 3.3 leads by buyer | headers never break inside a word (`break-keep`); Owner and Last active wider | `DataTable.tsx`, `pipeline/BuyerBoard.tsx` |
| 3.4 Overview | the `Date.now()` warning is gone (see 2.1); the cut labels are not changed yet | `TodayDashboard.tsx` |
| 3.5 dashboards page | "My dashboard"; the MD section uses the real `won_deals`, `escalated_count`, website deals, best sellers and sales by hour / day / month (BE-25) | `Sidebar.tsx`, `dashboards/DashboardsScreen.tsx` |
| 3.6 contacts | the phone card row is a `div role="button"` (no button inside a button); "Buyer (name not given)" | `DataTable.tsx`, `records/ContactsScreen.tsx` |
| 3.7 login | the wrong "An emailed code can't approve quotes" line is removed (#333) | `login/LoginScreen.tsx` |
| 3.9 orders, products, settings | Orders: product (+ more lines), quantity, value, reorder date, buyer and company (BE-07); Catalog: price "from AED x" (BE-08); Settings: labels and units (BE-27); Message texts: titles (BE-27) | `records/OrdersScreen.tsx`, `products/ProductsScreen.tsx`, `settings/*` |
| `ui.tsx` stat card | a card without a link renders a plain `div` (no `href=""`) | `components/ui.tsx` |
| BE-31 notifications | "older" asks with the oldest one's `created_at`, as the backend reads `before` | `NotificationList.tsx` |
| API types | regenerated from the 19 Dec OpenAPI (`npm run api:types`); sample data completed | `lib/api/schema.d.ts`, `lib/demo/*` |
| **CMS** 4 product names | the list shows a thumbnail, the backend's title ("name (ref, size)") and the key; the status column adds "No Arabic"; the changed column says who | `CollectionScreen.tsx` |
| 4 filters | "Has unpublished changes" and "Missing Arabic" | `CollectionScreen.tsx` |
| 4 thumbnails, who changed it | a picture that doesn't load shows an empty tile (the imported products point at `www.arifapack.com/images/catalogue/…`, which serves them only once the new site is live); a system change reads "ERP import", "Website import" or "CRM catalogue" (`authorLabel`), not its id | `CollectionScreen.tsx` |
| 4 select all | bulk publish / take off / delete in one call (`POST /v1/cms/collections/{c}/bulk`), with the refused items in the message | `lib/api/cms.ts` |
| new: order | **Change order** panel: move items up and down, **Save order** (`PUT /v1/cms/order/{c}`), no draft | `CollectionScreen.tsx` |
| new: search | **Search all content** on the start page (`GET /v1/cms/search`), above your new cards and type filters of 3896887 (the merge kept your Overview as it is and adds only the search) | `OverviewScreen.tsx` |
| new: versions | **See what changed** for any earlier version (`GET …/versions/{n}`) | `editor/VersionHistory.tsx` |
| new: media | **Where it's used**, **Rename…**, and for the manager / MD the **Deleted files** list with Restore | `MediaLibrary.tsx` |
| new: rich text (#354) | fields marked `"x-format": "rich-text"` get a toolbar (bold, italic, ##, ###, lists, link), a preview and the backend's check before Save (no English placeholder on the Arabic tab, as your fields of 3896887) | `editor/RichTextField.tsx`, `SchemaForm.tsx` |
| new: x-format / x-admin | `x-format` color / time / date / path drive the format checks; `x-admin` fields (also optional ones) fold under "Advanced" | `SchemaForm.tsx`, `fieldRules.ts` |
| 4 sign-in hint | shown until **Got it**, and it now says the authenticator is set up in the CRM's Account (the CMS has no Account page) | `login/LoginScreen.tsx` |
| packing (#353) | the sample data uses `specs.pieces_per_carton`; the API types have no `qty` on the product | `lib/demo/demo-content.ts` |
| **Website** rich text (#354) | `RichText.tsx` draws the one format as React elements (never HTML): section bodies, a product's description, a family's blurb, an industry's use, the chairman's message; a story's scene label shows the plain words | `components/site/RichText.tsx`, `CmsText.tsx`, sections |
| packing (#353) | read from `specs.pieces_per_carton` (the CMS still sends a read-only `qty` copy); the product page no longer shows "Packing" and "One unit" with the same words | `data/catalogue.ts`, `sections/product/ProductDetail.tsx` |

**After the fixes** (the same walk-through again, `live-test/results/fe_usability_fixed/`): 50 pages, 0 console errors
and 0 failed calls on every page but two, both expected: the salesperson opening a deal of another salesperson (403
`not_assigned`, shown as its sentence, 3.1) and the script asking for a CMS collection that does not exist (404).
The merged CMS (start page with search, a product's rich text, Products) was opened again after the merge: 0 errors.

**Not changed on `Hamthan_Fix`** (still yours, as described below): 3.2 the salesperson tile and the repeated e-mail
subject; 3.3 hover text, the Contact column, the deal links and the mobile card; 3.4 the cut
labels; 3.6 the ALL tab; 3.7 the early Login click; 3.8 rows as links.

## 2. Must fix first (P1)

### 2.1 The CRM production build fails

**Status:** done on `Hamthan_Fix` (section 0).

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

**Status:** done on `Hamthan_Fix`.

The 17 Dec `CrmOnly` wrapper was removed from the dashboard layout on 18 Dec. It showed a content editor "This
account uses the CMS" with a Log out button. **Why:** a content editor has no CRM rights; without the wrapper they
land in the CRM shell and every page answers 403. **Do:** put `CrmOnly` back (it is still in the git history of
`Hamthan_Fix`, `src/store/session.tsx`).

### 2.3 The quote shows a rounded piece price instead of the price per unit

**Status:** done on `Hamthan_Fix`; the backend's "Agreed with buyer" line too (Backend 2f93d54).

![After the fix: "120 units" over "60,000 pcs", "AED 56.35" over "per unit of 500 pcs"; the total adds up](improvment_frontend_images/crm_deal_quote_fixed.png)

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

**Status:** done on `Hamthan_Fix`.

![Deal page, Activity: "Buyer stopped our e-mails (the other channels go on)" drawn as a black AI e-mail bubble](improvment_frontend_images/crm_deal_top.png)

**Page:** deal page, **Activity**. **What the user sees:** the last bubble "AI · Email: Buyer stopped our e-mails
(the other channels go on)" looks like an e-mail the AI sent to the buyer. **Why:** it is an internal note
(timeline `kind: "opt_out"`, `direction: "internal"`); nobody received it. A salesperson reading it as sent would
think we e-mailed a buyer who asked us to stop. **Do:** every timeline line with `direction: "internal"` (opt-outs,
change-request notes, negotiation notes, agreements, handoffs) is a grey centred **system line**, like the
"AI change request (quantity) for ..." line above it, never a chat bubble; only `direction: "in"` and `"out"` are
bubbles.

### 2.5 The salesperson's screens call manager-only APIs

**Status:** done on `Hamthan_Fix` (check the console as `sales`, section 7).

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

**Status:** done on `Hamthan_Fix`.

![Catalog as a salesperson: the ERP COSTS tab, Import / export and Add product are shown](improvment_frontend_images/crm_catalog_sales.png)

**Page:** Catalog, signed in as a salesperson. **What the user sees:** the tabs **ERP ITEMS** and **ERP COSTS**, the
buttons **Import / export** and **Add product**. **Why:** costs are for the manager and the MD only (#92); the other
three are manager / MD actions, so for a salesperson they fail with 403. **Do:** hide the ERP COSTS and ERP ITEMS
tabs, Import / export and Add product for the `sales` role (keep CSV / Excel of the list).

## 3. CRM, page by page

### 3.1 A deal the salesperson cannot open

**Status:** done on `Hamthan_Fix`.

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
(BE-10) is built: `compare=previous` on every board. **Status:** the name and the MD figures are done on
`Hamthan_Fix`; the "My deals" / "Team" labels and the manager's team row are still to do.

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

These opened without errors for the manager. The backend fields of the list are all built (19 Dec): BE-07 order
columns, BE-21 request paging (`offset`) and counts (`GET /v1/change-requests/counts`), BE-22 filters, BE-24
deleted-items `q` / `from` / `to` / `offset`, BE-27 setting labels and units, BE-09 stock history
(`GET /v1/stock/{id}/history`). **Status:** Orders, the Catalog price and the Settings labels are on `Hamthan_Fix`;
the requests paging, counts and filters, the deleted-items search and the stock history still need their screens.

## 4. CMS

![CMS, Products: every row reads "Aluminium Container & Lid"](improvment_frontend_images/cms_products.png)

| Field | What the user sees | Do | Priority |
|---|---|---|---|
| **Products**, NAME | 78 rows, most called "Aluminium Container & Lid": the editor cannot tell them apart | The backend's title now carries the reference and size ("Aluminium Container & Lid (8325)"); show it with the key and the `thumbnail` | P1, **done on `Hamthan_Fix`** |
| **Products**, STATUS | every row "Live, with unpublished changes" (ERP import drafts) | A filter "Has unpublished changes", and in the row who changed it (`updated_by`) | P2, **done on `Hamthan_Fix`** |
| **Select all** | checkboxes, but no action | The bulk endpoint is built: publish, take off or delete the selection in one call, and show the refused ones | P2, **done on `Hamthan_Fix`** |
| Sign-in | works; the "Set up the authenticator app after signing in" hint shows at every sign-in to anyone without an authenticator | Show it once; the set-up is in the CRM's Account (the CMS has none) | P3, **done on `Hamthan_Fix`** |
| Product, Description and the other text fields | plain text boxes | The rich-text fields (`"x-format": "rich-text"`, #354) get a small toolbar, a preview and the same check as the backend | **done on `Hamthan_Fix`** |
| Media library | no way to see where a file is used, rename it, or find a file deleted earlier | `GET /v1/cms/media/{id}/usage`, `PATCH … {filename}`, `GET /v1/cms/media/deleted` | **done on `Hamthan_Fix`** |
| Lists | no way to change the website's order in one go; no search across types; no view of an old version | `PUT /v1/cms/order/{c}`, `GET /v1/cms/search`, `GET …/versions/{n}` | **done on `Hamthan_Fix`** |
| Media upload on a PC | the browser cannot send the file | Not a screen problem: the signed address names the local file store `minio:9000`. Add `127.0.0.1 minio` to the PC's hosts file (the server uses Cloudflare R2's public address) | setting |

![CMS, the rich-text editor on a product (toolbar, preview, the format line)](improvment_frontend_images/cms_rich_text_fixed.png)

![CMS, Products after the fix: thumbnail, title with the reference, key, who changed it](improvment_frontend_images/cms_products_fixed.png)

![CMS, the start page after the merge: Search all content above your new cards](improvment_frontend_images/cms_search_fixed.png)

## 5. Website (Rizwan)

The home page and the mobile home page opened without console errors or failed calls; the chat was tested end to
end by the final live test (all website scenarios pass). Two backend changes need the website (both done on
`Hamthan_Fix`, section 0): the CMS's **rich text** (#354, drawn by `RichText.tsx`, never as HTML) and the **packing**
field (#353: `specs.pieces_per_carton`; the public product keeps a read-only `qty` copy, so an older build still
shows the packing). The other 19 Dec items are in `FRONTEND_CHANGES_16DEC.md` "19 Dec".

![Website, a product page: packing from specs.pieces_per_carton, one row per fact](improvment_frontend_images/web_product_fixed.png)

![Website home](improvment_frontend_images/web_home.png)

## 6. The frontend team's backend list of 19 Dec: what was refused, and why

The whole list, item by item, is in `FRONTEND_REQUESTS_19DEC.md`. These are the items **not built**, each with its
reason (Hamthan's rule: usability only; no flow, AI, guard or restriction changes):

| Item | Request | Why it is not built |
|---|---|---|
| BE-09 (4) | A minimum stock per item | No per-item minimum exists, and Arifa has given none; it needs Arifa's levels first (OPEN_QUESTIONS part 1.10). |
| BE-14 | Negotiate in the stock unit; check against stock | It is the AI's negotiation, excluded from this document. Already decided: quantities and prices are talked per unit (the ERP pack) with 2 decimals (#151, #282), and the buyer never hears stock levels (#91). For the screen: show `unit` with `pieces_per_unit` from the requirement and the quote line (2.3). |
| BE-17, BE-18, BE-19 | AI loops; review the AI log; new AI extraction fields | AI behaviour, tools and agents are excluded by Hamthan's rule. The live tests check every message in the timeline. |
| BE-25 (part) | Page visitors on the MD board | Page visitors are not counted anywhere in the system: there is no web analytics in v1. The other MD board figures (won deals, best sellers, sales by hour / day / month, escalations, website deals) are built. |
| BE-28 | Hide the minimum price and FX from sales | **Decided by Hamthan (#351): not hidden.** The salesperson needs the minimum and the rate to know when a typed price goes to the manager; the AI never sees the minimum. |
| BE-30 | Attachments on a deal | **Decided by Hamthan (#352): not in v1.** |
| CMS `publish_at` | Publish at a set time | Not refused: still to be built (the last CMS row). |

**Corrected (19 Dec):** BE-06 (add one product with a form) was listed here as refused by mistake. `POST /v1/products`
exists (#205): the manager or the MD adds one product, checked like a row of the workbook. The CMS packing field
(#353) and rich text (#354) were decided by Hamthan and are built.

**Built for you on 19 Dec** (use them now): BE-11 deal search with `company_name`, `value` and `q`; BE-13
`company_id` filter; BE-15 `reason: "mfa_required"`; BE-23 buyer and company on requests and inbox items; BE-26
`created_at` on deals; BE-32 `POST /v1/tasks/done {ids}`; BE-12 `GET /v1/users/backups`; BE-22 filters on `GET /v1/change-requests` (`type`, `assigned_to`, `escalated`, `q`); and from the final test the `not_assigned` /
`other_salesperson` reasons (3.1). **Built later on 19 Dec** (in the regenerated API documents): BE-03 (409
`product_in_use`), BE-04 (a new authenticator waits beside the live one), BE-07, BE-08 (1), BE-09 (1-3), BE-10,
BE-20 (3), BE-21 and BE-24 (paged by `offset`, so the answer keeps its shape), BE-25, BE-27, BE-29 and every CMS row
except `publish_at`. BE-05 and BE-06 were already there.

## 7. How to check your fix

1. `npm run build` passes (2.1).
2. Sign in as `sales`, open every page with the browser console open: no `403` and no red errors (2.5). On the
   local test stack the walk-through's salesperson (`kx.sales19`) was soft-deleted after the 19 Dec run: restore it
   from **Deleted items** (manager or MD) before a salesperson walk-through.
3. Open a deal whose product is sold per unit (for example the 650 ml container, 500 pcs per unit): the quote line
   reads in units and the total adds up (2.3).
4. On a deal where the buyer asked to stop, the stop shows as a grey system line (2.4).
5. Run the walk-through again: `node live-test/scripts/fe_usability.mjs` from the backend repo
   (`live-test/RUN_FROM_SCRATCH.md` section 10a) and compare the screenshots (`OUT_NAME=<folder>` keeps each run
   apart; the 19 Dec after-fix run is `live-test/results/fe_usability_fixed/`).
6. Compare your branch with `Hamthan_Fix` (section 0) and keep the better version of each fix.
