# Run the whole backend from scratch on this PC, then test it with Postman (3 Dec 2026, evening)

For Hamthan (and any tester on a Windows PC with Docker Desktop). Every command is typed in **Windows PowerShell**,
one line at a time, in the order below. Nothing here changes the code.

**Starting point (3 Dec evening).** Every Kairox and SigNoz container and image was deleted on purpose, so you build
and start everything yourself with the commands below. The data volumes were kept; the project name of this guide
(`kxuser`) never had any, so your stack starts empty. SigNoz (monitoring) is not needed on this PC: it is installed
on the server at go-live (`infra/server/README.md` §5).

You get your own copy of the code, your own database and your own containers (project name `kxuser`), separate from
the developer's working folder and test stack (`kxlive`). Both stacks use the same ports (API on 38000), so only one
of them runs at a time.

What runs: the API, the background workers, PostgreSQL, Redis, a mail server (Stalwart), MinIO (file storage),
Phoenix (AI trace viewer), pgAdmin (database viewer), the real AI models (Groq / Gemini through a small proxy) and
stand-ins ("fakes") for WhatsApp, Telnyx calls, SES and Telegram, so nothing reaches a real buyer.

## 0. Before you start (once)

| Command / action | What it does |
|---|---|
| Docker Desktop -> Settings -> Resources -> Advanced -> **Disk image location** = `F:\DockerData` -> Apply & restart | Keeps Docker's 80 GB disk off the full C: drive. |
| `docker version` | Checks Docker is running (both "Client" and "Server" must answer). |
| `git --version` | Checks Git is installed. |
| `py -m pip install --user httpx` | Installs the one Python library the mail set-up script needs. |

## 1. Get the code

| Command | What it does |
|---|---|
| `cd F:\arifaPack\Backend` | Your code folder (any clone of the branch works the same, for example `F:\kairox-user`). Every later command runs from this folder. First time on a PC: `git clone -b Hamthan_Dev https://github.com/Arifaa-Pack/Backend.git F:\arifaPack\Backend`. |
| `git status` | Shows your own changes. If `docker-compose.yml` is listed (your `54321:54321` port edit), undo it with `git checkout -- docker-compose.yml`: the port is now a setting (`KX_DEV_PG_PORT`, section 9). |
| `git checkout Hamthan_Dev` then `git pull` | Takes the newest code of `Hamthan_Dev`. |
| `git fetch origin` then `git checkout Bug_Fix_1` then `git pull` | **The 4 Dec fixes (5 Dec):** the branch with the fixes for your 4 Dec report (WP-F1 … F11 in `docs/V1_CHANGE_PLAN.md`). Rebuild the images (section 2); the `migrate` step adds `crm_0031` and `cms_0003` (soft delete, one MD). What the frontends must change: `docs/handoff/BUGFIX1_FRONTEND_CHANGES.md`. New Postman requests: CRM "Deleted items", deal requirements (add / edit / delete); CMS delete / deleted / restore; Website "renew". |
| `Copy-Item "C:\Users\head user\Desktop\Hamthan\Clinets\client-4-aluminium-coil\kairox-platform-v1\kairox-platform\.env" .env` | Copies your settings file with the keys the stack needs: `GEMINI_API_KEY`, `GROQ_API_KEY` (AI replies), `KX_MAIL_USER`, `KX_MAIL_PASSWORD` (the Hostinger mailbox that sends real e-mail). Starting from `.env.example` instead works too; then add those four lines yourself. `.env` is never committed. |

## 2. Build every image and start

Only **one** image is built from the code: `kxlive/app:local`. The API, the workers, Beat, the one-off `migrate` job
and the two test helpers (`fakes`, `llmproxy`) all run it. The other six are ready-made and Docker downloads them by
itself on the first start: Postgres 18 with pgvector, Redis 8.2, Stalwart (mail), MinIO (files), Phoenix (AI traces)
and pgAdmin 9.19 (about 4.5 GB in all).

| Command | What it does |
|---|---|
| `docker build -t kxlive/app:local .` | Builds the backend image from the code: Python 3.14, every package, Chromium for quote PDFs. 5-15 minutes the first time; faster now because Docker kept its build cache (add `--no-cache` to build from zero). **Build before `up`**: otherwise Docker tries to download `kxlive/app:local` from the internet and stops with "pull access denied". |
| `$dc = @('compose','-p','kxuser','-f','live-test/compose/live.yml','-f','live-test/compose/frontends.yml','--env-file','.env')` | Saves the long Docker Compose options in `$dc`, so the next commands stay short (`docker @dc ...`). Type it again in every new PowerShell window. |
| `docker @dc up -d` | Downloads the six ready-made images the first time, then creates and starts the stack in the background: postgres, redis, minio, stalwart, fakes, llmproxy, phoenix, pgadmin, then `migrate` (creates every table once and stops), then api, worker, worker-ai, beat. |
| `docker @dc ps -a` | Shows each service. Expected: `migrate` "Exited (0)", the others "Up" / "healthy" (give it about a minute). |
| `curl.exe http://localhost:38000/healthz` | The API answers `{"status":"ok"}` when it is up. (Use `curl.exe`: plain `curl` in PowerShell is a different command.) |
| `docker images` | Lists the images: `kxlive/app:local` and the six downloaded ones. |

## 3. Mail, so sign-in codes reach your inbox

| Command | What it does |
|---|---|
| `py live-test\scripts\stalwart_setup.py admin:live-test-admin` | Sets up the local mail server once. On a new stack it first gives Stalwart its name and domain (a new Stalwart answers nothing else until then) and restarts it once by itself: you see "First set-up saved … restarting …". Then it creates the `hamthan` mailbox the app sends from and a route that delivers every outside address through Hostinger. Codes for a Gmail address then arrive in Gmail (check Spam the first time). Stalwart's own admin login is saved to `live-test\.local\stalwart_admin.txt` (you do not need it). After this set-up Stalwart's admin page **does not open at http://localhost:38090** ("Unknown client id": Stalwart then believes its address is https://mail.kairoxaitech.com); open it at https://stalwart.localhost/admin instead, after the two commands just below. Nothing needs the page: the scripts do every setting, and `docker @dc logs stalwart` shows what Stalwart does. Safe to run again ("primaryKeyViolation" then only means the mailbox exists). `admin:live-test-admin` is the test admin set in `live.yml`. |

**Stalwart's admin page (optional):**

| Command | What it does |
|---|---|
| `Get-Content live-test\scripts\stalwart_webadmin.py \| docker exec -i kxuser-api-1 python - admin:live-test-admin` | Runs inside the api container: makes a certificate for `stalwart.localhost` (self-made, 825 days) and gives Stalwart that address. Every browser sends `*.localhost` to this PC, so nothing else to set up. Safe to run again. |
| `docker @dc up -d stalwart` | Recreates Stalwart with port 443 open (this PC only) and the new address. Its data stays. |
| Browser: https://stalwart.localhost/admin | The browser warns once about the self-made certificate: **Advanced -> Proceed to stalwart.localhost**. Sign in as `admin` / `live-test-admin`. |

**Never open Stalwart's mail port (32525) in a browser** (Docker Desktop shows it as a link): a browser speaks
HTTP, Stalwart reads every line as a bad mail command, counts it as a port scan and, after 30, bans the sender for
good. Inside Docker every connection from this PC comes from one address (the stack network's gateway), so the
whole PC is then refused by Stalwart (`stalwart_setup.py` and any other connection from the PC). The app and
Postman keep working (the app has its own address; Postman talks to the API). Since 3 Dec `stalwart_setup.py` puts
the private address ranges on Stalwart's never-ban list, so a stack set up with it cannot ban the PC. If the PC is
banned already (log lines "Banned due to scan" / "Blocked IP address"):

| Command | What it does |
|---|---|
| `Get-Content live-test\scripts\stalwart_unban.py \| docker exec -i kxuser-api-1 python - admin:live-test-admin` | Runs the unban script **inside the api container** (not banned): removes every ban and adds the private ranges to the never-ban list. Prints the ban it removed. |
| `docker @dc restart stalwart` | Stalwart reads its ban list again (the change applies on restart). Then the PC reaches Stalwart again. |

## 4. Company data the platform needs

| Command | What it does |
|---|---|
| `Get-Content live-test\scripts\e2e_seed_channels.sql \| docker exec -i kxuser-postgres-1 psql -U postgres -d pack_automation` | Adds the company's channel accounts for this test stack in one step: the WhatsApp number of the stand-in, the alerts number, the sales e-mail address and the message templates. Without them, buyer WhatsApp messages are dropped. (A real install uses `kx channels add` and `kx templates import` instead, or `POST /v1/admin/channel-accounts`: `docs/GO_LIVE_CHECKLIST.md`.) |
| `docker exec kxuser-api-1 kx channels list` | Shows the channel accounts the platform now has (channel, purpose, address, status). Expected: the WhatsApp sales and alerts numbers and the sales e-mail. |
| `docker exec kxuser-api-1 kx content import-site` | Loads the current website into the CMS and CRM: the product catalogue, pages, chapters and Arabic text (from the copy inside the image). |
| `powershell -ExecutionPolicy Bypass -File data\load_data.ps1` | **Or all of this section in one step (4 Dec):** the website content into the CMS (this also fills the AI's site map and knowledge base, which the chat needs to move the pages), Arifa's ERP stock list, **test** prices for every for-sale item, and the test channels and templates. Safe to run again. What each file is: `data\README.md`. |

The ERP stock list and the prices are loaded through Postman in section 6.7, with a manager or MD login (or by `data\load_data.ps1` above, with test prices).

## 5. Staff logins: there is no sign-up page

Nobody signs up. **Staff logins are made for people**: the first ones with the commands below, later ones by an
admin or the MD in Postman (folder 02, "Create a QA staff user"). Each new login gets a **one-time password**,
printed once; at the first sign-in the person replaces it and sets up an authenticator app on their phone.
**Buyers never sign up either**: a buyer becomes a contact in the CRM the moment they write on WhatsApp, Telegram,
e-mail or the website chat.

Use real mailboxes you can open. One Gmail address with `+` names gives every role its own login, and all the codes
land in the same inbox. Do not use `@kairoxaitech.com` addresses here: the local mail server keeps those instead of
delivering them.

| Command | What it does |
|---|---|
| `docker exec kxuser-api-1 kx create-user --email yourname+md@gmail.com --name "Test MD" --role md` | Creates the Managing Director login and prints `temporary password: ...` once. **Copy it now**: it is not shown again. |
| `docker exec kxuser-api-1 kx create-user --email yourname+manager@gmail.com --name "Test Manager" --role manager` | Sales manager. |
| `docker exec kxuser-api-1 kx create-user --email yourname+sales@gmail.com --name "Test Sales" --role sales` | Salesperson. Add `--phone +9715XXXXXXXX` if you want click-to-call and WhatsApp alerts for this person. |
| `docker exec kxuser-api-1 kx create-user --email yourname+admin@gmail.com --name "Test Admin" --role admin` | Admin. |
| `docker exec kxuser-api-1 kx create-user --email yourname+editor@gmail.com --name "Test Editor" --role content_editor` | CMS editor (website content). |

| Role | What this login is for |
|---|---|
| `sales` | Deals, contacts, the inbox, quotes: Approval 1 and Approval 2 of his own deals, staff replies to buyers. |
| `manager` | Everything a salesperson sees, plus prices and the price list, special-price approvals, reassigning deals, dashboards. |
| `md` | Like the manager, plus the MD-only reports and decisions. |
| `admin` | Users, settings, channel accounts. Cannot approve quotes. |
| `content_editor` | Website content in the CMS (folder 15) only. |

A lost one-time password: run `kx create-user` again with another e-mail, or use "Forgot password" (folder 01,
requests 11 and 12). A lost phone (authenticator): an admin or the MD runs "Reset a user's authenticator" (folder 02).

## 6. Postman, step by step

### 6.1 Import (once)

1. Postman -> **Import** (in a normal workspace, not a Local Mode one) -> select both files:
   `docs\handoff\postman\Kairox.postman_collection.json` and `docs\handoff\postman\Kairox-local.postman_environment.json`
   from your code folder.
2. Top-right drop-down: select the environment **"Kairox - local live-test stack"**. Every request uses it.

### 6.2 The variables

Environments -> "Kairox - local live-test stack" -> column **Current value**. Only the variables in the first table
are yours to type; the requests fill in all the others by themselves.

**You type these:**

| Variable | What to put in it | When |
|---|---|---|
| `staff_email` | the e-mail of the login you want to sign in with (section 5) | before 6.3, and each time you change who is signed in (6.5) |
| `staff_password` | that login's password: first the one-time password, after the change the new one | same |
| `new_password` | the password you want instead of the one-time password (at least 12 characters) | before 6.3, round 1 |
| `email_code` | the 6-digit code from the e-mail "Your sign-in code" (valid 10 minutes; each "Send" makes a new code, use the newest) | after request 2 |
| `totp_code` | the 6-digit code your authenticator app shows right now (it changes every 30 s; the same code twice is refused) | before requests 6 and 7 |
| `run_destructive` | `yes`: requests that change data for good (price tiers, approvals, orders) refuse to run otherwise. Your stack is a test stack, so this is safe | once |
| `turnstile_token` | `XXXX.DUMMY.TOKEN.XXXX` (the stack uses Cloudflare's always-pass test key) | once, for folder 10 |
| `wa_verify_token` | `live-wa-verify` (the test value in `live-test\compose\live.yml`) | once, for folder 09 |
| `telnyx_callback_secret` | `live-telnyx-callback-secret` (test value, same file) | once, for folder 13 |
| `quote_sku`, `quote_quantity` | already `8325-01-ARF-1X1000-PCS` and `10000`; change them to the product you priced in 6.7 | optional |

**Filled in by the requests (never type these):** `access_token`, `refresh_token`, `access_expires_at`,
`challenge_token`, `me_user_id`, `token_sales`, `token_manager`, `token_md`, `token_admin`, `token_<role>_emailcode`,
and every id the later requests need (`deal_id`, `deal_version`, `contact_id`, `company_id`, `version_id`,
`approval_id`, `special_approval_id`, `cr_id`, `product_id`, `tier_id`, `order_id`, `user_id`, `sales_user_id`,
`session_id`, `session_token`, `asset_id` ...). A request that needs an id the environment does not have yet says
so; run the request before it in the same folder ("List ...", "Create ...") first.

The access token lasts 15 minutes; the collection renews it by itself before each request (you sign in once per
12 hours).

### 6.3 First sign-in of a login (once per login: three short rounds)

Folder **01 Staff sign-in and MFA**. Fill `staff_email`, `staff_password` (the one-time password) and `new_password`.

| Round | Requests | What happens |
|---|---|---|
| **1. Replace the one-time password** | **1** Login -> **2** Send the email sign-in code -> put the code from your inbox in `email_code` -> **3** Verify the email code -> **4** Change password | 4 answers 204. Now copy `new_password` into `staff_password` (the console says so too). |
| **2. Set up the authenticator** | **1** Login -> **2** Send the email sign-in code -> new code into `email_code` -> **3** Verify -> **5** Enrol your authenticator app -> open the response's **Visualize** tab, scan the QR code with Google or Microsoft Authenticator (or type the key shown) -> put the app's 6-digit code in `totp_code` -> **6** Confirm the authenticator code | 6 answers 204: the authenticator is active for this login. |
| **3. Sign in with the authenticator** | wait until the app shows a **new** code -> put it in `totp_code` -> **1** Login -> **7** Second step with the authenticator code -> **8** Who am I | 7's test says "Signed in as <role> (mfa=true)"; 8 shows the user. You are signed in. |

Why the authenticator: approvals, prices, settings and user changes need a session signed in with it (`mfa=true`).
A session from an e-mailed code (round 1) gets **403** there, as designed.

### 6.4 Every next sign-in

Put the app's current code in `totp_code`, then **1** Login -> **7** Second step -> **8** Who am I. That is all.

### 6.5 Changing who is signed in

Postman holds one session at a time: whoever signed in last. To act as another person (for example the
salesperson drafts a quote, then the manager approves the special price), change `staff_email` and
`staff_password` to that login and do 6.4 again. The ids saved so far (`deal_id`, `version_id`, `approval_id` ...)
stay in the environment, so the manager continues on the same deal.

### 6.6 Which login each folder needs

| Folder | Sign in as | Notes |
|---|---|---|
| 00 Health and keys | nobody | |
| 01 Staff sign-in and MFA | everyone, once each | 6.3 / 6.4 |
| 02 Users and admin settings | admin or MD (users), manager or MD (settings), with the authenticator | "Create a QA staff user" makes a new login (the API's answer shows its one-time password once) |
| 03 Contacts, companies and deals | salesperson for most; manager or MD (with the authenticator) for reassigning and a few others | each request's description says who |
| 04 Products, stock and price list | manager or MD with the authenticator (prices, ERP import); a salesperson can only read | 6.7 |
| 05 Quotes, approvals and change requests | salesperson with the authenticator (Approval 1 and 2); manager with the authenticator (special prices) | 6.5 to switch |
| 06 Payment, won and orders | salesperson or manager with the authenticator | |
| 07 Dashboards and exports | manager or MD; a salesperson sees his own | |
| 08 Channels admin | admin with the authenticator | |
| 09 Buyer simulation - WhatsApp | nobody: the collection signs the message like Meta would | needs `wa_verify_token` |
| 10 Buyer simulation - Website chat | nobody: a website visitor session (the folder saves it) | needs `turnstile_token` |
| 12 Unsubscribe link | nobody: the buyer's signed link | |
| 13 Telnyx call webhooks | nobody: Telnyx's signed URL | needs `telnyx_callback_secret` |
| 14 Negative and security tests | needs three saved sessions: the salesperson with the authenticator (6.4), the salesperson with an e-mailed code only (round 1 requests 1-3 of 6.3, after the first sign-in), the admin with an e-mailed code only | each request should be refused (401 / 403 / 422): that is the pass |
| 15 CMS: website content and editors | content editor, admin, manager or MD | the public requests need nobody |

### 6.7 Load the data (signed in as the manager or the MD, with the authenticator)

Folder `04 Products, stock and price list`:

- "Import the ERP stock list": Body -> binary -> select `docs\arifa-actual-current-stock.xlsx` from your code
  folder. Send it with `dry_run=true` (Params tab) to see what would change, then set `dry_run=false` and send again
  to save it.
- "List products" (saves `product_id`), then "Add a price tier": change the body to real numbers, for example
  `{"min_qty": "1000", "max_qty": null, "list_price": "0.38", "min_price": "0.33"}`. A product with a price
  becomes quotable. Put its code in `quote_sku`.

### 6.8 Test

Folders 03 to 15, in order. Each request's description says who may call it and what answer to expect; the green
"Test Results" tab says whether it got it. The buyer side (WhatsApp, website chat) is in folders 09 and 10.

### 6.9 When something goes wrong

| You see | Why | Do |
|---|---|---|
| `401` on any request | the session ended (12 hours) or you never signed in in this environment | 6.4 |
| `403` "multi-factor authentication required" | the session came from an e-mailed code; approvals, prices, settings and users need the authenticator | 6.4 (the authenticator rounds of 6.3 if it was never set up) |
| `403` "requires role ..." | this login's role may not call it | sign in as the role in 6.6 (6.5) |
| `429` on Login | too many sign-ins in a short time (a protection) | wait one minute, then Login again |
| request 7 or 6 refuses the code | the code changed (30 s), or the same code was used twice | wait for the next code in the app, put it in `totp_code`, send again |
| no e-mail with the code | Spam folder; section 3 not done; or an `@kairoxaitech.com` address | check Spam; run section 3; use a Gmail address |
| request 3 refuses the code | older than 10 minutes, or not the newest one | request 2 again and use the newest code |
| a request says `run_destructive` | it changes data for good | set `run_destructive` to `yes` (6.2) |
| `422` with a `reason` | a business rule refused it (the body says which) | read the `reason`; the request's description lists the expected refusals |
| `{{deal_id}}` (or another id) shows in the URL | the request that saves it was not run | run the "List ..." or "Create ..." request before it in the same folder |

### 6.10 New on 3 Dec (change plan WP-E6 ... WP-E13), worth a close look

- Folder 03 "Create the QA deal by hand" with a catalogue product and a quantity: the first quote is drafted by itself and
  waits for Approval 1. Without a catalogue product, the inbox gets a "Pricing needed" task instead.
- Folder 03 "Staff make the final quote" (`POST /v1/deals/{deal_id}/final-quote`): the worst-case path when the AI does not make
  the final quote (#138). 422 `quote_not_sent` until a quote was sent; then the final version goes to
  Approval 2 as usual. A buyer message the AI does not answer on such a deal puts a "Final quote needed"
  task in the salesperson's inbox.
- Folder 03 "My inbox" now shows "buyer not reached" and "stop to review" tasks; "Mark an inbox task done"
  (`POST /v1/tasks/{task_id}/done`) closes one (the inbox request saves `task_id`).
- Folder 05 "Open the PDF sent to the buyer" (`GET /v1/quote-versions/{version_id}/pdf`): the exact PDF the buyer got (404 before it is made).
- Folder 05 "Get one quote version": lines carry `brand`, `carton_qty`, `cartons`, `carton_price`; no payment terms.
- Folder 08 "Add a channel account" (`POST /v1/admin/channel-accounts`, admin with MFA): 409 for the same account twice.
- Error answers: a refused rule is `application/problem+json` with a `reason` you can read in the body.

## 7. Day to day

| Command | What it does |
|---|---|
| `docker @dc logs -f api worker worker-ai` | Follows the backend's logs live (Ctrl+C to stop following). |
| `docker @dc -f live-test/compose/debug.yml up -d --force-recreate api worker worker-ai beat` | Debug mode (8 Dec): every step of every flow in the logs, with the buyer's text and the AI's answer. Without `debug.yml` the same command switches it off. How to read it: `live-test/DEBUGGING.md`. |
| `docker exec kxuser-api-1 kx debug deal <deal id or number> --texts` | One deal's whole story from the databases, and what it is waiting for ("why did it freeze?"). `kx debug recent` lists the latest deals. |
| `powershell -File live-test\scripts\capture_logs.ps1 -Name <run> -Deal <deal id>` | Saves a test run's logs (all containers, in time order) to `live-test\results\logs\`, and that deal's lines on their own. |
| `docker @dc stop` | Stops your stack; the data stays. |
| `docker @dc start` | Starts it again as it was. |
| `git pull` then `docker build -t kxlive/app:local .` then `docker @dc up -d` | Takes the newest code: pull, rebuild the image, recreate the app containers (the database migrates itself). |
| `docker @dc down -v` | Deletes your stack **and its data** (database, mail, files), to start again from step 2. |

Other addresses while it runs: **pgAdmin (the database viewer) http://localhost:35050**: sign in `admin@example.com` /
`admin`, open Servers → "Kairox local Postgres", password `postgres` (tick "Save password"); the four databases are
`pack_crm`, `pack_automation`, `pack_agents`, `pack_cms`. Phoenix (AI traces) http://localhost:36006, MinIO console http://localhost:39501
(user `kxlive`), how many messages each stand-in (WhatsApp, Telnyx, SES) received http://localhost:39000/_stats,
the Telegram stand-in's messages http://localhost:39000/_telegram.

## 8. The real Telegram test (3 Dec)

You are the **salesperson** (Postman, your `+sales` login); a colleague is the **buyer** on his own phone, writing
to the bot **@ArifaPackbot**. Put both mobiles in `.env`, in E.164 with the country code (read only by the live-test
scripts, never by the platform):

| Variable | Whose number | Used for |
|---|---|---|
| `LIVE_SALESPERSON_PHONE` | yours (the salesperson) | the test salesperson's phone: staff alerts and click-to-call |
| `LIVE_BUYER_PHONE` | your colleague's (the buyer) | the number the buyer gives in the chat; the test checks the deal got it |

On Telegram every message reaches the buyer **from the bot**, never from a personal number, and a bot can write
to someone only after they opened it and pressed **Start** once; from then on the bot sends the quotes and the
follow-ups and waits for the buyer's replies. Everything runs on your stack: the real Telegram, the real Claude, the real e-mail.
Do sections 2 to 6.4 first (stack up, signed in as the salesperson with the authenticator).

| Command / action | What it does |
|---|---|
| `docker @dc -f live-test/compose/claude.yml -f live-test/compose/telegram.yml up -d --force-recreate api worker worker-ai beat` | Points the app at the real Claude (spend cap 4 USD a day) and the real Telegram bot from `.env` instead of the stand-ins. |
| `docker exec kxuser-api-1 kx telegram info` | Shows the bot's name and "webhook: (none)". A webhook must not be set for the next step. |
| Second PowerShell window, in the same folder: `py live-test\scripts\telegram_forward.py` | Telegram cannot reach this PC, so this window collects the bot's new messages and hands each one to your stack, exactly as Telegram would. It prints one line per message (no text). Keep it open during the test; Ctrl+C stops it. |
| Your colleague: Telegram → search `@ArifaPackbot` → **Start** | Opens the chat with the bot. |

Then the scenarios, in order. Your alerts as salesperson come by **e-mail** (your `+sales` Gmail) and in Postman
folder 03 "My inbox"; staff WhatsApp alerts go to the stand-in until real WhatsApp exists.

| # | The buyer writes in Telegram | You do (Postman) | Expected |
|---|---|---|---|
| 1 | "Hi, I need 750 ml aluminium containers with lids, 20,000 pcs, delivery Dubai", then his name and a phone number when asked | — | Plain-text answers, no price, no stock words; the Requirement Summary PDF arrives in Telegram (no prices). A quote needs a phone or e-mail (#116). |
| 2 | — | "My inbox" → the approval → approve (folder 05, MFA) | The quote PDF arrives in Telegram; the message says "at our prices of <date>" and has **no** "valid until" (rule A). |
| 3 | "Can you do a better price?" | — | An in-range step if the price list has one, otherwise a holding line; never below the minimum. |
| 4 | A much lower price than offered | "My inbox" shows the special-price request; you get the e-mail alert | The buyer gets a holding line and a follow-up question; the AI keeps answering other questions (never silent). |
| 5 | "OK, I accept" | Approval 2 of the final quote in "My inbox" → approve (MFA) | The final quote PDF in Telegram; the deal is READY_TO_CLOSE. Leave it 2 working days: "Waiting for payment" appears in your inbox (#128). |
| 6 | On a second deal: you take the Telegram chat over first, then he writes "I agree" | "Staff make the final quote" (folder 03) | "Final quote needed" in your inbox; your final quote goes to Approval 2 like the AI's (#138). |
| 7 | "STOP" | — | One message "You're unsubscribed from Arifaa Pack messages on this channel…"; nothing more on Telegram. His e-mail (if given) still works: a stop counts only where it is said (#147). |
| 8 | In the website chat (http://localhost:3000), "stop" | — | The chat carries on; nothing is stopped from the website. |

**Switch back** to the stand-ins: `docker @dc up -d --force-recreate api worker worker-ai beat` (without the two
files). (The e-mail to outside addresses, #143, was tested earlier.)

## 9. Run the backend from a terminal (Windows, without the app containers)

For debugging: the API and the worker run as ordinary Windows programs from your code folder; only PostgreSQL and
Redis run in Docker. Since 3 Dec the `kx` command reads `.env` from the folder you run it in (a variable already
set in PowerShell wins, so `$env:KX_...` lines still work but are no longer needed), and every event loop it starts
works on Windows (before, `kx migrate` failed with "Psycopg cannot use the 'ProactorEventLoop'").

| Command | What it does |
|---|---|
| `winget install astral-sh.uv` | Installs uv, the Python package manager (once). |
| `uv sync --all-packages --all-extras` | Installs Python 3.14 and every package into `.venv` (once, and again after each `git pull`). |
| In `.env`: `KX_DEV_PG_PORT=54321` | Only if your PC already runs its own PostgreSQL on 5432: the Docker Postgres then answers on 54321. Inside the container Postgres stays on 5432, so never write `54321:54321` in `docker-compose.yml` (that maps to a port nothing listens on). `KX_DEV_REDIS_PORT` does the same for Redis. |
| In `.env`: `KX_CRM_DSN=postgresql+asyncpg://pack_crm_app:dev@localhost:54321/pack_crm`, and the same for `KX_AUTOMATION_DSN` (`pack_automation_app` / `pack_automation`), `KX_AGENTS_DSN` (`pack_agents_app` / `pack_agents`), `KX_CMS_DSN` (`pack_cms_app` / `pack_cms`) | Where the programs find the four databases (use 5432 if you did not change the port). `.env.example` has the four lines. |
| In `.env`: `KX_REDIS_URL=redis://localhost:6379/0` and `KX_APP_CELERY_BROKER_URL=redis://localhost:6379/8` | Redis for the API and the worker's queue. |
| `docker compose up -d postgres redis pgadmin` | Starts the database, Redis and pgAdmin from the root `docker-compose.yml`; the first start creates the `pack_*` databases and their logins. pgAdmin: http://localhost:5050, sign in `admin@example.com` / `admin`, open "Kairox local Postgres" (password `postgres`). `KX_DEV_PGADMIN_PORT`, `KX_DEV_PGADMIN_EMAIL`, `KX_DEV_PGADMIN_PASSWORD` in `.env` change them. |
| `uv run kx migrate` | Creates or updates every table. Prints nothing when everything is up to date; `echo $LASTEXITCODE` shows 0. |
| `uv run kx api` | The API on http://localhost:8000 (`KX_APP_API_PORT` changes the port). Check: `curl.exe http://localhost:8000/healthz` → `{"status":"ok"}`. Ctrl+C stops it. |
| Second window: `uv run kx worker --pool solo` | The background worker. On Windows `--pool solo` is needed (Celery's default pool does not run on Windows). |
| Third window: `uv run kx beat` | The one scheduler (follow-ups, reminders). Only one beat per database: never while a Docker stack's beat uses the same database. |

If `kx migrate` says `password authentication failed for user "crm_app"`, the DSNs were not read: run it from the
folder that holds `.env`, and check the four `KX_..._DSN` lines (the default without them is
`crm_app:dev@localhost:5432/crm`).

Checked on 3 Dec on the developer's PC (Windows 11, against a running stack's Postgres and Redis): `kx migrate`
exit 0 from a folder holding only `.env`; `kx api` started and served the CMS home page from the database;
`kx worker --pool solo` connected to Redis and reported ready. Not checked from a terminal: quote PDFs (they need
Chromium, which the Docker image has; a Windows terminal run logs "using WeasyPrint only") and the voice worker.
For those, use the Docker stack (sections 2 to 7).
