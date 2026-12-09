# Go-live checklist: Arifa Pack on arifapack.com

One ordered list from "nothing bought" to "live". Decisions behind it (18 Nov): free plan first (paid per
service later), USA dedicated server accepted, domain **arifapack.com**, Telnyx + UAE number ready, Gemini 3.8
Flash as the Claude standby, MD and admin created at launch (the admin adds everyone else). Technical detail:
`docs/DEPLOYMENT.md` and `infra/server/README.md`. Tick each line; nothing later works without the line above.

## What blocks go-live, and what can follow (OPEN_QUESTIONS #136, decided 3 Dec from the business flow)

**Blocks go-live:** everything a buyer meets from the first message to WON, on the channels Arifa starts with.

| # | Item | Why it blocks |
|---|---|---|
| 1 | The server, DNS, backups (WAL-G to R2, one restore test) and monitoring (SigNoz with the two silence alerts of #141, UptimeRobot, Healthchecks) | nothing runs or is safe without them; a silent monitor hid 13 days of missing logs |
| 2 | The buyer channels Arifa starts with: the **Telegram** bot (#127: Telegram first), the **website** chat and enquiry form, **e-mail** (SES through Stalwart, SPF / DKIM / DMARC) | the enquiry, the quote and the follow-ups travel on them |
| 3 | Company details on the letterhead (TRN, phone, e-mail, team mobile, bank) | production refuses to issue a quote with a placeholder (CRM-18) |
| 4 | The catalogue: website import, ERP import, **every for-sale item priced** (`GET /v1/products/unpriced` empty, #126), the approved facts and specs for the AI (#87, #88) | an unpriced item cannot be quoted automatically; the AI answers only from approved facts |
| 5 | Staff logins with the authenticator (MFA) for every approver | approvals, payments and prices refuse an e-mail-code login |
| 6 | The live flow on the server (section F): enquiry → Requirement Summary → quote (Approval 1) → negotiation in range and below the minimum → acceptance → final quote (Approval 2) → payment → WON; the staff final quote (#138); stops per channel (#147); a deletion request (#132); a price change re-sending a quote (#131); the READY_TO_CLOSE reminder (#128) | each step is the business flow itself |
| 7 | Arifa's written approval of the SRS changes (#119), including those of 3 Dec: a stop counts only where it is said (#147), list-price quotes without an end date (#129-#131), deletion of a buyer's data (#132) | the SRS is the contract |
| 8 | The retired switches deleted by a CRM revision (#142) and the AI spend cap and Claude key set; the Gemini standby answering | no switch on the Settings screen that does nothing; the AI must have its standby |

**After go-live** (in this order): WhatsApp Business (Meta account and template approval; then the template cost, #127, and staff WhatsApp alerts; until then staff are alerted by e-mail and in the CRM); browser notifications (VAPID key, CRM-20) in the first week; calls (Telnyx: click-to-call, approval escalation calls); website voice (LiveKit and the speech server); the minimum-price monitoring report (#9); host metrics in a second collector (#141 b); the open questions #144 (e-mail MX check) and #145 (e-mails filed as junk); the v2 features (scraping, delivery cost, news digest).

## A. Accounts to get (owner: you / Arifa)

| # | Account | What exactly | Goes into |
|---|---|---|---|
| A1 | **Server** | Namecheap dedicated server (v2 §5: Xeon E-2236, 64 GB, 2 x 960 GB RAID 1), Ubuntu 24.04, reverse DNS = `mail.arifapack.com` | SSH for Kairox |
| A2 | **Cloudflare** | arifapack.com on Cloudflare; an R2 bucket (location hint `weur` or `apac`) + R2 access key; a separate backup bucket with bucket lock, its push token(s) and a delete-only-for-retention token; origin certificate; Authenticated Origin Pulls on | `KX_STORAGE__*`, DNS; backup keys (`infra/server/README.md` §7) |
| A3 | **Claude API** (Anthropic) | Account in Arifa's name, prepaid credit, monthly spend cap | `KX_APP_ANTHROPIC_API_KEY` |
| A4 | **Gemini** (Google AI, **paid**) | Billing on (the free tier allows 20 requests a day) | `KX_APP_GEMINI_API_KEY` |
| A5 | **WhatsApp** (Meta) | Business verification, a number per region, a System User token; submit the templates in section D | `KX_AUTO_WHATSAPP__*` |
| A6 | **Amazon SES** | Domain identity arifapack.com + Easy DKIM, **production access**, SMTP credentials, email feedback forwarding on | `KX_SES_SMTP_PASSWORD`, `AWS_*` |
| A7 | **Telnyx** (ready) | TeXML application, the UAE caller-ID number, API key, account SID, webhook public key | `KX_AUTO_TELNYX__*` |
| A8 | **Turnstile** (Cloudflare) | Site key for the website, secret for the API | `KX_APP_TURNSTILE_SECRET_KEY` |
| A9 | **UptimeRobot** (free) | Account for outside checks | — |
| A11 | **Media address** (Cloudflare) | a custom domain on the R2 media bucket, e.g. `media.arifapack.com` (OPEN_QUESTIONS #84) | `KX_APP_MEDIA_PUBLIC_URL` |
| A12 | **Website hand-off** (Rizwan) | the website's address and a revalidate secret shared with it; FRONTEND_GUIDE steps 1–8 done (text box, site actions, streaming, enquiry desk, contact card, CMS content); since 1 Dec also the nudge timers (§5, #86), the product pages `/products/<id>` (#90) and the five missing section ids (#82) | `KX_APP_WEBSITE_URL`, `KX_APP_WEBSITE_REVALIDATE_SECRET`, `KX_APP_CORS_PUBLIC_ORIGINS` |
| A13 | **Telegram** (free; 1 Dec, OPEN_QUESTIONS #116, #120) | create the Arifa Pack bot with @BotFather (bot name, username, photo, about text); give Kairox the bot token; then, with the env set, run `kx telegram set-webhook` (it points Telegram at `https://api.arifapack.com/webhooks/telegram` with the secret token, message updates only) and `kx telegram info` (the bot's name, the webhook and its last delivery error). No templates: the WhatsApp templates' wording is sent as plain text (#139). Built 2 Dec (WP-D16) | `KX_AUTO_TELEGRAM__BOT_TOKEN`, `KX_AUTO_TELEGRAM__WEBHOOK_SECRET`, `KX_AUTO_TELEGRAM__BOT_USERNAME` |
| A10 | **Arifa** | VAT **TRN** (15 digits), bank details for quotes (account name, bank, IBAN, SWIFT), the sales team's mobile number printed on quotes (#125), logo (PNG / JPEG, < 200 KB), MD and admin names / emails / mobiles | CRM screens (section E) |

## B. DNS records (Cloudflare)

| Name | Type | Value | Proxy |
|---|---|---|---|
| `api` | A | server IP | proxied |
| `crm`, `cms`, `www` / apex | as the frontend hosting says (Vercel or the self-hosted `web` / `crm-web`) | | proxied |
| `voice` | A | server IP | **proxied** (signalling WebSocket through Cloudflare; media goes to the server IP directly, `infra/server/README.md` §4) |
| `mail` | A | server IP | DNS only |
| `@` | MX 10 | `mail.arifapack.com` | — |
| `@` | TXT (SPF) | `v=spf1 include:amazonses.com mx -all` | — |
| `<selector>._domainkey` | TXT | Stalwart's DKIM records (RSA and Ed25519, shown after its wizard) | — |
| SES Easy DKIM | 3 x CNAME | from the SES console | — |
| `_dmarc` | TXT | `v=DMARC1; p=quarantine; rua=mailto:dmarc@arifapack.com` | — |

## C. Server deploy (Kairox; `docs/DEPLOYMENT.md` "First deploy")

1. Harden SSH, install Coolify with its dashboard (8000) and realtime (6001 / 6002) bound to 127.0.0.1, its proxy
   on 127.0.0.1:8080 / 8443 with the Traefik dashboard port removed and joined to `kx-proxy` at 10.200.0.2; create
   the `kx-data`, `kx-ai`, `kx-obs`, `kx-mail`, `kx-proxy` networks; ufw + the `DOCKER-USER` backstop; the CrowdSec
   firewall bouncer on `INPUT` and `DOCKER-USER` (`infra/server/README.md` §2, steps 2-7).
   Secrets in `/opt/kx/secrets/` (root, 0700; files 0600), never in the checkout: `git status` on the server shows
   no `env/*.env` or `userlist.txt`.
2. `compose.data.yml` (with `WALG_LIBSODIUM_KEY`, key also stored offline; the superuser password in the file
   `/opt/kx/secrets/postgres_password`, M8) -> `infra/server/postgres/db_bootstrap.sh`
   (prefix `pack_`); confirm WAL-G pushes to R2 and that the objects are encrypted (a downloaded WAL file does not
   decompress with `zstd -t`); from another container on `kx-data`, `psql -h postgres -U postgres` is refused.
   R2: bucket lock on `backups/` (7 days postgres, 14 days volumes); separate push and delete tokens
   (`infra/server/README.md` §7).
3. `compose.ai.yml`, `compose.voice.yml`, `compose.edge.yml`, `compose.obs.yml`.
4. **SigNoz**: v0.129.0 compose **with** `infra/server/signoz/compose.signoz-overrides.yml`; create the SigNoz
   admin straight away (else it accepts no data); add the alert rules (`infra/server/README.md` §5). WP-G14 (9 Dec):
   logs retention **30 days** (Settings → General), traces 30; named accounts only (Admin: Arifa IT, Hamthan;
   Viewer: others); the five saved views and the `job.failed_final` / `api.unhandled` / `turn.handover` /
   `logging.debug_window_unreadable` alerts of §5; check one log line shows `[secret]` for a test token and that
   `kx log debug --status` answers. Phoenix: retention 60 days (`PHOENIX_RETENTION_DAYS`), named accounts.
5. **Stalwart v1.1.1** (`compose.mail.yml`): web wizard (hostname `mail.arifapack.com`, DKIM on, logging Console,
   DNS manual), account `sales@arifapack.com`, relay route `ses` + outbound strategy (steps in the file), raise the
   25-per-hour throttle; Stalwart's own authentication-failure ban on (CrowdSec has no Stalwart parser yet). Then
   delete `KX_STALWART_RECOVERY_ADMIN` from the **mail** resource in Coolify (it and `KX_SES_SMTP_PASSWORD` are
   never in `pack.env`, M13), redeploy it, and check `docker inspect <stalwart> --format '{{.Config.Env}}'` shows
   `STALWART_RECOVERY_ADMIN=` empty and `docker inspect <api>` shows neither variable.
6. App env from `infra/server/stacks/env/pack.env.example` into `/opt/kx/secrets/pack.env` (the CMS is the
   app's own package, D54: no separate CMS env file since WP-D16), Coolify variables `REDIS_PASSWORD` (same value as in the redis URLs) and the rest marked
   encrypted; deploy `compose.app.yml` (migrate runs first). Every app container runs with `KX_ENV=production`.
   **Web Push keys** (1 Dec, OPEN_QUESTIONS #2, #121): Kairox generates the VAPID key pair (no vendor account)
   and sets it in `pack.env`; the private key only on the server. Env names set with WP-D9 (browser
   notifications are not built yet).
7. **`kx first-run --md-email … --md-name … --admin-email … --admin-name …`** in the api terminal: checks the
   databases are migrated, creates the MD and the admin (prints each one-time password once), shows the platform
   matrix and what is still missing.
8. UptimeRobot monitors: `https://api.arifapack.com/healthz` and `/healthz/beat` (2 minutes), plus a heartbeat
   monitor for the nightly volume backup (`KX_BACKUP_HEARTBEAT_URL`); run `volumes-to-r2.sh` once by hand and
   check it names the Stalwart volumes Coolify created (`docker volume ls`) and the heartbeat arrives.
9. **Exposure check, recorded here** (`infra/server/README.md` §2 step 8): `ss -lntup` on the server (public
   listeners only 22, 25, 80, 443, 7881, 3478/udp, 50000-50100/udp; 8000, 6001, 6002, 8080, 8443, 8081, 3301, 4317,
   4318, 6006, 9443 on 127.0.0.1 only) and, from an outside machine, `nmap -Pn -p- <ip>` +
   `sudo nmap -Pn -sU -p 3478,50000-50100 <ip>` (open: 25, 7881, the UDP media ports; everything else filtered).
   `iptables -L DOCKER-USER -n -v` shows the backstop rules. Each `kx-*` network holds only its members
   (`docker network inspect`). Date + result: ______________________
10. Isolation spot checks: Redis refuses a connection without its password (`NOAUTH`); Phoenix UI asks for a login
    (default admin password changed) and traces still arrive with the API key in `KX_APP_AI_TRACE_HEADERS`;
    SafeLine console only on 127.0.0.1:9443; Cloudflare Authenticated Origin Pulls on.
11. **Live-test infra review, MEDIUM items (18 Nov)**, each checked on the server (`infra/server/README.md`):
    - [ ] M1/M2 release pipeline: Cloudflare Tunnel + Access in front of Coolify's API only (§2 step 9: without
      the Access headers 403, the dashboard path 404); Coolify token *write + deploy*; `KX_APP_IMAGE`
      set as `…:<tag>@sha256:…` on the app resource; one tag released to staging end to end (the
      workflow waits for the deployment and `/healthz`).
    - [ ] M3 GitHub: `production` environment with required reviewers and a `v*`-tags-only deployment rule;
      `staging` tags only; Dependabot enabled; workflow default permissions *read* (`docs/DEPLOYMENT.md`).
    - [ ] M4 `docker stats --no-stream`: every container shows its own limit, not the host total.
    - [ ] M5 deploys are not zero-downtime: release outside sales hours; a voice call held across a deploy ends
      only after `KX_VOICE_STOP_GRACE` (300 s).
    - [ ] M6 `db_bootstrap.sh` run twice in a row: the app still logs in through PgBouncer.
    - [ ] M7 CrowdSec: `cscli metrics show acquisition` lists the Stalwart container (docker), SafeLine and
      auth.log; `cscli postoverflows list` has `crowdsecurity/cdn-whitelist`; the firewall bouncer config has
      `scenarios_containing`; the Cloudflare bouncer runs from its config file; a SafeLine log line shows the real
      client IP, not a Cloudflare one.
    - [ ] M8/M9 `docker inspect` of postgres: no `POSTGRES_PASSWORD`, no `PGDATA` override; the volume is
      mounted at `/var/lib/postgresql` and `SHOW data_directory` = `/var/lib/postgresql/18/docker`.
    - [ ] M10 `pg-health-check.sh` in root's cron; its Healthchecks.io check is green; a test `/fail` reached the
      alert email; SigNoz disk alert (> 80 %) added. **RPO ≈ 5 min, RTO ≈ new server + ≈ 1 h restore, agreed by
      Arifa: name + date ______________________**
    - [ ] M11 the postgres image was built from the pinned digest with the WAL-G checksum (build log shows
      `/tmp/walg.tar.gz: OK`).
    - [ ] M14 `volumes-to-r2.sh` run by hand stops and restarts Stalwart (mail back within a minute);
      `volumes-restore-test.sh` passes once by hand and is in cron with its heartbeat.
    - [ ] M15 `docker inspect -f '{{.HostConfig.CapDrop}} {{.HostConfig.SecurityOpt}}'` on each container shows
      `[ALL]` (except cms / web) and `no-new-privileges`; the SigNoz collector has no `/var/run/docker.sock` mount
      and container metrics still arrive.
    - [ ] M16 the Monday `image-scan` workflow ran green (or its findings are being fixed).

## D. WhatsApp templates to submit to Meta (EN; AR for the buyer ones)

Buyer: `requirement_summary` (document header), `followup_1`, `followup_2`, `followup_3`, `reorder_reminder`,
`staff_reopen` (the 24-hour re-open), `thank_you`, `order_update`.
New on 1 Dec (OPEN_QUESTIONS #36; the code sends them after WP-D1 / WP-D3 / WP-D4): `followup_4` and
`followup_5` (days 17 and 24, #32), `quote_expiry_reminder` and `quote_expired` (#100), `takeover_holding` (the
12-hour holding line on a taken-over channel, #113).
Staff: `approval_request`, `approval_reminder`, `approval_escalation`, `change_request`, `negotiation_paused` (from WP-D4 a below-minimum request no longer pauses the AI: rename it then, #113),
`staff_notice`, `final_quote_alert`.
Record each in the CRM (Settings > WhatsApp templates) and mark it approved when Meta approves. A later edit
creates a new version (`name_v2`) for Meta; the approved one keeps sending.
(3 Dec, WP-E7) The whole set can also be loaded at once from the file used for the Meta / SES submission:
`kx templates import <file.json>` (a list of channel, name, language, category, subject, body, variables and,
once Meta approved it, `"provider_status": "approved"`). Safe to run again; nothing is deleted.

## E. Data and settings in the CRM (Arifa staff, with Kairox on a call)

1. The MD signs in, enrols the authenticator app, creates the manager and salespeople (or the admin does).
1b. (3 Dec, #142) **Delete the switches no code reads** (`price_scraping`, `news_digest`,
   `indicative_price_range`, `ai_outbound_calls_uae`; hidden since WP-E15) with a CRM revision, so the
   Settings screen keeps only `ai_enabled`.
1a. (3 Dec, WP-E7) **The company's channels**, before any buyer can write: the WhatsApp sales number, the
   WhatsApp alerts number, the sales e-mail address (and the Telegram bot if used). On the server:
   `kx channels add --channel whatsapp --external-id <Meta phone_number_id> --name "Arifa Sales" --address
   +9716XXXXXXX --secret-ref env:KX_AUTO_WHATSAPP__ACCESS_TOKEN --default`, the same with `--purpose
   internal_alerts` for the alerts number, and `--channel email --address sales@... --secret-ref env:...` for
   the sales address (`--secret-ref` names where the token is kept, never the token itself). Or the admin, in
   Settings > Channels (`POST /v1/admin/channel-accounts`). `kx channels list` shows them. Without them, buyer
   WhatsApp messages are dropped.
2. **Company details**: TRN, phone, email, address, logo, bank details (the MD and manager get an alert for the
   bank change: expected). Production will not start until the TRN is set here or in company.yaml.
3. **Website content and products**: `kx content import-site` loads today's website into the CMS (once). Then
   `kx catalogue import-erp <export> --dry-run`, then without `--dry-run`: the ERP items become the variants of
   the website products (check the unlinked ones and link them: Catalogue > Products > website link). Then the
   **product workbook**: Catalogue > Product workbook > Download, fill price tiers, Upload, check the preview,
   Apply. Editors (role `content_editor`) review the content in the CMS and publish.
3a. **Approved facts for the AI** (OPEN_QUESTIONS #87, #88): certificates, capacity, machines, lead times and
   product specifications in the CMS (`certificates`, `faqs`, product `specs`); without them the AI answers
   "our team will confirm". (1 Dec) **Each product's approved `specs`** are filled in (material, capacity,
   dimensions, thickness, colours, lid options, pieces per carton): after WP-D13 the AI states only these, and
   the spec guard replaces anything else with "Our team will confirm.".
3b. (1 Dec) **Product pages** (OPEN_QUESTIONS #90): in the CMS `site` document switch `product_pages` **on**
   once the site renders `/products/<id>`; the AI then opens the full product page (after WP-D14; today it
   always opens the quick view).
3c. (1 Dec) **ERP links to confirm** (OPEN_QUESTIONS #110): Arifa confirms the three interim links (plain
   `8389` → 8389 R; `83120 L` → 831120, AC-24; `8389 LID` → 8389 R only); the admin or manager changes any
   that is wrong (Catalogue > Products > website link), and the warning goes away.
4. **Message texts**: Settings > Message texts > "Translate all missing"; the reviewer checks Arabic and the
   other languages there (start from `docs/translations/Translation review 18 Nov.xlsx`).
5. Business settings: alert hours, quote validity, spend caps (defaults kept), FX rates for every currency in the
   country → currency list (#6: a buyer's country sets the quote currency); the 12-hour takeover fallback
   (`takeover.ai_fallback_hours = 12`, counted in working hours, #113, after WP-D4); retention set to keep: nothing deleted or anonymised,
   no audio stored, WhatsApp voice notes transcribed (#73, #106, after WP-D15).
6. (1 Dec) **Browser notifications** (OPEN_QUESTIONS #2, #121): each staff member opens the CRM once in each
   browser they use (desktop and mobile) and allows notifications (after WP-D9).
7. (1 Dec) **Arifa's written approval of the 1 Dec SRS changes** (OPEN_QUESTIONS #119): every line marked
   *(updated 1 Dec)* / **⚠ Arifa must approve** in the SRS, plus the nudge texts (EN/AR), the reworded "open to
   discuss" lines, the holding lines and the day-17 and day-24 follow-up texts, and a stop limited to one
   channel (#118). Arifa also answers #110 (the three ERP links) and #122 (do the below-minimum alert minutes
   count working hours only?). Name + date
   ______________________

## F. Tests before go-live (each one live, on the server)

| Test | How | Pass |
|---|---|---|
| AI answers | `kx evals --vendor claude` | 17/17 |
| Gemini standby | `kx evals --vendor gemini` (paid key) | 17/17, then set `KX_PLATFORM__LLM_STANDBY=gemini` |
| WhatsApp | message the number; the AI replies; a quote goes out after approval | delivered, read status back |
| Email | a quote by email; a reply comes back into the deal | received, threaded, DKIM pass |
| Calls | `click-to-call` to a du and an e& mobile; an approval-alert call | both connect |
| Voice (website) | a browser call in English and Arabic, from a network outside the office (signalling through Cloudflare, media direct); one call held 5+ minutes | agent answers within 2 s; no drop |
| Workbook | download -> change one price -> upload -> apply | new price on the next quote |
| Website assistant | `live-test/scripts/website_live_api.py` against the server, then the six browser turns of `website_live_browser.mjs` on the real site | page moves in < 0.2 s (streamed), no price, no invented fact, Arabic answered in Arabic |
| CMS publish | edit a product, publish | the website shows it within a minute; the AI uses the new name |
| Enquiry desk | send the Contact page form | a `web_form` deal with its salesperson and the English note |
| Follow-ups (1 Dec, #97, after WP-D1) | send a quote to a test buyer who does not answer; list the deal's jobs in the automation database | five follow-ups scheduled (days 2, 5, 10, 17, 24), each under its own key; none cancels another |
| Below-minimum ladder (1 Dec, #101, after WP-D4) | as a test buyer, keep asking below the minimum | buyer gets a holding line and a follow-up question; 0 min: salesperson and manager notified (CRM, browser, WhatsApp); 30 min: reminder to the salesperson only, on their preferred channel (WhatsApp or email); 60 min: alert call to the salesperson; 120 min: manager alert and call (working hours, to confirm with Arifa, OPEN_QUESTIONS #122) |
| Telegram (1 Dec, #116; built 2 Dec, WP-D16) | message the Arifa Pack bot; the AI replies; a quote goes out after approval | reply in the bot chat, the deal in the CRM; a webhook call without the secret token is refused |
| Stops per channel (3 Dec, #147, WP-E19) | "STOP" on Telegram (and WhatsApp once live); the unsubscribe link in a quote e-mail; "stop" in the website chat; "don't call me" written on Telegram | Telegram stops Telegram only, with one "unsubscribed … on this channel" confirmation; the link stops e-mail only; the website chat carries on and nothing is stopped; the AI tells the buyer to say it on a call |
| Buyer reply (1 Dec, #98, after WP-D2) | a test buyer replies to a quote; once with a change that leads to a new quote, once staying with the same quote and then going quiet | the pending follow-ups are cancelled at the reply; new quote: its own 2/5/10/17/24; same quote: one fresh 2/5/10/17/24 from the reply, and nothing after it ends (only the salesperson restarts) |
| Follow-up stops (1 Dec, #98, #113, after WP-D2, WP-D4) | pause follow-ups on a deal; open a below-minimum request; take a channel over; reach READY_TO_CLOSE | no follow-up goes out in any of them; resume (salesperson, manager or MD) restarts them, except after READY_TO_CLOSE |
| Quote expiry (3 Dec, #129-#131, WP-E18) | send a list-price quote; change that product's price (up) in the CRM; send a negotiated quote and wait 7 days | the list-price quote shows no end date; the price change expires it at once and drafts the re-quote for approval (the manager's one click sends it); the negotiated one expires after 7 days and the salesperson is told |
| Never silent (1 Dec, #113, after WP-D4) | take a buyer's WhatsApp over (or pause the AI there) and let the buyer write; wait 12 working hours with no staff reply; write on the website meanwhile; try to take the website chat over | WhatsApp quiet for 12 working hours, then one holding line with a follow-up question (no price); the website keeps answering and cannot be taken over; after an opt-out nothing on any channel |
| Special price decision (1 Dec, #101, #14, #123, after WP-D4) | the manager approves one below-minimum request and declines another; a salesperson declines a change request | approved: revised quote through Approval 1, then the AI pitches it; declined: the salesperson tells the buyer, and the AI never says "rejected"; a salesperson cannot decline a special price; the declined change request is told by the AI with the reason, and it keeps the buyer interested |
| Model numbers (1 Dec, #117, after WP-D13) | ask "do you make aluminium food containers like the AC-8325?" | an answer that names the AC-8325; no guard block, no pause |
| Converted quote (1 Dec, #6, #8, #114, after WP-D10) | a buyer in Saudi Arabia asks for 50,000 pcs | the quote in SAR: each line = unit price x quantity, the lines add up, the AED amount once for reference; pieces with cartons and the carton price; the date, "prices valid on that date" and the team's mobile number (#125) |
| No payment talk (1 Dec, #7, after WP-D7) | ask the AI about the advance and payment terms; read the quote PDF | a holding line ("the salesperson will go through the payment details"), the salesperson alerted; no advance or payment sentence in the quote or the messages |
| Stop words (1 Dec, #42, after WP-D11) | "STOP" and "إيقاف" on WhatsApp; a Hindi or Tamil stop | the first two stop at once by the word list; the other languages are recognised by the AI |
| Deletion request (2 Dec, #124, after WP-D11) | as a known test buyer write "please delete my information and don't contact me again" | every channel stops at once; the manager is alerted; after "Delete this buyer's data" the contact's data is gone and a new message to that number or email is refused |
| Stock words (1 Dec, #91, after WP-D12) | ask for more than the free stock of an item | "made to order" (or the same item in another brand, named on the quote line); never "limited" or a quantity |
| Nudges (1 Dec, #86, after WP-D14) | on the website: chat, then open a product; open it again later; start a voice call | one product nudge, only 90 s after the last message or reply; none the second time; none during the call |
| READY_TO_CLOSE reminder (3 Dec, #128, WP-E17) | leave a deal at READY_TO_CLOSE with no payment for 2 working days, then 4 | the salesperson's inbox shows "Waiting for payment" and a notice; at 4 days the manager is told; recording the payment closes it |
| Unpriced items (3 Dec, #126, WP-E16) | `GET /v1/products/unpriced`; then ask the AI for a quote of an item without a price | the list is empty before go-live; an unpriced item gives "Pricing needed" and a manager / MD warning |
| Monitoring | stop the worker 3 minutes; then the worker and Beat 16 minutes; then the collector 31 minutes (#141) | UptimeRobot `/healthz/beat` alert, SigNoz shows it; "kx-worker silent" fires then resolves; "kx logs silent" fires |
| Backup | restore test (`infra/server/runbooks/restore.md`) | data back |
| Switch-offs | each vendor off once (Fallback plan) | safe reply / hand-over, never silence |

## G. Go-live day

Switch the website's chat and voice on, announce the WhatsApp number, watch SigNoz and the inbox for the first
day, and keep Kairox on call. Revoke any test keys shared during setup.
