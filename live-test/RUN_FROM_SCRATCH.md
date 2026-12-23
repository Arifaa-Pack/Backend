# Run the whole product from scratch on this PC, exactly as it runs on the server (16 Dec 2026)

For Hamthan (and any tester on a Windows PC with Docker Desktop). Every command is typed in **Windows PowerShell**,
one line at a time, in the order below. Nothing here changes the code.

**What changed on 16 Dec (#315, "test the real product"):** the stack is now the repo's own `docker-compose.yml`,
the **same image and the same processes as the server** (api, worker, worker-ai, beat, migrate). Only your `.env`
differs from the server. Nothing sits between the product and the outside world any more:

- the AI calls **Gemini** (your paid key) directly, with **Claude** as the standby (capped at 4 USD a day);
- e-mail goes through the product's own **mail server (Stalwart)**, which sends real mail out through Hostinger;
- **Telegram** delivers the bot's messages to the product's real webhook through a tunnel;
- files go to **MinIO** (the Silo build), the same image as the server's file store (#360);
- **WhatsApp and calls are off** (no settings) until their real accounts exist.

The old test stack (`live.yml`: an AI proxy, a "fakes" container and a mail bridge) is in `live-test/archive/`.

Your stack's project name is **`kxlocal`** (containers `kxlocal-api-1` ...). Only one stack runs at a time on a PC:
stop any other first (`docker ps` shows them).

## 0. Before you start (once)

| Command / action | What it does |
|---|---|
| Docker Desktop -> Settings -> Resources -> Advanced -> **Disk image location** = `F:\DockerData` -> Apply & restart | Keeps Docker's 80 GB disk off the full C: drive. |
| `docker version` | Checks Docker is running (both "Client" and "Server" must answer). |
| `git --version` | Checks Git is installed. |
| `py -m pip install --user httpx` | Installs the one Python library the mail set-up script needs. |

## 1. Get the code and your settings

| Command | What it does |
|---|---|
| `cd F:\kairox-user` | Your code folder. Every later command runs from this folder. First time on a PC: `git clone -b Debug_Logs https://github.com/Arifaa-Pack/Backend.git F:\kairox-user`. |
| `git fetch origin` then `git checkout Debug_Logs` then `git pull` | Takes the newest code (the branch is pushed at the end of the current build, #6 of 16 Dec). |
| `notepad .env` | Your settings file (never committed). **Once:** paste the whole of `live-test\local-stack.env.example` at its end and fill the lines marked "yours": the Gemini key, the Claude key, the Telegram bot token, its webhook secret and name, the mailbox password, and two secrets of your own (the file says how to make them). Keep the keys you already had. |
| `$dc = @('compose','-p','kxlocal','--profile','mail','--profile','storage','--profile','obs')` | Saves the Docker Compose options in `$dc`, so the next commands stay short (`docker @dc ...`). The three profiles add the mail server, the file store (MinIO) and Phoenix (AI traces). Type it again in every new PowerShell window. |

## 2. Build the image and start

Only **one** image is built from the code: `kairox/app:local`, the same `Dockerfile` the server builds. The API, both
workers, Beat and the one-off `migrate` job all run it. The others are ready-made and Docker downloads them by
itself on the first start: Postgres 18 with pgvector, Redis 8.2, Stalwart (mail), MinIO (files), Phoenix (AI
traces), pgAdmin (database viewer).

| Command | What it does |
|---|---|
| `docker @dc build api` | Builds the product image from the code: Python 3.14, every package, Chromium for quote PDFs. 5-15 minutes the first time. |
| `docker @dc up -d` | Creates and starts the stack in the background: postgres, redis, minio, stalwart, phoenix, pgadmin, then `migrate` (creates every table once and stops), then api, worker, worker-ai, beat. |
| If `up` stops with "ports are not available ... 5432" | Windows or another PostgreSQL holds port 5432 on this PC: add `KX_DEV_PG_PORT=54321` to `.env` and run `docker @dc up -d` again (inside Docker the database keeps 5432). |
| `docker @dc ps -a` | Shows each service. Expected: `migrate` "Exited (0)", the others "Up" / "healthy" (give it about a minute). |
| `curl.exe http://localhost:38000/healthz` | The API answers `{"status":"ok"}` when it is up (38000 = `KX_DEV_API_PORT` in `.env`). Use `curl.exe`: plain `curl` in PowerShell is a different command. |
| `docker exec kxlocal-api-1 kx platform show` | The vendors the product uses, per field. Expected for `llm`: `gemini -> claude`; `llm_primary gemini`. WhatsApp and calls show no vendor (off). |

## 3. Mail, so sign-in codes and quotes reach real inboxes

**19 Dec: the test mailbox is `kxtest@arifa.parts`**, on the client's dedicated server. Mail for arifa.parts
arrives at the server's own mail program (Exim, cPanel), and the server can pass a buyer's reply on to this PC
(see "Receiving a buyer's reply" below); mail for `kairoxaitech.com` arrives at Hostinger, where nothing can pass it
on. First make the mailbox in cPanel (Email Accounts, `kxtest@arifa.parts`), then put these lines in `.env`:

| `.env` line | What it is |
|---|---|
| `KX_MAIL_USER=kxtest@arifa.parts` | The cPanel mailbox this mail server sends through, and its domain (arifa.parts). |
| `KX_MAIL_PASSWORD=...` | That mailbox's cPanel password. |
| `KX_MAIL_RELAY_HOST=mail.arifa.parts` and `KX_MAIL_RELAY_PORT=465` | Where every mail to an address outside this mail server goes: the server's Exim, logged in as `kxtest@arifa.parts`. Exim signs it (DKIM) and sends it on. Without these two lines the mail goes through Hostinger as before. |
| `KX_AUTO_STALWART__USERNAME=kxtest` and `KX_AUTO_STALWART__PASSWORD=...` | The product's own mailbox in this mail server (address `kxtest@arifa.parts`) and its password; the set-up script gives it this password. |
| `KX_AUTO_SES__FROM_ADDRESS=kxtest@arifa.parts` | The address the product writes from. |
| `KX_AUTO_STALWART__AUTHSERV_ID=mail.arifa.parts` | The product trusts only the sender check this mail server writes (M8), never one a sender wrote into the mail. |
| `KX_MAIL_LOCAL_DOMAINS=kairoxaitech.com` | Only for the scripted live tests: their made-up mailboxes (`kx.md@`, `buyer.s01@` ...) live in this mail server under that domain. Leave it out for a test by hand. |

| Command | What it does |
|---|---|
| `$env:STALWART_URL = 'http://localhost:8090/jmap'` | Tells the set-up script where this stack's mail server answers. |
| `py live-test\scripts\stalwart_setup.py admin:local-dev-only` | Sets up the mail server from `.env`, like an admin on the server: its name `mail.arifa.parts` and domain `arifa.parts` (from `KX_MAIL_USER`), the product's mailbox `kxtest`, and one route out: an address with a mailbox here (`kxtest@`) stays here, every other address goes to `mail.arifa.parts:465`, `info@arifa.parts` and other cPanel mailboxes included. No DKIM keys of its own (Exim signs). On a new stack it restarts the mail server once after the first set-up, and once more at the end, because the routes apply only after a restart ("Routes saved; restarting ..."). Safe to run again. `admin:local-dev-only` is the local admin of `docker-compose.yml`. |
| `docker @dc up -d --force-recreate api worker worker-ai beat` | The app reads the mailbox now that it exists. `--force-recreate`, not `restart`: only a new container reads a changed `.env`. |
| Check sending | Postman folder 01, "Send the email sign-in code", for a login whose e-mail is a Gmail address. The code arrives (check Spam the first time); in Gmail, ⋮ → "Show original": SPF, DKIM and DMARC say PASS (DKIM only after cPanel → Email Deliverability → arifa.parts → Repair). |

**The mail server from empty** (deletes every mail in it and every made-up test mailbox; the CRM keeps its own
copy of every mail it received). Then run this section again from the top:

| Command | What it does |
|---|---|
| `docker @dc stop api worker worker-ai beat` | Pauses the app, so nothing reads a mailbox that is about to go. |
| `docker @dc rm -s -f stalwart` | Stops and removes the mail server's container. |
| `docker volume rm kxlocal_stalwart-v1 kxlocal_stalwart-v1-etc` | Deletes its mail and its settings. |
| `Remove-Item live-test\.local\stalwart_admin.txt, live-test\.local\kx_buyers.json -ErrorAction SilentlyContinue` | Forgets its old admin login and the list of made-up buyer mailboxes. |
| `docker @dc up -d stalwart` | A new, empty mail server; wait until `docker @dc ps stalwart` says healthy. |

**The product's e-mail channel follows the address.** The CRM sends from, and files replies under, the company
e-mail account whose address is the From address. When it changes (here from `hamthan@kairoxaitech.com`): Postman
folder 08, "Company channel accounts (saves account_id)", then "Edit a channel account (admin, MFA)" with
`{"is_default": false, "status": "disabled"}` on the old one, then
`docker exec kxlocal-api-1 kx channels add --channel email --provider ses --external-id kxtest@arifa.parts --name "Arifa Pack sales (test)" --address kxtest@arifa.parts --purpose customer --secret-ref e2e --default`
(the same values `data\load_data.ps1` uses).

**Receiving a buyer's reply (arifa.parts).** A reply to `kxtest@arifa.parts` arrives at the server's Exim. The
client adds, once, as root in WHM, a route that hands `kxtest@arifa.parts` to the server's port 2526; this PC opens
that port with an SSH tunnel to its own mail server (2525). Nothing else changes for the product (#315): it reads
its Inbox as always.

| Command | What it does |
|---|---|
| `ssh -i "$env:USERPROFILE\.ssh\kairox_kx" -N -o ExitOnForwardFailure=yes -R 2526:localhost:2525 kx@162.0.220.29` | Opens the tunnel: the server's port 2526 (on the server only) leads to this PC's mail server. Keep the window open while testing. If it stops at once, the server does not allow tunnels yet. Without it the server keeps the mail and tries again later. |
| Reply from Gmail to a quote | Expected: the reply shows in the CRM and the AI answers. In the mail's headers this mail server writes `spf=fail` (the mail came through the tunnel, not from Google): expected. Gmail's DKIM signature is unchanged, so `dkim=pass` and `dmarc=pass`, and that is what lets the AI answer (M8). |

**Only with the old `kairoxaitech.com` set-up (Hostinger).**

A buyer's e-mail cannot reach a PC from the internet (no public mail address): `kairoxaitech.com`'s MX is
Hostinger, so a real reply lands in the Hostinger mailbox, never here. Mail sent straight to this mail server (port
2525) is not enough for the AI either: from a PC it fails the sender checks or lands in Junk (no reverse DNS, a home
IP, SPF softfail), and the product then gives it to staff, never to the AI (M8, #145). Replies and quotes go out
to real addresses.

**For now (Hamthan, 19 Dec, #344): the IMAP bridge, test only.** `live-test\scripts\imap_bridge.py` plays the
internet's MX hop: it watches the Hostinger inbox (read-only) and hands each new message from a test buyer to this
mail server, byte for byte. It is never part of the product (nothing imports or starts it; #315 stays the rule).

| Command | What it does |
|---|---|
| `uv run python live-test\scripts\imap_bridge.py buyer. 120 import` | For 2 hours, copies every mail whose From contains `buyer.` (only test buyers, never the rest of the mailbox) into the company mailbox's Inbox, the way an MX hands a mail over after its own checks (`import`: JMAP, so the home-IP hop cannot put it in Junk; Hostinger's verdict header stays on top and the product makes its own M8 decision from it). Without `import` it sends over SMTP to port 2525 instead (lands in Junk on a PC). Needs `KX_MAIL_USER` / `KX_MAIL_PASSWORD` (Hostinger) and `KX_AUTO_STALWART__USERNAME` / `_PASSWORD` in `.env`. |
| Write as the buyer | From any mail program that sends through Hostinger as a test address of the domain, e.g. `buyer.test1@kairoxaitech.com`, to the company address; the final test script does this itself (`final_19dec.py`). Make the buyer's local mailbox first (`live_lib.mailbox`), so the AI's answers have somewhere to land. |

**Never open the mail port (2525) in a browser**: the mail server reads it as a port scan and bans the PC. If that
happened (log lines "Banned due to scan"): `Get-Content live-test\scripts\stalwart_unban.py | docker exec -i
kxlocal-api-1 python - admin:local-dev-only`, then `docker @dc restart stalwart`.

## 4. Staff logins first: there is no sign-up page

Nobody signs up. **Staff logins are made for people**: the first ones with the commands below, later ones by an
admin or the MD in Postman (folder 02, "Create a QA staff user"). Each new login gets a **one-time password**,
printed once; at the first sign-in the person replaces it and sets up an authenticator app on their phone.
**Buyers never sign up either**: a buyer becomes a contact in the CRM the moment they write on WhatsApp, Telegram,
e-mail or the website chat.

Use real mailboxes you can open. One Gmail address with `+` names gives every role its own login, and all the codes
land in the same inbox. Since 19 Dec (#290) the local mail server keeps only mail for a mailbox it holds itself
(`kxtest@`, and the scripted tests' made-up mailboxes); every other address, `@kairoxaitech.com` or `@arifa.parts`
included, goes out through `mail.arifa.parts`.

| Command | What it does |
|---|---|
| `docker exec kxlocal-api-1 kx create-user --email yourname+md@gmail.com --name "Test MD" --role md` | Creates the Managing Director login and prints `temporary password: ...` once. **Copy it now**: it is not shown again. |
| `docker exec kxlocal-api-1 kx create-user --email yourname+manager@gmail.com --name "Test Manager" --role manager` | Sales manager. |
| `docker exec kxlocal-api-1 kx create-user --email yourname+sales@gmail.com --name "Test Sales" --role sales` | Salesperson. Add `--phone +9715XXXXXXXX` if you want click-to-call and WhatsApp alerts for this person. |
| `docker exec kxlocal-api-1 kx create-user --email yourname+admin@gmail.com --name "Test Admin" --role admin` | Admin. |
| `docker exec kxlocal-api-1 kx create-user --email yourname+editor@gmail.com --name "Test Editor" --role content_editor` | CMS editor (website content). |

| Role | What this login is for |
|---|---|
| `sales` | Deals, contacts, the inbox, quotes: Approval 1 and Approval 2 of his own deals, staff replies to buyers. |
| `manager` | Everything a salesperson sees, plus prices and the price list, special-price approvals, reassigning deals, dashboards. |
| `md` | Like the manager, plus the MD-only reports and decisions. |
| `admin` | Users, settings, channel accounts. Cannot approve quotes. |
| `content_editor` | Website content in the CMS (folder 15) only. |

A lost one-time password: run `kx create-user` again with another e-mail, or use "Forgot password" (folder 01,
requests 11 and 12). A lost phone (authenticator): an admin or the MD runs "Reset a user's authenticator" (folder 02).

On a new stack create at least the **MD** and the **manager** before section 5: the ERP import there sends its
report to them and stops when nobody holds those roles.

## 5. Company data the platform needs

| Command | What it does |
|---|---|
| `powershell -ExecutionPolicy Bypass -File data\load_data.ps1 -Project kxlocal` | Loads everything the product needs, in order: the website content into the CMS (this also fills the AI's site map and knowledge base, which the chat needs to move the pages), Arifa's ERP stock list (the committed copy has no costs, #259), made-up **test** prices for every for-sale item, and the channels and message templates (the test e-mail account is the stack's own sending address, `KX_AUTO_SES__FROM_ADDRESS`). Safe to run again. On macOS / Linux: `pwsh data/load_data.ps1 -Project kxlocal`. What each file is: `data\README.md`. |
| `docker exec kxlocal-api-1 kx channels list` | Shows the channel accounts (channel, purpose, address, status): the sales e-mail and Telegram. |

## 5a. Telegram, through the real bot (optional, any time after section 2)

| Command / action | What it does |
|---|---|
| `docker @dc --profile tunnel up -d cloudflared` | Starts a Cloudflare quick tunnel: a temporary public HTTPS address for this PC's API (free, no account). |
| `powershell -ExecutionPolicy Bypass -File live-test\scripts\telegram_tunnel.ps1` | Reads the tunnel's address and runs the product's own `kx telegram set-webhook` with it, so **Telegram itself** delivers the bot's messages to the product. Prints the address and the bot's webhook state. A quick tunnel gets a new address at every start: run this again after each start of `cloudflared`. |
| Telegram -> search the bot (`KX_AUTO_TELEGRAM__BOT_USERNAME`) -> **Start** | Opens the chat; from now on the bot answers through your stack. |
| `docker exec kxlocal-api-1 kx telegram info` | Shows the bot and its webhook (the tunnel address). |

**Before the server goes live**, the server's own address replaces the tunnel (`kx telegram set-webhook` on the
server, `docs/GO_LIVE_CHECKLIST.md` A13).

## 6. Postman, step by step

### 6.1 Import (once)

1. Postman -> **Import** (in a normal workspace, not a Local Mode one) -> select both files:
   `docs\handoff\postman\Kairox.postman_collection.json` and `docs\handoff\postman\Kairox-local.postman_environment.json`
   from your code folder.
2. Top-right drop-down: select the environment **"Kairox - local live-test stack"** (its port 38000 matches `KX_DEV_API_PORT`). Every request uses it.

### 6.2 The variables

Environments -> "Kairox - local live-test stack" -> column **Current value**. Only the variables in the first table
are yours to type; the requests fill in all the others by themselves.

**You type these:**

| Variable | What to put in it | When |
|---|---|---|
| `staff_email` | the e-mail of the login you want to sign in with (section 4) | before 6.3, and each time you change who is signed in (6.5) |
| `staff_password` | that login's password: first the one-time password, after the change the new one | same |
| `new_password` | the password you want instead of the one-time password (at least 12 characters) | before 6.3, round 1 |
| `email_code` | the 6-digit code from the e-mail "Your sign-in code" (valid 10 minutes; each "Send" makes a new code, use the newest) | after request 2 |
| `totp_code` | the 6-digit code your authenticator app shows right now (it changes every 30 s; the same code twice is refused) | before requests 6 and 7 |
| `run_destructive` | `yes`: requests that change data for good (price tiers, approvals, orders) refuse to run otherwise. Your stack is a test stack, so this is safe | once |
| `turnstile_token` | `XXXX.DUMMY.TOKEN.XXXX` (the stack uses Cloudflare's always-pass test key) | once, for folder 10 |
| `wa_verify_token` | not used now: WhatsApp is off on this stack until the real account exists (folder 09 waits) | — |
| `telnyx_callback_secret` | not used now: calls are off on this stack until the Telnyx account exists (folder 13 waits) | — |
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

Since 17 Dec (#333) the e-mailed code is a full two-step sign-in too (`mfa=true`): approvals, prices, settings and
user changes work with either second step, so round 2 is optional. The authenticator is still worth setting up: only
an authenticator sign-in can replace a working authenticator, and the break-glass admin account needs it.

### 6.4 Every next sign-in

Put the app's current code in `totp_code`, then **1** Login -> **7** Second step -> **8** Who am I. That is all. Or
use the e-mailed code: **1** Login -> **2** Send the email sign-in code -> **3** Verify (#333).

### 6.5 Changing who is signed in

Postman holds one session at a time: whoever signed in last. To act as another person (for example the
salesperson drafts a quote, then the manager approves the special price), change `staff_email` and
`staff_password` to that login and do 6.4 again. The ids saved so far (`deal_id`, `version_id`, `approval_id` ...)
stay in the environment, so the manager continues on the same deal.

### 6.6 Which login each folder needs

"With the authenticator" below: since 17 Dec (#333) a sign-in with the e-mailed code works the same.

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
| 09 Buyer simulation - WhatsApp | (waits for the real WhatsApp account) | WhatsApp is off on this stack |
| 10 Buyer simulation - Website chat | nobody: a website visitor session (the folder saves it) | needs `turnstile_token` |
| 12 Unsubscribe link | nobody: the buyer's signed link | |
| 13 Telnyx call webhooks | (waits for the real Telnyx account) | calls are off on this stack |
| 14 Negative and security tests | needs two saved sessions: the salesperson (6.4), and the admin signed in with the e-mailed code (1, 2, 3 of 6.3) once the admin's authenticator is set up: N06 checks that such a session cannot replace the authenticator (#333), N07 that nobody issues a one-time password for themselves (#334) | each request should be refused (401 / 403 / 422): that is the pass |
| 15 CMS: website content and editors | content editor, admin, manager or MD | the public requests need nobody |

### 6.7 Load the data (signed in as the manager or the MD, with the authenticator)

Folder `04 Products, stock and price list`:

- "Import the ERP stock list": Body -> binary -> select `data\crm\erp-stock.xlsx` from your code folder (Arifa's
  ERP list without the costs; Arifa's own export, with them, is kept out of git since 17 Dec, #112). Send it with
  `dry_run=true` (Params tab) to see what would change, then set `dry_run=false` and send again to save it.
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
| `docker @dc logs -f api worker worker-ai` | Follows the product's logs live (Ctrl+C to stop following). |
| In `.env`: `KX_LOG_LEVEL=DEBUG`, `KX_LOG_CONTENT=true`, `KX_LOG_MASK=false`, then `docker @dc up -d --force-recreate api worker worker-ai beat` | Debug mode: every step of every flow in the logs, with the buyer's text and the AI's answer. Remove the lines (and recreate) to switch it off. Or, without a restart: `docker exec kxlocal-api-1 kx log debug --all --minutes 60` (or `--deal D-2026-00042`; at most 240 minutes; `--off` closes it, `--status` shows it). How to read the logs: `live-test/DEBUGGING.md`. |
| `docker exec kxlocal-api-1 kx debug deal <deal id or number> --texts` | One deal's whole story from the databases, and what it is waiting for ("why did it freeze?"). `kx debug recent` lists the latest deals. |
| `powershell -File live-test\scripts\capture_logs.ps1 -Name <run> -Deal <deal id>` | Saves a test run's logs (all containers, in time order) to `live-test\results\logs\`, and that deal's lines on their own. |
| `docker @dc stop` | Stops your stack; the data stays. |
| `docker @dc start` | Starts it again as it was. |
| `git pull` then `docker @dc build api` then `docker @dc up -d` | Takes the newest code: pull, rebuild the image, recreate the app containers (the database migrates itself). |
| `docker @dc down -v` | Deletes your stack **and its data** (database, mail, files), to start again from section 2. |

Other addresses while it runs: **pgAdmin (the database viewer) http://localhost:5050**: sign in `admin@example.com` /
`admin`, open Servers -> "Kairox local Postgres", password `postgres` (tick "Save password"); the four databases are
`pack_crm`, `pack_automation`, `pack_agents`, `pack_cms`. **Phoenix (every AI turn step by step) http://localhost:6006**.
**MinIO console http://localhost:9001** (user `kxlocal`, password `kxlocal-minio-secret`). The mail server's admin
http://localhost:8090 (`admin` / `local-dev-only`). **SigNoz (logs and traces)** runs on its own, as on the server:
`powershell -File live-test\signoz\start.ps1`, then set `KX_APP_OTLP_ENDPOINT=http://host.docker.internal:4318` in
`.env` and recreate the app containers; without it the product does not export and writes no "export failed" lines.

## 8. The real Telegram test

You are the **salesperson** (the CRM or Postman, your `+sales` login); a colleague is the **buyer** on his own phone,
writing to the bot. Do sections 2 to 5a first (stack up, mail set up, logins made, data loaded, the bot pointed at your stack).
Everything is real: Telegram, the AI (Gemini first, Claude as standby), e-mail. Put both mobiles in `.env`, in E.164
with the country code (read only by the test scripts, never by the product):

| Variable | Whose number | Used for |
|---|---|---|
| `LIVE_SALESPERSON_PHONE` | yours (the salesperson) | the test salesperson's phone: staff alerts and click-to-call |
| `LIVE_BUYER_PHONE` | your colleague's (the buyer) | the number the buyer gives in the chat; the test checks the deal got it |

On Telegram every message reaches the buyer **from the bot**, never from a personal number, and a bot can write
to someone only after they opened it and pressed **Start** once. Your alerts as salesperson come by **e-mail** (your
`+sales` Gmail) and in the CRM inbox; on Telegram too once you open your profile's "Get alerts on Telegram" link (#149,
built 16 Dec).

| # | The buyer writes in Telegram | You do (CRM / Postman) | Expected |
|---|---|---|---|
| 1 | "Hi, I need 750 ml aluminium containers with lids, 20 units, delivery Dubai", then his name and a phone number or e-mail when asked | — | Short plain-text answers with one follow-up question, no price, no stock words; the Requirement Summary PDF arrives in Telegram (no prices). |
| 2 | — | "My inbox" -> the approval -> approve (MFA) | The quote PDF arrives in Telegram; the deal moves to QUOTATION when it is sent (#319). |
| 3 | "It's a bit much, can you reduce it?" | — | The AI reads it as a counter-offer (no fixed words, #301): an in-range step, or a holding line; never below the minimum. |
| 4 | A much lower price than offered | "My inbox" shows the special-price request; you get the e-mail alert | The buyer gets a holding line and a follow-up question; the AI keeps answering other questions (never silent). |
| 5 | "Okay, let's close the deal" | Approval 2 of the final quote -> approve (MFA) | The final quote PDF in Telegram; the deal is READY_TO_CLOSE. |
| 6 | "STOP" | — | The AI asks once whether to stop messaging on Telegram (#302); after "yes", nothing more on Telegram; his e-mail (if given) still works. |
| 7 | In the website chat (http://localhost:3000), "stop" | — | The chat carries on; nothing is stopped from the website. |

Rows 3, 5 and 6 behave as written: WP-H9 is built (16 Dec), the AI reads each message with its history (no fixed words).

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

## 10. The SRS's ten scenarios, live (step 14, 17 Dec, #336)

The SRS's section 23 scenarios and the section 16 approval ladder, driven by scripts from outside only (a buyer in
the website chat, a Telegram update on the real webhook, e-mail through the local mail server, staff through the CRM
API). They use the real AI, so each run costs money: about USD 1 to 2.50 for the ten.

| Command | What it does |
|---|---|
| `uv run python live-test/scripts/live_staff_setup.py` | Once: a mailbox per staff member on the local mail server, then each person's own "Forgot password?", a new password and a sign-in with the e-mailed code, as people and IT would. |
| `uv run python live-test/scripts/live_scenarios.py --run run_gemini_pro --models "Gemini Pro"` | All ten scenarios (or name some: `s01 s03`; a name matches exactly, so `s06` is not `s06b`). Results, conversations and each deal's debug story go to `live-test/results/live_10_scenarios/<run>/` (git-ignored). `s06b` is the live approval ladder (it shortens the reminder minutes and restores them). |
| `$env:PW_DIR=...; node live-test/scripts/live_traces.mjs <run>` | The Phoenix AI trace of each conversation as images (needs `playwright-core` outside the repo in `PW_DIR` and a Chrome). |
| `node live-test/scripts/live_proofs.mjs <run>` | The proof images `debug_log_<scenario>_<seq>.png` in `<run>/proofs/`. |
| `uv run python live-test/scripts/ai_report.py run_gemini_pro_pass1="Gemini Pro, pass 1" run_claude_sonnet="Claude Sonnet 5.5" run_gemini_pro="Gemini Pro, pass 2" run_ladder_live="No AI (s06b)" run_gemini_pro_pass3="Gemini Pro, pass 3"` (the report of 17 Dec: one `run=label` per column) | `docs/AI_TESTED_REPORT.md`: every step of every run, each model's reply and actions, with the notes in `live-test/ai_report_notes.md`. |

Switch the model between runs in `.env` (`KX_PLATFORM__LLM_PRIMARY`, `KX_APP_GEMINI_MODEL_*`, `KX_APP_CLAUDE_MODEL_*`),
then `docker @dc up -d api worker worker-ai beat`. The website allows 20 new chat sessions per PC a day: for a long
day of runs raise `KX_APP_PUBLIC_SESSIONS_PER_IP_PER_DAY` and put it back afterwards.

## 10a. The final test of 19 Dec: the whole product three times, every channel (#344)

`live-test\scripts\final_19dec.py` runs the 19 Dec rules on all three channels, from outside only: website chat,
Telegram (the update Telegram delivers to the webhook) and e-mail (a test buyer writes from Hostinger; the script
starts the IMAP bridge of section 3 for the run). Staff act through the CRM API with the two-step sign-in. It needs a
**salesperson with a work phone** (the locked-order line names it): `docker exec kxlocal-api-1 kx create-user --email
kx.sales19@kairoxaitech.com --name "Sara Test Sales" --role sales --phone +971501234567`, then that login's mailbox,
password and first sign-in as in `live_staff_setup.py` (its entry is the `sales` role in `live-test\.local\kx_staff.json`).

| Command | What it does |
|---|---|
| `uv run python live-test\scripts\final_19dec.py run1` | The happy path on every channel: an e-mail buyer from the first mail to WON; a website buyer to the locked order; a Telegram buyer asked where to send the quote, the quote copied to the checked e-mail. |
| `uv run python live-test\scripts\final_19dec.py run2` | Several products and channels: containers with matching lids plus a tray (two orders, two references); the salesperson takes a Telegram chat over by hand and hands it back; a website buyer moves to Telegram and the link works for one account only; an e-mail buyer asks for a target total. |
| `uv run python live-test\scripts\final_19dec.py run3` | Edge cases: an Arabic Telegram buyer says STOP (only Telegram stops); an e-mail buyer changes the order after the lock and then stops e-mail only; a website buyer tries to trick the AI and insists below the minimum. |
| `... run2 w03` | One scenario of a run (its key or its first part). `--no-bridge` when the run has no e-mail buyer. |

Results go to `live-test\results\final_19dec_<run>\` (one JSON per scenario with the steps, the conversation and each
check, every deal's debug story, `summary.json` with the AI spend of each call, `bridge.log`). Each run costs about
USD 0.40-0.70 on Gemini. The results of 19 Dec are in `docs\AI_TESTED_REPORT.md` section 8a. `uv run python
live-test\scripts\final_report.py` writes them all into `live-test\FINAL_TEST_19DEC.md` (every check, conversation
and step; a first attempt that found a bug is kept beside its re-run).

The screens, the same day: `$env:PW_DIR=...; $env:CHROME=...; node live-test\scripts\fe_usability.mjs` signs in to
the CRM (manager, then salesperson) and the CMS (MD) like a person, with the emailed code from the staff member's own
mailbox, opens every page and writes a screenshot, the browser errors and every failed `/v1` call per page to
`live-test\results\fe_usability\` (the frontends run with `npm run dev` from their own repos: CRM :3100, CMS :3300,
website :3000). Nothing is clicked that changes data.
