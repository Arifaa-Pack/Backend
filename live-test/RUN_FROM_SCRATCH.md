# Run the whole backend from scratch on this PC, then test it with Postman (3 Dec 2026)

For Hamthan (and any tester on a Windows PC with Docker Desktop). Every command is typed in **Windows PowerShell**,
one line at a time, in the order below. Nothing here changes the code.

You get your own copy of the code, your own database and your own containers (project name `kxuser`), separate from
the developer's working folder and test stack (`kxlive`). Both stacks use the same ports (API on 38000), so only one
of them runs at a time.

What runs: the API, the background workers, PostgreSQL, Redis, a mail server (Stalwart), MinIO (file storage),
Phoenix (AI trace viewer), the real AI models (Groq / Gemini through a small proxy) and stand-ins ("fakes") for
WhatsApp, Telnyx calls, SES and Telegram, so nothing reaches a real buyer.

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
| `git clone -b Hamthan_Dev https://github.com/Arifaa-Pack/Backend.git F:\kairox-user` | Downloads the backend (branch `Hamthan_Dev`) into its own folder on F:. |
| `cd F:\kairox-user` | Every later command runs from this folder. |
| `git pull` | Only if you cloned before: takes the newest code of `Hamthan_Dev` (then rebuild in step 2). |
| `Copy-Item "C:\Users\head user\Desktop\Hamthan\Clinets\client-4-aluminium-coil\kairox-platform-v1\kairox-platform\.env" .env` | Copies your settings file with the keys the stack needs: `GEMINI_API_KEY`, `GROQ_API_KEY` (AI replies), `KX_MAIL_USER`, `KX_MAIL_PASSWORD` (the Hostinger mailbox that sends real e-mail). Starting from `.env.example` instead works too; then add those four lines yourself. `.env` is never committed. |

## 2. Build and start

| Command | What it does |
|---|---|
| `docker build -t kxlive/app:local .` | Builds the backend image from the code: Python 3.14, every package, Chromium for quote PDFs. 5-15 minutes the first time. |
| `$dc = @('compose','-p','kxuser','-f','live-test/compose/live.yml','-f','live-test/compose/frontends.yml','--env-file','.env')` | Saves the long Docker Compose options in `$dc`, so the next commands stay short (`docker @dc ...`). Type it again in every new PowerShell window. |
| `docker @dc up -d` | Creates and starts the stack in the background: postgres, redis, minio, stalwart, fakes, llmproxy, phoenix, then `migrate` (creates every table once and stops), then api, worker, worker-ai, beat. |
| `docker @dc ps -a` | Shows each service. Expected: `migrate` "Exited (0)", the others "Up" / "healthy" (give it about a minute). |
| `curl.exe http://localhost:38000/healthz` | The API answers `{"status":"ok"}` when it is up. (Use `curl.exe`: plain `curl` in PowerShell is a different command.) |

## 3. Mail, so sign-in codes reach your inbox

| Command | What it does |
|---|---|
| `py live-test\scripts\stalwart_setup.py admin:live-test-admin` | Sets up the local mail server once: the `hamthan` mailbox the app sends from, and a route that delivers every outside address through Hostinger. Codes for a Gmail address then arrive in Gmail (check Spam the first time). |

## 4. Company data the platform needs

| Command | What it does |
|---|---|
| `Get-Content live-test\scripts\e2e_seed_channels.sql \| docker exec -i kxuser-postgres-1 psql -U postgres -d pack_automation` | Adds the company's channel accounts for this test stack in one step: the WhatsApp number of the stand-in, the alerts number, the sales e-mail address and the message templates. Without them, buyer WhatsApp messages are dropped. (A real install uses `kx channels add` and `kx templates import` instead, or `POST /v1/admin/channel-accounts`: `docs/GO_LIVE_CHECKLIST.md`.) |
| `docker exec kxuser-api-1 kx channels list` | Shows the channel accounts the platform now has (channel, purpose, address, status). Expected: the WhatsApp sales and alerts numbers and the sales e-mail. |
| `docker exec kxuser-api-1 kx content import-site` | Loads the current website into the CMS and CRM: the product catalogue, pages, chapters and Arabic text (from the copy inside the image). |

The ERP stock list and the prices are loaded through Postman in step 6, with a manager or MD login.

## 5. Your staff logins

Use real mailboxes you can open. One Gmail address with `+` names gives every role its own login, and all the codes
land in the same inbox. Do not use `@kairoxaitech.com` addresses here: the local mail server keeps those instead of
delivering them.

| Command | What it does |
|---|---|
| `docker exec kxuser-api-1 kx create-user --email yourname+md@gmail.com --name "Test MD" --role md` | Creates the Managing Director login and prints its **temporary password** once (copy it). |
| `docker exec kxuser-api-1 kx create-user --email yourname+manager@gmail.com --name "Test Manager" --role manager` | Sales manager (approves quotes and prices). |
| `docker exec kxuser-api-1 kx create-user --email yourname+sales@gmail.com --name "Test Sales" --role sales` | Salesperson. Add `--phone +9715XXXXXXXX` if you want click-to-call and WhatsApp alerts for this person. |
| `docker exec kxuser-api-1 kx create-user --email yourname+admin@gmail.com --name "Test Admin" --role admin` | Admin (users and settings; cannot approve quotes). |
| `docker exec kxuser-api-1 kx create-user --email yourname+editor@gmail.com --name "Test Editor" --role content_editor` | CMS editor (website content). |

## 6. Postman

1. **Import** (in a normal workspace, not a Local Mode one): `F:\kairox-user\docs\handoff\postman\Kairox.postman_collection.json`
   and `Kairox-local.postman_environment.json`. Select the environment "Kairox - local live-test stack" in the
   top-right drop-down.
2. **Fill the environment** (Environments -> "Kairox - local live-test stack", column "Current value"):

   | Variable | Value |
   |---|---|
   | `staff_email`, `staff_password` | one of the logins from step 5 and its temporary password |
   | `new_password` | the password you want instead (at least 12 characters) |
   | `turnstile_token` | `XXXX.DUMMY.TOKEN.XXXX` (the stack uses Cloudflare's always-pass test key) |
   | `wa_verify_token`, `telnyx_callback_secret` | the values of `KX_AUTO_WHATSAPP__VERIFY_TOKEN` and `KX_AUTO_TELNYX__CALLBACK_SECRET` in `live-test\compose\live.yml` (test values) |
   | `quote_sku` | the product code you price in step 4 below |
   | `run_destructive` | `yes`: requests that change data for good (price tiers, approvals, orders) refuse to run otherwise. Your stack is a test stack, so this is safe. |

3. **First sign-in** (folder `01 Staff sign-in and MFA`), once per login: **1** Login -> **2** Send the email sign-in
   code -> put the code from your inbox in `email_code` -> **3** Verify the email code -> **4** Change password ->
   **5** Enrol your authenticator app (open the QR code / secret in Google or Microsoft Authenticator on your phone)
   -> put the 6-digit code in `totp_code` -> **6** Confirm -> **7** Second step with the authenticator code -> **8** Who am I.
   Next time: 1 -> 7 -> 8. Approvals, prices and settings need this authenticator session; an e-mailed-code
   session gets 403 there, as designed.
4. **Load the data** signed in as the manager or MD (folder `04 Products, stock and price list`):
   - "Import the ERP stock list": Body -> binary -> select `F:\kairox-user\docs\arifa-actual-current-stock.xlsx`.
     Send it with `dry_run=true` (Params tab) to see what would change, then untick / set `dry_run=false` and send
     again to save it.
   - "List products" (saves `product_id`), then "Add a price tier": change the body to real numbers, for example
     `{"min_qty": "1000", "max_qty": null, "list_price": "0.38", "min_price": "0.33"}`. A product with a price
     becomes quotable. Put its code in `quote_sku`.
5. **Test**: folders 03 to 15, in order. Each request's description says who may call it and what answer to expect.
   The buyer side (WhatsApp, website chat) is in folders 09 and 10.
6. **New on 3 Dec** (change plan WP-E6 ... WP-E13), worth a close look:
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
| `docker @dc stop` | Stops your stack; the data stays. |
| `docker @dc start` | Starts it again as it was. |
| `git pull` then `docker build -t kxlive/app:local .` then `docker @dc up -d` | Takes the newest code: pull, rebuild the image, recreate the app containers (the database migrates itself). |
| `docker @dc down -v` | Deletes your stack **and its data** (database, mail, files), to start again from step 2. |

Other addresses while it runs: Phoenix (AI traces) http://localhost:36006, MinIO console http://localhost:39501
(user `kxlive`), how many messages each stand-in (WhatsApp, Telnyx, SES) received http://localhost:39000/_stats,
the Telegram stand-in's messages http://localhost:39000/_telegram.

## 8. The real Telegram test (3 Dec)

You are the **salesperson** (Postman, your `+sales` login); a colleague is the **buyer** on his own phone, writing
to the bot **@ArifaPackbot**. Everything runs on your stack: the real Telegram, the real Claude, the real e-mail.
Do steps 2 to 6.3 first (stack up, signed in as the salesperson with the authenticator).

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
| 7 | "STOP" | — | One message "You're unsubscribed from Arifa Pack messages on this channel…"; nothing more on Telegram. His e-mail (if given) still works: a stop counts only where it is said (#147). |
| 8 | In the website chat (http://localhost:3000), "stop" | — | The chat carries on; nothing is stopped from the website. |

**Switch back** to the stand-ins: `docker @dc up -d --force-recreate api worker worker-ai beat` (without the two
files). Then the outside e-mail test (#143): a quote to your colleague's Gmail address; his reply comes back into
the deal.
