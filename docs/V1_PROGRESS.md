# v1 flow progress (WP1–WP12 of docs/V1_CHANGE_PLAN.md)

Baseline before the work (5 Nov, commit 1d61062, Linux container with pgvector Postgres 18 + redis-server):
**309 passed**, `make lint` clean.

Environment note: on Windows the DB tests cannot run natively (psycopg's async pool needs a selector event
loop, and WeasyPrint needs GTK/Pango). The gate was run in a `python:3.14-slim-trixie` container with the
same system libraries as the production image, against a `pgvector/pgvector:pg18` container, like CI.

## 28-30 Dec. Hamthan's fix list (`fix.md`): whose chat it is, one summary and one yes, one request, the forms (#409-#438)

Hamthan tested the product live on 28 Dec and wrote down 47 problems and a new flow for the order summary (28). He
answered 20 questions the same evening and went home; every open point was then built the safe way and is listed in
OPEN_QUESTIONS part 1.13. The decisions are #409-#424, what the live chats added #425-#438. Branch `Debug_Logs`, one
commit per group; the CRM screens on `Hamthan_Fix` in `frontend/CRM`.

| What | fix.md | Commit |
|---|---|---|
| Whose chat it is: the Telegram link, a typed phone or email, one memory per buyer | 1-3, 25-27, 30, 47 | 98179db |
| One request per deal, one order, one summary with a clear yes | 4-16, 28, 29, 32, 34, 35, 37, 42 | 0e7e340 |
| The system moves the deal; one channel per buyer; the AI's notes hold no figures | 31, 45, 46 | 5e6e00a |
| The quotation forms show what is discussed and save what they show | 17-19, 33, 36, 38, 39, 44 | b64aea2, b824082, 5cacc15 |
| Real names only; a price is no quantity; what one unit holds | 21, 22, 40, 41, 43 | f63a0f5 |
| Five reviews of the finished code: about fifty weak points | all | 091ea41, 0853631, 52b9b7b, 69708dc, a6c7e2c |
| Live chats with the real AI, four rounds; three more reviews (40 points) | all | cda830d, 8df9523, 6e52a14, 28ce379, 80092d8 and the last one |
| The CRM screens | 1, 4, 5, 14, 17-20, 32, 33, 38, 39, 44 | CRM 8774e79, 4d7e418, 056edb4 |

- **Migrations:** crm_0053 to crm_0055, agents_0011, agents_0012. A rehearsal on a copy of the real data changed one
  row only (090's price wish became a price request).
- **Live check with the real AI** (Hamthan's yes: at most $5; about $4.6 used): a throwaway copy of `kxlocal` with a
  stand-in for Telegram's server and closed mailboxes. Four rounds, about fifty chats, every one read: Sophina, Eddie,
  a third visitor, Rizu, flow 28, several products, a price by hand, a declined and an expired one, Arabic and Chinese,
  payment and stop, three enquiries with a change of channel, a stranger with a saved e-mail, a deleted buyer. Then the
  CRM screens with that copy as their backend, and one enquiry with its quotation PDF on the real Telegram (only
  Hamthan's own account).
- **What the live chats found** and no unit test had: a buyer deleted in the CRM who writes again got no answer; the
  lid was saved over the container; a second message sent before our price had arrived lowered it at once; an Arabic
  buyer got an English quotation; a held reply waited up to a minute; "standard round" was refused as a choice, so
  the AI searched again in every message; every model call first asked the vendor without credit.
- **Tests, 30 Dec:** the whole suite in one process, as in CI: 3,552 passed, 5 skipped, 0 failed. By hand the test of
  the whole app with Redis (`test_whole_app_flow.py`, never in CI). ruff, mypy --strict (483 files) and import-linter
  (13 contracts) are clean; the CRM type-checks, lints and builds.
- **SRS:** updated with the eleventh one-time permission, 57 places marked *(updated 28 Dec)*.
- **Known and left:** Claude's account has no credit, so Gemini answers: about three times the price, and 10-15 s a
  reply instead of about 7. The fixed texts added here have no Hindi, Tamil, Chinese or Sinhala until "Translate all
  missing" is pressed once on the Message texts screen.

## 27 Dec. Hamthan's live-test list: Zara, the negotiation, alerts, Visitors, AED and USD only (#384-#407)

Hamthan tested the CRM and the AI on `kxlocal` and sent one long list. Twenty decisions followed the same day
(OPEN_QUESTIONS part 3, #384-#407; every row says what was built and where). **Not committed, not pushed.** The CRM
screens are on `Hamthan_Fix` in `frontend/CRM`; the CMS and the website did not change.

- **Migration:** crm_0052. **Env:** `KX_APP_REPLY_MERGE_SECONDS=4`; `KX_AUTO_CRM_URL` (empty: the first of
  `KX_APP_CORS_ORIGINS`).
- **Faults found on the way, all fixed:** Claude refused the schema that reads a price message, so every price reply
  came from the slow standby; 12 units were written as "12 pcs" in the quotation message; moving a deal to Qualified by
  hand crashed; "Answer" closed a price request without a quotation; amounts broke in the middle in the CRM's price
  table and on the phone.
- **Tests, 27 Dec:** all 121 database test files pass on throwaway PostgreSQL 17 databases (without the vector search
  tests and `test_app_smoke.py`, which need the Docker database), and every test without a database (about 1,830).
  ruff, mypy --strict (448 files) and import-linter are clean. The CRM type-checks, lints and builds, and its changed
  screens were looked at with sample data on a laptop and a phone size.
- **`make test` could not start** since 9de9f20: two packages had a `test_not_delivered_db.py`. The agents' file is
  now `test_not_delivered_agents_db.py`. `kx map` works without Redis again.
- **Live check with the real AI, 27 Dec** (Hamthan's yes; $0.57 of the $2 allowed). A throwaway copy of the product
  with its own databases, a stand-in for Telegram's server and closed test mailboxes; `kxlocal` was not touched.
  - Seen working: Zara and her tone; one counter, then the minimum; the alert below the minimum to the salesperson,
    the manager and the MD; the manager's special price told to the buyer; the terms read back, "yes", "Buyer agreed:
    finalize D-..."; the final PDF on Telegram and by email; an angry buyer; a staff answer in 4 seconds; "stop".
  - Reply times: website 3.6-7.2 s, Telegram 6.4-10.5 s with the 4 s wait (before the fixes up to 18.4 s and 20.3 s).
  - Found and fixed (#406, #408): a price question before the quotation; two cards for one missing price; the
    quotation for a buyer who opens the Telegram link late; the AI's own "is this your email?" counted as the contact
    check; a deal line saved by its item code said "a product"; deleted deals in the inbox and the dashboards.
- **SRS:** updated with the tenth one-time permission, lines marked *(updated 27 Dec)*.
- **Not checked yet:** the ten scenarios on `kxlocal` with this code, and Telegram on a real phone.

## 26-27 Dec. The Telegram link, the phone's country, delivery dates and revisions, the twelve loopholes (#363-#383)

Hamthan's four points and the twelve loopholes of the tester's two lists, all decided 26 Dec (OPEN_QUESTIONS part 3,
#363-#383; every row says what was built and where). Committed on `Debug_Logs`; the screens on `Hamthan_Fix` of the CRM
(372fb64) and the website (785c7c4). **Not pushed.**

| What | # | Commit |
|---|---|---|
| Units everywhere (next section) | 362 | fc878ee |
| Every phone that opens the Telegram link gets the enquiries; one matching detail recognises a buyer | 365, 366 | 78e38d3 |
| The price list's start date can be edited | 364 | 7a5a6a0 |
| The buyer's date on the quotation; one revision per confirmed change | 368 | c0c33cf |
| The phone's country picker; the whole number is checked | 369 | 31ada01 |
| Enquiries: corrected on the same deal, counted by the item's carton, empty ones hidden and closed | 367, 370, 372, 373 | 3069351 |
| The AI's side: several products at once, no repeated question, promises with a real card, reminders | 370-378 | 21ed344 |
| Only product numbers move the page at once | 379 | ca12c2f |
| The ten small chat fixes | 380 | e0daa78 |
| Priced items the website does not show | 381 | a319e56 |
| What the live check found | 368, 372, 375, 376 | 16890cf |
| Special prices and offers said per unit or per kg | 362, 363 | f150fb5 |
| What our team decided reaches the buyer, never our own staff | 382 | 9de9f20 |
| The review's 26 faults | 362-383 | 0ec36c2, 5d81ab2, 82d9571, 8ca51f4 |

- **Migrations:** crm_0047 to crm_0051, automation_0012.
- **Live check, 27 Dec (small).** The website chat with the real AI (Gemini) on a throwaway copy of the product with a
  closed test mailbox. It was not the `kxlocal` stack and had no Telegram or WhatsApp. 27 AI turns: products by
  number, pieces into units, foil in kg and rolls, cartons, a past date, a quotation with the buyer's date, a change
  read back and made into one revision, a question answered by the salesperson, a reminder, a returning buyer. It found
  the faults of 16890cf and the wrong addressee of #382; after the fix, the salesperson's answer was seen in the
  buyer's mailbox. AI cost: $0.65 by the backend's own counter. The longest answers took 20 to 26 seconds, and the
  limit is 25.
- **Review, 27 Dec.** Four reviewers (money, a deal's life, the AI, the screens) and four checkers read the whole
  change: 26 faults, all real, all fixed. The serious ones: a quantity typed in pieces on "New deal" was read as units;
  a revision could take the wrong quantity, price or currency; an offer made for 140 units was given for 100; a
  reminder could be dropped with nobody told; approving a revision closed the buyer's open question.
- **Tests, 27 Dec, on the last commit:** CRM 676; agents 714; automation 319 (4 skipped);
  spec, unit and scenario tests 801; database and integration 51 (1 skipped); CMS 37. ruff, mypy --strict (443
  files) and import-linter (13 kept) are clean. Both frontends type-check, lint and build. About 15 test files had
  fixed dates in early 2027, which #373 would have refused from February on: they are in 2099 now.
- **Not checked yet:** the SRS's ten scenarios on `kxlocal` with this code; the Telegram link and list on a real
  phone; the review's fixes with the real AI; the 8325 chat on the live website (its human check needs a person).
- **Open:** #383 for Hamthan to confirm; "units per carton" is empty for all 105 priced items, so a buyer who says
  cartons is asked once; 14 priced items have no website page; the SRS lines these decisions change wait for
  Hamthan's permission.
  The rules to confirm and the SRS lines are listed in OPEN_QUESTIONS part 1.12.
- **Found on the way, not changed** (none is new; each needs its own small fix):
  - the website enquiry form has no guard against a double send: without the human check (Turnstile) two quick
    clicks make two deals;
  - the WhatsApp webhook says "signature does not match" also when the server has no app secret at all
    (`kx/automation/webhooks/router.py`);
  - a Telegram message the buyer edits after sending is not read (`allowed_updates` is `message` only);
  - a staff member who writes to the customer address or the customer bot is taken for a new buyer;
  - there is no "send the quotation again" button after a buyer's address was corrected;
  - a WhatsApp template Meta has not approved yet marks the buyer's number as not reached.

## 26 Dec. Units everywhere: the price list, the deal, the quote and the negotiation count units (#362)

Hamthan: "a standard: all places use units instead of pieces" (SRS §10, #282, #151). Before, the price tiers were
per piece, the deal kept pieces, and the ladder multiplied up to a unit and divided back.

- **One rule, one place.** `kx/crm/pricing/units.py` (pure): pieces per unit from the item's "Pieces per unit"
  (`carton_qty`), quantities into whole units (rounded up, #362 Q4), prices from one unit to another, and the label
  "6 units (6,000 pcs)". Each price tier, quote line and deal line keeps its own `pieces_per_unit` (crm_0047), so a
  quote issued before 26 Dec keeps its pieces and nothing frozen is rewritten.
- **Migration crm_0047.** Existing tiers of pack items to whole units and prices per unit (list rounded to fils,
  minimum rounded up, never above the list); a tier narrower than one unit is dropped; open deals' piece
  quantities to whole units. Items of 1 piece a unit and kg packs are not touched.
- **CRM.** Pricing resolves the tier in the price list's unit and checks the MOQ in units; the quote line, the PDF
  ("6 units / (6,000 pcs)", "AED 320.00 / per unit of 1,000 pcs"), the approval summary, the change requests and the
  agreed-terms note in units; the ladder in fils per unit; the ERP cost screen per sale unit (`pieces_per_unit` added);
  the workbook and the price list import stamp the item's unit; the expiry check compares in the line's unit.
- **API for the screens.** `RequirementOut` (deal lines) and `PriceTierOut` gain `pieces_per_unit` (deal lines also
  `pieces`); `QuoteLineOut.priced_per_unit` and `pieces`; `ManualLineIn.pieces_per_unit` (left out = the item's
  units); `ErpCostOut.cost_per_unit` is per sale unit, with `pieces_per_unit`; tiers and MOQ in units. The hand-off
  note is in `docs/handoff/UNITS_STANDARD_26DEC.md`.
- **Found by rendering the quotation** (English and Arabic, in a browser): the PDF's "per unit of 500 pcs" passed
  an int to the `qty` filter, so every quote with a line in units failed to render. `fmt_qty` takes an int now, and
  `test_quote_document.py` renders such a line (English and Arabic).
- **AI.** The reading model says whether the buyer named a price per piece or per unit and pieces or units; the graph
  (never the model) turns them into the line's unit before the CRM judges them; offers and read-backs say "AED 52.65
  per unit of 500 pcs" and "140 units (70,000 pcs)".
- **Test data.** `data/build/build_data.py` prices pack items per unit with tiers of 1-9 and 10+ units (the 650 ml
  container AED 60.00 / 54.00 and 56.35 / 50.80); `data/crm/test-prices.xlsx` rebuilt; the live scenarios' figures
  per unit (`MIN_650` 50.80, the 140 x 500 final quote, the manual quote of 200 units at 82.50).
- **Checked:** ruff, ruff format, mypy --strict, import-linter (13 kept); the CRM, AI, automation, spec and unit
  tests pass. The database tests were run on 26 and 27 Dec, after the PC's restart, and pass (section above). The live
  scenarios of `live-test/scripts/live_scenarios.py` have not been run with units yet.
- **Decided since:** kg packs stay in kg and are priced per kg (#363). **Open:** Arifa to confirm per-unit pricing
  (part 1.10, #362).

## 24 Dec. First start on the cPanel server: the app's first email out, and four fixes (#361)

Hamthan ran C1-C5 and C8 as `kx` (no root): api, worker, worker-ai, beat, CRM and CMS screens up. The app's first
email went out through Stalwart and Exim (`delivery.delivered`, `250 OK`). On the way:

- **Logs (`infra/cpanel/overrides/*`).** The overrides sent every log to journald, but on this server only root
  may read the journal, so `kxs logs` showed nothing or refused to follow. Every override now writes a file per
  container (`json-file`, `max-size: 50m`), which `kx` reads. Tested on the mail and app stacks.
- **Stalwart banned the worker (`authFailure`).** `pack.env` still had `sales@arifa.parts.com` and five other wrong
  domains, and C4 had never finished, so the `sales` account did not exist. Fixed on the server (`sed`,
  `stalwart_unban.py` inside the api container, `stalwart_setup.py` from the PC). The guide's K6 now has a grep
  check, and C4 a table of these errors.
- **The relay to `mail.arifa.parts:465` was refused.** In a rootless container the server's public address is the
  container itself. The mail override maps `mail.arifa.parts` to `169.254.1.2` (`host.containers.internal`, tested
  from a container first); the name stays, so Exim's certificate matches.
- **C4 on the PC:** PowerShell, not Command Prompt; the server's admin password, not a PC copy (`401`).
- Every stack plus its override passes `docker compose config` (as in CI). Still open: inbound mail (DNS of
  `arifa.parts`), the website on `web.arifa.parts`, Stalwart's admin web page (1.1.1 is older than its web UI).
- **The website on `web.arifa.parts` waits for Arifa IT.** The container answers on 127.0.0.1:3000, but a `.htaccess`
  proxy (`[P]`) is refused on this server; the root block for IT is in the guide's Part 9 step 1, with the
  `pack.env` website settings (one `KX_APP_WEBSITE_URL`, the website in `KX_APP_CORS_PUBLIC_ORIGINS` only).
- **Phoenix up** (obs stack, through the `kx` tunnel to `127.0.0.1:6006`). The guide's Part 9 step 3 now has every
  step: the secrets, the tunnel with `-i kairox_kx`, the first sign-in, the system key in `KX_APP_AI_TRACE_HEADERS`.
- **SigNoz for the cPanel server (option A of 23 Dec), built, not yet started on the server.**
  `infra/cpanel/signoz/`: our changes to SigNoz v0.129.0's own compose for rootless Podman (UI on `127.0.0.1:3301`,
  the collector on `kx-obs` only with no host port, logs to files, no `nproc` limit, the login secret from
  `compose.env`) and a collector config without what rootless cannot do (no Docker socket, no container log files;
  the server's CPU, memory and disk from the collector's own `/proc` and `~/.kx-diskprobe`). `kxs dc signoz …` runs
  it; guide Part 9 step 4. Checked: the merged compose (`docker compose config`), shellcheck, and the collector
  starting with the config (it stops only at the missing ClickHouse). Not yet checked on the server itself.

## 23 Dec. Production on Arifa's cPanel server: rootless Podman as `kx`, Apache in front, Exim for mail, deploys over SSH (#361)

Hamthan's decision of 23 Dec: the production server is Arifa's cPanel server (162.0.220.29, AlmaLinux 9), as his
`DEDICATED SERVER SETUP.docx` planned. The repo now holds that set-up, and `docs/DEDICATED_SERVER_SETUP.md`
replaces the .docx (left unchanged): the root steps for Arifa IT, the `kx` steps, the first start, releases,
backups, everyday commands and the security limits.

- **`infra/cpanel/` (new).** One override per stack (`overrides/compose.<stack>.cpanel.yml`: ports on
  127.0.0.1, journald logs, `localhost/kairox/...` for the images built on the server, no `oom_score_adj`,
  Stalwart on 2525 / 18080, LiveKit on the host network). `kx-stack.sh`: up / stop in order, ps, logs, dc,
  images, peers (the address the api sees Apache on, for `forwarded_allow_ips`), and deploy (a pinned
  `ghcr.io/arifaa-pack/...@sha256:` image only, a lock, `compose.env` with its backup and
  `deploy-history.log`, a health wait). `kx-deploy-gate.sh`: the only command a GitHub deploy key may run.
  A systemd user unit, the `docker` shim for the backup scripts, the crontab and env examples.
- **Changed.** `compose.mail.yml`: the SES password is needed only with the SES relay. `pack.env.example`: the
  CMS CORS line is valid JSON again, the Telegram keys added. `release.yml`: a `v*` tag deploys over SSH after
  the `production` approval; the Coolify job is gone. `ci.yml`: each compose file is also checked with its cPanel
  override, shellcheck covers the new scripts. `.gitattributes`: LF for `infra/cpanel/`. The three frontends'
  `image.yml` (workflow only, `Hamthan_Fix`): a tag deploys that screen the same way. `DEPLOYMENT.md`,
  `GO_LIVE_CHECKLIST.md`, `infra/server/README.md`, CLAUDE.md and `docs/README.md` point to the guide.
- **Checked here (no server):** `docker compose config` of every base file with its override; shellcheck 0.12
  on the three scripts; the gate and `kx-stack.sh` against stubs (good commands pass; `; rm -rf ~`, no digest,
  a wrong service, another registry or owner, a newline are refused and logged); actionlint and zizmor on every
  workflow, no findings.
- **Not checked:** anything on the server (Podman, Apache's proxying and the SSE stream, the address uvicorn
  sees, Exim's route to Stalwart) and the Docker builds (Docker Desktop was down). Not committed yet: it builds
  on the uncommitted MinIO work of #360.

## 23 Dec. The files and the backups on the server's own MinIO; Cloudflare R2 commented out until before v2 (#360, WP-S1)

Hamthan's decision of 22-23 Dec: R2 is not used in v1. The app's files (CMS media, quote PDFs, inbound mail, chat
media, archives) and the backups (WAL-G, the Stalwart / Coolify tarballs) go to MinIO on the same dedicated server. R2
stays in every file as commented lines and returns before v2, when the server runs smoothly and Arifa's Cloudflare
account exists. DNS / proxy, Turnstile, the CrowdSec bouncer and the Coolify API tunnel stay on Cloudflare. Accepted:
a loss of the whole server loses its backups too; no off-server copy for now.

- **Image.** MinIO's community edition stopped publishing images (Oct 2025) and was archived (Feb 2026, no security
  fixes). The server and the local stack use Silo (`pgsty/silo:RELEASE.2026-12-16T00-00-00Z`), the maintained MinIO
  build with the same `MINIO_*` settings; `pgsty/mc` for the set-up.
- **Server.** `infra/server/stacks/compose.storage.yml`: on the new internal network `kx-files` (the app and postgres
  join it) and on `kx-proxy` (`files.<domain>`, where SafeLine lets through only `/<bucket>/cms/media/`); loopback 9000
  / 9001 for the host scripts and the console; every capability dropped. `infra/server/storage/setup.sh` (idempotent):
  the app bucket private except `cms/media/`; the backup bucket versioned with old versions and delete markers kept
  7 days (in place of R2's bucket lock); three keys: app, backup push (writes, never deletes), backup prune (host only).
  WAL-G (`compose.data.yml`) and the volume scripts (`backup/remotes.sh`; `volumes-to-r2.sh` is now
  `volumes-backup.sh`) use MinIO, with the R2 lines commented beside them. The disk check also watches
  `/srv/kx-storage`, where every backup now lives.
- **Code.** `KX_STORAGE__PUBLIC_ENDPOINT_URL`: a browser's upload URL is signed for the public address (a signature
  covers the host), while the containers use `minio:9000`; on a PC `http://localhost:9000`, so the hosts-file line
  for `minio` (FRONTEND_REQUESTS_19DEC) is no longer needed. `R2MediaStorage` is now `S3UploadStorage`. The CMS video
  cap is 95 MB (was 300): uploads pass Cloudflare's proxy, whose free plan refuses a body over 100 MB.
- **Checked on this PC** against Silo: each key's rights (the app key only its bucket; the push key cannot delete, an
  overwrite keeps the old version; the prune key deletes, never writes); a browser PUT with CORS from the CMS origin;
  anonymous read of `cms/media/` only (quotes, listing and writes 403). WAL-G from the server's Postgres image:
  `backup-push`, archiving (9 segments, 0 failed), `backup-list`, `backup-fetch` and `wal-fetch` with the push key;
  `delete retain FULL 1` with the push key deletes nothing **and still exits 0** (the refusal is inside the batch
  answer), with the prune key it deletes: the runbook says so. rclone crypt: upload, encrypted names, decrypt
  identical, push-key delete refused, prune-key delete done. shellcheck clean; the three compose files valid.
- **Live on kxlocal** (the volume copied first, `kxlocal_miniodata_bak_23dec`): `minio` on Silo opened the old
  Bitnami volume with its 149 files; `minio-setup` made only `cms/media/` public. From outside: the admin's sign-in,
  `POST /v1/cms/media/uploads` signed for `localhost:9000`, the PUT with CORS, confirm, the public URL served the same
  bytes; 95 MB + 1 refused (`cms_media_size`), 95 MB accepted; a quote PDF stored before the switch still streams
  through the CRM; anonymous reads outside `cms/media/` 403. ruff, mypy --strict (412 files), import-linter and the
  unit / spec / app tests pass.

## 22 Dec. Signing out always works, also after the screen was left idle (#359)

Found while fixing #358: `POST /v1/auth/logout` answered 401 "invalid or expired token" once the 15-minute access
token had expired, because the session check (`SessionGuard`) and the route both read the `Authorization` header
and refused it before anything was ended. The session stayed alive on the server (until its 12 h end) and the
browser kept the refresh cookie. A broken token, an already ended session and a deactivated account failed too.

* `session_guard.py`: the logout route is never refused; new `signing_out()`: the caller a **valid** access token
  names, else nobody (an expired, broken or missing token is ignored, never raises). The guard drops the cached
  state of a valid token's session, so the next call with it reads the database. `state()` lost its `cached`
  switch (only logout used it).
* `service.py` `logout(tokens, session_id, user_id)`: ends the session of each refresh token given, followed to
  the newest link of its chain (a browser still holding an older cookie after a lost refresh answer ends the live
  session), and the one a valid access token names (L1).
* `router.py` `logout`: always 204; reads the refresh token from the cookie or, for a client without cookies,
  the body `{"refresh_token": ...}`; logs `auth.signed_out` (`sessions_named_by`); clears the cookie. Guide
  (`crm_head.md` -> CRM_API.md, route text in OpenAPI / Postman): how the screens sign out. Postman "10. Logout"
  has No Auth and an empty body `{}` like refresh (`gen_tester_pack.py`): the cookie jar sends `kx_refresh`.
* Code review (22 Dec), fixed: a first version let an **expired** access token end its sign-in (any token found
  in a log could sign someone out until the 12 h end); now only the refresh token or a valid access token names
  a session. Also fixed for #358: a refused refresh clears the cookie, and a rotated token replayed after its
  sign-in's end is only "expired" (no longer ends the user's newer sign-ins). Left as they are: another API
  instance may still answer from its 10-second cache after a sign-out (the documented L1 bound); the guard's
  exact path match would need the prefix if the API ever ran under a `root_path` (it does not).

Tests (Linux runner): `test_auth_db.py` (`test_signing_out_always_works_and_ends_the_session`: an expired token
with the cookie, with the refresh token in the body, and alone (204, nothing ended); an older rotated token; a
broken token twice; a deactivated account signed out by its valid access token alone; new
`test_a_rotated_token_replayed_after_its_sign_in_ended_signs_nobody_out`), `test_sign_in_16dec_db.py`,
`test_stops_deletion_16dec_db.py`, `tests/unit/test_causes.py`, `test_security_fixes.py`: 61/61; ruff, format,
mypy --strict, lint-imports (13 kept) clean. Live on kxlocal (MD sign-in, rebuilt image): after 16 minutes idle,
`/me` 401 `token_expired`, logout 204 with the cookie cleared, refresh afterwards 401 (`session_revoked`); a lost
refresh answer (sign out with the older token and a broken access token): 204, cookie cleared, the newest token
refused "session expired" with its cookie cleared; after 16 minutes idle, sign out with only the expired access
token: 204 and nothing ended (the refresh token still worked), then with the cookie: 204, session ended
(`live-test/results/dev359b`).

## 22 Dec. Refresh: an old access token no longer blocks it; one refresh at a time; the cookie ends with the session (#358)

Found in Postman: `POST /v1/auth/refresh` answered 401 "invalid or expired token". The request carried the old
`Authorization: Bearer` header, and the session check (`SessionGuard`, on every CRM route) refused the expired
access token before the refresh ran. Hamthan's decisions (OPEN_QUESTIONS #358) and the build:

* `session_guard.py`: `/v1/auth/refresh` skips the bearer check (the refresh token alone proves who it is).
* `service.py`: a reused (already rotated) refresh token still ends every session of the user, and now says so:
  `SESSION_REUSED` ("you were signed out to keep your account safe: ... renewed twice ..."), cause
  `refresh_reused` (`kx.core.causes.FIXES`). No grace period (decided: more code, weaker theft check).
* `router.py` `token_out`: the cookie's `Max-Age` is the time the session has left (before: a further 12 h on
  every refresh); the route's docstring gives the rules (no header, no body in a browser, one at a time).
* `settings.py`: the 12 h comment says fixed from the sign-in (it said "sliding"; the code was already fixed).
* Guide (`crm_head.md` -> CRM_API.md, and the route text in OpenAPI / Postman): where the cookie comes from,
  refresh at any time within the 12 h (best a minute before expiry, and once after a 401), No Auth, one refresh
  at a time with Web Locks + BroadcastChannel across tabs (CRM screens, Nishath), what a 401 from refresh means.
  The five Postman collections already had No Auth on refresh.

Tests (Linux runner, `kx-verify-pg`): `test_auth_db.py`, `test_sign_in_16dec_db.py`, `tests/unit/test_causes.py`
46/46; `tests/unit/test_security_fixes.py`, `test_cms_author_preview.py`, `test_causes.py` 56/56; ruff, format,
mypy --strict clean.

## 22 Dec. Sign-in says what is wrong; nobody deactivates themselves (#357)

Found in Postman: an admin deactivated their own account and then got only vague answers ("your session has
ended", "session expired", "email or password is not correct"). Hamthan decided each refused sign-in names its
problem (OPEN_QUESTIONS #357).

- **Built (not committed):** `kx/crm/auth/service.py` (no account / wrong password / deactivated / deleted; the
  last two only after the right password; the refresh names them too), `session_guard.py` (the two account
  messages, also for a live access token), `users_router.py` (403 on deactivating your own account),
  `kx/core/causes.py` (`user_deleted`); DEBUGGING.md, CLAUDE.md example, errors.py docstring.
- **Tests:** new `test_each_refused_sign_in_says_what_is_wrong`; Linux runner, CRM package + root unit tests: 923
  of 925 pass; the 2 failures (`test_workbook_db.py`) come from an `FE-` product another test file leaves behind
  and pass alone (3/3), as do 2 assignment tests that failed only when `test_auth_db.py` ran first (29/29 in their
  normal order). ruff, mypy --strict and lint-imports (13 kept) clean.
- **Independent review (3 lenses, each finding checked by a skeptic): 2 code fixes.** (1) A wrong password on a
  deactivated / deleted account now counts exactly like one on a live account (`_failed`: the PC's lock-out, the
  account-wide lock, the audit); before, only the PC's, so after 50 tries a live account answered 429 and a
  switched-off one 401, which told them apart without the password. (2) An expired refresh token only hears
  "session expired" (the account's state is for a live token). Leftovers fixed: the tester guide §5.4 (rebuilt
  TESTER_HELPER.docx), the CRM hand-off head (`make handoff` regenerated), `live-test/scripts/sec_probes.py` (its
  enumeration probe now checks the decided answers), DEBUGGING.md, `causes.py` / `router.py` docstrings; #357
  replaces the sign-in part of #312. The frontend repos' copies of CRM_API.md (frontend/*/docs) are not touched.
- **Live (kxlocal, rebuilt image):** unknown email → "there is no account with this email address"; the
  deactivated account with a wrong password → "the password is not correct" (log `cause=user_inactive`). The
  right-password case needs the account's password (Hamthan checks it in Postman).

## 19 Dec, afternoon. Hamthan's answers 1-9: the frontend list and the screen fixes (#351-#355)

Hamthan answered the nine questions (OPEN_QUESTIONS #345, #347, #349 confirmed; #351-#355 new) and asked for the
backend list items that need no decision, the CMS packing field and rich text, and the screen fixes on
`Hamthan_Fix` in each frontend repo. Usability only: no flow, AI, tool, agent, guard or restriction changes.

- **Backend (`Debug_Logs`, pushed 2f93d54):** 87fa827 the decisions; 020aa0a BE-04 (a new authenticator waits
  beside the live one, crm_0046); c3e5f08 BE-10, BE-25; afce451 BE-03, 07, 08, 09, 20, 21, 24, 27, 29 (BE-21 / 24
  paged by `offset`, so the answers keep their shape); d1ae7bf the CMS: one packing field (cms_0004), checked rich
  text (`kx.cms._shared.richtext`), `x-format` / `x-admin`, bulk, order, search, one version, media usage / rename /
  deleted list, list thumbnails, editors and missing Arabic; 52ba495 hand-off regenerated; 2f93d54 the approver's
  agreement line per unit of N pieces, and the soft-delete test on its own product (BE-03).
- **Corrections:** BE-06 was refused by mistake in the first table: `POST /v1/products` exists (#205). BE-05 and
  BE-20 (1) were already done. `publish_at` (CMS) is not built yet.
- **Tests:** CMS 36/36 DB (new `test_cms_19dec_db.py`, 4), 44 non-DB; CRM 544 with one failure, fixed (the
  soft-delete test used the seed product, now refused by BE-03), then 43/43 on the touched files; root 714/714
  (tests/db, unit, spec); ruff, mypy --strict and lint-imports (13 kept) clean.
- **Live stack:** image rebuilt, migrations crm_0046 and cms_0004 run (backup first: 235 of 261 product versions
  moved `qty` into `specs.pieces_per_carton`, none left). The two CMS "backend errors" re-run from outside: the
  preview link answers 200; the upload start 201, the file 200, confirm, rename and delete 200. The upload only
  fails in a PC browser because the signed address names `minio:9000` (a hosts-file line fixes it; R2 on the server).
- **Screens (`Hamthan_Fix`, pushed):** CRM 6a19510 (walk-through 2.1-3.6, 3.9, BE-31, then the hydration
  follow-up, the refusal as a sentence and the quote table's two-line cells; build, tsc, eslint pass), CMS 9f93449
  (b509304 rich-text editor, x-format / x-admin, bulk, order, search, versions, media, sign-in tip; 26ae99e
  thumbnail fallback and "ERP import"; then Nishath's later 3896887 merged in: her new Overview kept, the search
  added above it), Website 8990872 (rich text drawn as React elements, packing from `specs.pieces_per_carton`).
  What changed, item by item: `docs/handoff/improvment_frontend.md` section 0 (images `*_fixed.png`).
- **Walk-through after the fixes** (`live-test/results/fe_usability_fixed/`): 50 pages, 0 console errors and 0
  failed calls except the two expected ones (the salesperson's 403 `not_assigned` on another's deal, the script's
  404 for a CMS collection that does not exist). The hydration errors the first fix caused on four CRM pages
  (the `<Suspense>` of 2.1) were found and fixed (`HydrationSafeSession`, the page-title slot).
- **Clean-up:** the test salesperson `kx.sales19` was soft-deleted on the local stack after testing (#349);
  restore it from Deleted items before a salesperson walk-through. Its 9 local test deals are unchanged.
- **AI spend:** none this afternoon (no live AI scenario). Total for 19 Dec: Gemini USD 1.62, Claude USD 0.

## 19 Dec. J1-J8 (Hamthan's live test of 18 Dec)

Built in one session on `Debug_Logs` (plan: `docs/V1_CHANGE_PLAN.md` "19 Dec chat-flow plan"; decisions
OPEN_QUESTIONS #337-#344). Each J ran its narrow tests, then the Linux runner per package, mypy --strict,
lint-imports (13 kept) and ruff.

- J1-J4: see the plan's table; 524 CRM, 465 agent DB tests green at J4.
- J5 (e966703): 526 CRM (3 new), 469 agent, 92 root DB / scenario tests green; 1,283 non-DB.
- J6 (2044a2c): 5 new agent tests (target total, no invented quantity, ex-works wording, waiting line);
  1,288 non-DB green.
- J7 (70cfdb9): the CRM run after the note change is recorded in the J7 commit. J8 (e8dec82): the SRS's 19 Dec
  lines, OPEN_QUESTIONS #337-#344, the plan, the hand-off notes.

## 19 Dec. The final live test (#344): the whole product three times, every channel

Scheduled while Hamthan was away (06:14 IST); decisions taken alone are in OPEN_QUESTIONS #345-#350 for him to
confirm. Report: `live-test/FINAL_TEST_19DEC.md`; summary: `docs/AI_TESTED_REPORT.md` section 8a; scripts:
RUN_FROM_SCRATCH section 10a.

- **Runs:** 06:29-07:11 IST on `kxlocal`, Gemini only. Ten scenarios: e-mail (a test buyer at Hostinger, the IMAP
  bridge restored from f004ea7^ as a test-only helper, in a new `import` mode, #345), Telegram (the real webhook,
  simulated chats) and the website chat. **10/10 pass**, four of them after a fix and a re-run (first attempts kept
  under `first_attempt/`), two after re-checking a script mistake from the recorded data.
- **Bugs fixed** (each with its test; image rebuilt; scenario run again): 3ea27c0 the quote line printed the CRM's
  own keys (#346); 3ae500d the second of two orders in one chat stayed NEW (#347); e6b5cde the refusal text for a NEW
  deal without a salesperson (#348); bb697e5 a stop after the quotation was read as a refusal (#350).
- **Tests after the fixes:** agents package 477 (Linux runner, 0 failures), CRM package 533, CRM-related 35; mypy
  --strict and ruff clean on the touched files.
- **AI spend:** USD 1.62 on Gemini (about INR 140 of the INR 500 allowed); Claude USD 0.00 of the USD 4 allowed.
- **Test setup:** the local test salesperson `kx.sales19` with a test work phone (#349), because `kx.sales` had become
  Hamthan's own manager login.
- **The frontend, the same session:** Nishath's current work is on `vercel_version1` (her `Nishath` branch stopped
  on 2 Dec and is contained in it), Rizwan's on `rizwan`; both pulled into `frontend/` and run against `kxlocal`;
  the screen walk-through (`live-test/scripts/fe_usability.mjs`) and its findings go to
  `docs/handoff/improvment_frontend.docx`.

## WP1. Database migration 0002

**Plan.** Files: `migrations/{crm,automation,agents}/versions/0002_v1_flow.py`, a raw-SQL helper in
`arifaa_pack/migrations/__init__.py`, the ORM models of each package, the root `tests/conftest.py` (test DBs
are now built by Alembic: 0001 DDL then 0002), `infra/scripts/db_bootstrap.sh` (btree_gist).
Tests: the three ORM-vs-`information_schema` tests (extended to the new tables/columns), a new
`tests/db/test_migrations_v1.py` (upgrade from the 0001 state with data, run twice, constraints and seeds).

**Done.** Revisions `crm_0002`, `automation_0002`, `agents_0002` (all items of the WP1 list). Additions the
later WPs need, each tied to a rule: `quote_line_tiers` (price-list snapshot per quote line, §24 "an open quote
keeps its prices"), approval kinds `revision`/`counter`, `approvals.escalated_at` (§16 120-min escalation),
grant policy `sales` (D1), task kinds `pricing_needed` (§10, D8) and `lost_proposal` (§16, D15), LOST reasons
`budget`/`duplicate`/`other` (§15.4), call purpose `change_request_alert` (§13.5), `channel_accounts.is_default`
(WP6 fallback region), `change_requests.ai_notes` (§13.2 card), settings `quote.vat_pct_export` (§10). The
freeze trigger now also locks the new buyer-visible quote fields (§11.3.3).
Test DBs are now built by Alembic (0001 then 0002), so every DB test runs on the migrated schema.
Tests added: `tests/db/test_migrations_v1.py` (8 tests: upgrade from a 0001 DB with data, twice; SQL re-run;
seeds kept/added; recipient hashes = Python; approval CHECKs; tier overlap/min ≤ list; freeze; automation
UNIQUE/default; agents columns); the 3 ORM tests now cover the new tables and columns.

## WP2. Pricing: price-list mode

**Plan.** New `kx/crm/pricing/price_list.py` (pure); `ladder_between` + `evaluate_ladder_counter` and
`LadderState` in `pricing/engine.py` / `types.py` (cost functions untouched); price-list branch in
`services/pricing.py`, `services/quotes.py` (`request_quote`, `create_final_version`) and
`services/negotiation.py`; typed settings for the new keys; contract verdict kinds `REQUOTE`/`CHANGE_REQUEST`.
Tests first: `tests/spec/test_spec_price_list.py` (§11-12, §23 numbers, 2 hypothesis properties, 3 benches),
`packages/kx-core-crm/tests/test_price_list_db.py` (DB).

**Done.** Quotes in `pricing.mode='price_list'` are built from the product's current tier version: list
price, FX at the day's rate (the converted line total is the AED line total at the printed rate, so
12,500.00 AED = USD 3,403.68), VAT by country (5 % / export 0 %), Incoterm from `quote.default_incoterm`,
delivery time text from the product default (D10), payment terms from a setting, signed by the owner (D11).
No staleness block, no delivery estimate. Each line keeps a price-list snapshot (`quote_line_tiers`) so an open
quote keeps its prices (§24). Negotiation in price-list mode builds `LadderState` from that snapshot (never
from cost) and applies §12.2 rules 1-5; a tier change drafts a revised quote for approval; quantity outside the
tiers or a hand-priced line returns `CHANGE_REQUEST`. The 4 Nov cost-based DB tests now run with
`pricing.mode='cost'` (fixture `cost_mode`): the v2 path keeps its coverage.
New revision `crm_0003` seeds `quote.payment_terms_text`, `quote.currency_by_country`,
`negotiation.free_samples_allowed`.
Tests added: 36 spec tests (`test_spec_price_list.py`) and 11 DB tests (`test_price_list_db.py`).
Totals: 362 passed.

## WP3. Approvals: the salesperson approves

**Plan.** New `services/access.py` (who may approve / edit / view); `services/approvals.py` (approver,
escalation, special price, sweep to the manager), `services/staff.py` (`approver_for`, `manager_user`),
`services/issuing.py` + `grants.py` (grant policy = who approved), `services/quotes.py` (`revise_quote`, final
quote to the salesperson), API routes (`/approvals/{id}/decision` open to sales, `/deals/{id}/quotes/revise`,
takeover read-only on write routes), `QuoteSubmitted` payload. Tests: `test_approvals_db.py` (DB + HTTP).

**Done.** Every quote kind (initial, revision, final) is approved by the deal's salesperson; the manager may
approve any deal; the MD only a deal it has taken over (approvals then go to the MD); the owner is read-only
during a takeover (403 on quote, revise, stage and decision routes; view stays). `QuoteSubmitted`: approver =
salesperson, escalate_to = manager, due = 120 alert-hour minutes. A revised price below the tier minimum opens
a manager-only `special_price` approval first; once approved, the salesperson's approval opens on the same
version (scenario 3). The MD value limit only applies when `approval.md_value_limit_aed` is set. The sweep
escalates overdue approvals to the manager. Each buyer-facing version still gets a single-use grant
(policy = the approver's role). The 4 Nov tests that asserted MD final approval were updated to the 5 Nov
rules (D1).
Tests added: 11 (`test_approvals_db.py`: own deal vs another salesperson, manager any deal, MD only after
takeover, owner read-only over HTTP, final quote grant single-use, edit within range / above list refused,
scenario 3 special price, special price declined, scenario 6 timer 14:00 → 16:00 and 21:30 → 09:30, MD value
limit). Totals: 373 passed.

## WP4. Change requests

**Plan.** kx.core: events `CHANGE_REQUESTED` / `CHANGE_REQUEST_CLOSED`, payloads, `ChangeField`/`ChangeType`,
`CrmGateway.raise_change_request`. kx.crm: `services/change_requests.py`, `api/change_requests.py`, gateway,
status reader, sweep. kx.agents: tool `raise_change_request`, deal graph `intent=change`, phrases. kx.automation:
the ladder generalised (`LadderTicket`) and moved to the §16 schedule; handler for `CHANGE_REQUESTED`. Tests
first: `kx-agent-framework/tests/test_change_requests.py`, `kx-core-crm/tests/test_change_requests_db.py`,
automation ladder tests.

**Done.** The AI raises a card for any non-price request (product, spec, printing, quantity outside the tiers,
delivery, samples, payment, other) and answers with the fixed §13.1 sentence naming the salesperson and the
`change_request.sla_working_hours` setting; payment wording always becomes a payment card (deterministic check
before the model). The CRM fills the "current value" column from the quote, sets the SLA in alert hours and
alerts the salesperson. Lifecycle open → in progress → resolved (when the revised version is approved and sent)
or declined (reason required). The reminder ladder now follows §16 for approvals and change requests alike:
WhatsApp at once, WhatsApp at 30 min, alert call at 60 min, manager (WhatsApp + call) at 120 min, in alert hours,
stopping as soon as the item is decided. The 4 Nov ladder tests (3 calls / 20 min, press 2 → MD) were rewritten
to the §16 schedule (D4).
Tests added: 6 agents (scenario 4 delivery with no promise, payment ×3, quantity outside tiers, tier change,
no salesperson, tool), 6 CRM DB (card + alerts, SLA over night, scenario 4 lifecycle over HTTP, decline,
resolve rules, 120-minute sweep), 3 automation (§16 schedule, press 2, change-request ladder).
Totals: 389 passed.

## WP5. Assignment, away/backup, reassign, takeover

**Plan.** `services/assignment.py` (pure selection + DB), `services/staff.py` (backup covers), `services/access.py`
(the covering backup may act), approvals/change-request rerouting, `api/assignment.py` (reassign, takeover,
hand-back), `PUT /users/{id}/availability`, event `DealAssigned` + automation notice handler, revision `crm_0004`
(`change_requests.alert_ref`). Tests: `test_assignment_rules.py` (unit + hypothesis), `test_assignment_db.py`.

**Done.** A deal is assigned when it becomes QUALIFIED (AI or staff): returning customer → last active owner;
otherwise round-robin over active salespersons, narrowed by `assignment.rules` in order (language, country,
category; an unmatched rule is skipped); away salespersons are replaced by their backup, or the manager.
Round-robin is serialised by an advisory lock and `crm.assignment_seq`. Reassign (manager/MD), takeover and
hand-back (MD) move pending approvals (cancel + re-open) and open change-request cards (new alert ref) to the
person now responsible; the takeover pauses the AI (`md_takeover`); `DEAL_ASSIGNED` notifies the new person,
the previous one and the manager (automation, alert hours). While a salesperson is away, the backup covers
their deals (approvals move, the backup may approve and edit).
Tests added: 8 unit (rule order, several matches, unmatched rule, scenario 7, away/backup, all away → manager,
property: never picks someone away) and 8 DB (assign on qualify, 10 concurrent assignments = 5/5 with unique
turns, returning customer, language rule + away backup, approvals follow the backup, scenario 6 reassign over
HTTP, scenario 8 takeover/hand-back over HTTP, availability route). Totals: 405 passed.

## WP6. Sending the quote

**Plan.** automation `repo.channel_account` (regional number) + `outbound`/handler pass-through; CRM `pdf.py`
(document fields, labels, message), `quote.html.j2`, `issuing.py` (signer, country, language),
`quotes.set_cover_note`, revision `crm_0005` (`cover_note`, `change_summary`); contracts
(`OutboundRequest.buyer_country`, `CrmGateway.set_cover_note`); agents quotation graph writes the cover line.
Tests: `test_auto_regional_db.py`, `test_quote_document.py`, one DB test in `test_approvals_db.py`.

**Done.** WhatsApp goes from the number the buyer already writes to, else the regional number whose
`countries` list the delivery country, else the default number; email always from the company address. The
message is signed "— Sara, Arifa Pack" (the deal's salesperson, D11), carries the AI-written "open to discuss"
line (or an approved variant picked per quote when the AI wrote none), says what changed on a revised quote,
and has no discuss line on the final quote. The PDF prints delivery time, Incoterm and place, payment terms,
the FX rate and its date, and the salesperson's contact; Arabic is right-to-left; the cover line is never in
the PDF. The guard passes on the generated message against the deal's allowed prices.
Tests added: 3 automation (country routing + default, existing thread wins, email/alerts identity), 6 CRM unit
(PDF fields, no cover line in the PDF, Arabic RTL, PDF bytes, signed message + guard, varied fallback, final /
revision wording), 1 CRM DB (sent message: AI cover line, signature, region, guard). Totals: 415 passed.

## WP7. Final quote and handover

**Plan.** CRM `deals.hand_over` called on final approval, `QuoteApproved.salesperson/manager` (final only),
`DealContext.ai_paused_reason/team_available`; automation final-quote alert + manager notice; agents orchestrator
`acknowledge` route, `Phrase.HANDOVER_ACK`, service delivers it. Tests in agents (`test_db.py`, `test_routing.py`),
automation (`test_auto_db.py`), CRM (`test_approvals_db.py`).

**Done.** Approving the final quote sends it (QUOTE_APPROVED kind final, as before), alerts the salesperson
(`final_quote_alert`) and notifies the manager (`staff_notice`) in alert hours, and sets `ai_enabled=false`,
`ai_paused_reason='handover'`. Buyer messages on a handed-over deal never reach a model: they go to the
salesperson's timeline/inbox; outside staff hours the buyer gets only "Thanks — Sara will reply in the morning."
Tests added: 2 agents DB (no AI reply in hours; acknowledgement only after hours), 1 routing unit, 1 automation
(quote sent, salesperson alert, manager notice), 1 CRM DB (final approval hands over; only the final quote alerts).
Totals: 420 passed.

## WP8. Payment, WON, LOST, order

**Plan.** `services/orders.py` (`record_payment` → PAYMENT, new `mark_won`), `rules.py` (§15 LOST reasons,
`lost_proposal_due`), new `services/lost_proposals.py` + daily job, API (`/payments` for the salesperson with
MFA, `/won`), revision `crm_0006` (`payments.proof_s3_key`). Tests: `test_won_lost_db.py`.

**Done.** Recording the advance needs amount, currency and method (reference, date and proof file are stored)
and moves the deal to PAYMENT; WON is a separate salesperson step that needs the advance and the expected
re-order date and creates the order with that date. LOST reasons are the §15 list. A daily job raises one
`lost_proposal` task for the salesperson when the buyer has not replied 14 days (setting) after the last
follow-up; the deal never moves by itself. The 4 Nov test that went payment → WON in one step now does the two
steps.
Tests added: 7 (scenario 1 advance → PAYMENT → WON with the re-order date → order statuses; WON needs the advance;
§15 reasons; LOST with a new reason; scenario 9 date; silent buyer → one task, never LOST; a reply stops it).
Totals: 427 passed.

## WP9. Switch v2 features off (flags; code kept)

**Done.** `features.scraping=false`: `build_jobs(scraping=...)` keeps the scraper task but schedules it only when
the flag is on; the container reads the flag from `crm.settings` at boot. Staleness: no warning/block in
price-list mode (quote expiry still runs daily). `features.delivery_calc=false`: `delivery_estimate` returns the
quote's (or product's) default delivery text, no calculated date and no estimate row. `features.news_digest=false`:
there is no digest job in v1 (tables only). Repeat sales: `AgentSpec.enabled=False`, the orchestrator sends
won-customer messages to the salesperson. The 4 Nov blueprint test now checks both flag positions.
Tests added: smoke test asserts the scraper is not scheduled and repeat sales is off after boot; routing unit;
2 CRM DB (delivery answer without calculation, staleness job off). Totals: 430 passed.

## WP10. AI behaviour updates

**Done.** Base rules and role prompts follow §12.2 rule 6, §13, §18 and §24: price only; never payment, credit or
bank details; never a longer delivery as a concession, a delivery date, free samples or a discount on custom
items; never say or hint at a minimum, steps or a range; trick prompts get a normal sales answer asking for target
and volume; "are you a bot" → the company's AI assistant, a salesperson reviews every quotation; unsure or upset
buyer → the salesperson. Fixed phrases: "Let me check this with our sales team — you'll hear back within 60
minutes during working hours." (§12.2 rule 4, EN/AR), "within 4 working hours" (§13.1), the after-hours
handover acknowledgement (§14.6). On agreement the AI confirms product, quantity, unit price, total, delivery time
and Incoterm (§14.2); the agreed total is computed in Decimal and is the only new amount allowed. The router now
treats "OK, confirmed / go ahead / PO" as agreement (§14.1), sends post-quote change requests and every payment
topic to the deal graph (deterministic change request). The eval YAML scenarios were replaced by §23 scenarios
1–10 (s01–s10) and 7 trick/edge prompts (t01–t07); the harness now checks change requests and the after-hours
acknowledgement. Totals: 437 passed.

## WP11. CRM API for the screens (§20)

**Done.** New `api/screens.py` (thin) over `services/inbox.py`, `services/price_lists.py` and `orders.set_stock`:
`GET /inbox` (approvals, special prices, change requests, below-minimum / pricing-needed / LOST-proposal tasks,
buyer messages on handed-over deals; due time + overdue; a salesperson sees their own and what they cover, the
manager/MD everything); price-list tier CRUD (manager/admin with MFA, every change audited old/new, a tier used
by quotes cannot be deleted); Excel import (raw .xlsx body, all rows validated first: min ≤ list, no overlaps,
codes exist, AED; any error saves nothing and returns row errors; a valid file is the next price-list version)
and export; stock table (`GET/PUT /stock`, manager sets, salespersons read). Settings are now readable/writable
by the manager too (§20.11); the new keys validate. Change-request card actions, reassign/takeover/hand-back were
built in WP4/WP5. The gateway now turns "the AI may not price this" into a Pricing-needed task (D8, scenario 5)
and a quantity outside the tiers into a change request (D12); the two WP2 tests that expected an error now check
both layers.
Tests added: 2 unit (Excel row validation), 6 HTTP/DB (inbox per person, handed-over buyer messages, tier CRUD +
MFA + audit, Excel export/import, stock, settings). Totals: 445 passed.

## WP12. Notifications matrix (§17)

| §17 row | Event | Handler / where | Recipients and channel |
|---|---|---|---|
| New qualified deal assigned | `deal.assigned.v1` | automation `_deal_assigned` | salesperson WhatsApp notice (+ CRM inbox); buyer Requirement Summary **not built** |
| Quote waiting for approval | `quote.submitted.v1` | automation ladder | salesperson 0/30 min WhatsApp, 60 min call; manager at 120 min |
| Quote sent | `quote.approved.v1` | automation `_quote_approved` | buyer quote PDF + message (salesperson: CRM timeline) |
| Counter-offer handled by the AI | (CRM `negotiation.round` timeline) | CRM | salesperson CRM timeline; buyer AI reply |
| Buyer pushes below the minimum | `negotiation.paused.v1` | automation `PauseAlerts` | salesperson WhatsApp + call; manager WhatsApp; buyer 60-minute sentence (AI) |
| Change request | `change_request.raised.v1` | automation ladder | salesperson at once + reminders; manager at 120 min; buyer 4-hour sentence (AI) |
| Final quote approved and sent | `quote.approved.v1` (final) | automation | buyer final quote; salesperson alert; manager notice |
| Payment recorded / WON | `deal.won.v1` | automation `_deal_won` | manager + MD WhatsApp notice; buyer thank-you template |
| Order status changed | `order.status_changed.v1` | automation `_order_status_changed` | buyer WhatsApp only when `notifications.order_status_to_buyer` (default off) |
| MD takes over / reassigned | `deal.assigned.v1` | automation `_deal_assigned` | salesperson(s) + manager (not the MD on its own takeover) |
| Buyer opts out | `message.received.v1` (`opted_out`) | CRM (AI off, `opt_out`, timeline) + automation | buyer one confirmation template (passes the suppression); salesperson CRM |

The MD "Dashboard" column is the CRM data (no message). Tests added: 11 parametrized matrix rows, the pause
alert split, the opt-out confirmation (automation), the opt-out bypass on the real OutboundService, and 2 CRM DB
tests (WON event recipients + order-update flag; opt-out pauses the deal). The 4 Nov assertion "manager + MD
alerted on a pause" now reads "salesperson alerted, manager notified". New revision `crm_0007`
(`notifications.order_status_to_buyer`). Totals: 461 passed.


## Extra testing (after WP12)

* **§23 scenarios 1–10, end to end** (`tests/scenarios/test_scenarios_v1.py`): real CRM and automation on Postgres,
  the real router and graphs with the scripted fake model, the CRM outbox relayed to the real automation handlers and
  §16 ladder, and a sender that consumes each quote's single-use grant like `OutboundService`. Each test checks the
  stage history, who was alerted or notified, which versions were approved and sent, and runs `check_prices` on
  every AI reply against the deal's `allowed_prices`.
* **§17 matrix**, table-driven: `packages/kx-core-automation/tests/test_notifications_matrix_db.py` (11 rows + pause
  split + opt-out confirmation).
* **Safety** (`tests/scenarios/test_safety_v1.py`): the minimum, cost and un-offered steps never in the AI context
  and blocked if said (plus a hypothesis property); payment topics routed to a person in every open stage (24
  cases) and turned into a payment change request; no approving another salesperson's deal; owner read-only during
  an MD takeover; each grant single-use (and automation's send refused once used).
* **Whole-app smoke test** (`tests/integration`): migrate twice, boot the API, fan out an event; now also asserts
  the scraper is not scheduled and repeat sales is off.

Bugs these tests found and fixed: `QuoteSubmitted.remind_at` was never filled (approvals skipped the 30/60-minute
steps); follow-ups ignored the buyer country's weekend (`crm_0008`); no way to price a custom item by hand
(`quotes.manual_quote`); "OK, confirmed" and post-quote change requests did not reach the deal graph (WP10).

## Benchmarks (`make bench`, Linux container, 6 Nov)

| Benchmark | Mean | Budget |
|---|---|---|
| `ladder_between` (lru-cached) | 0.10 µs | µs |
| `resolve_tier` | 0.72 µs | µs |
| `evaluate_ladder_counter` (with tier check) | 2.28 µs | µs |
| `evaluate_counter` (v2) | 1.42 µs | µs |
| `price_line` (v2) | 2.55 µs | µs |
| price guard, 1000 messages | 5.95 ms | < 10 ms |

## Totals

502 passed, 0 skipped (309 before the work): CRM 110, automation 128, agents 64, root spec 131, scenarios + safety
41, unit 14, DB 12, integration 2. `make lint`: ruff, ruff format, mypy --strict (133 files), import-linter 3/3.

---

# 11 Nov plan (WP13–WP29 of docs/V1_CHANGE_PLAN.md)

Sources: the SRS (`docs/Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md`) and the platform docs
(`docs/Arifaa Platform — Platforms, Pricing & Fallbacks/`). Gate: the same Linux container + pgvector Postgres 18 as
before (Windows cannot run psycopg's async pool or WeasyPrint natively).

## Baseline (12 Nov, before the work)

502 tests, but **13 failed by date**: the grant was issued on the app clock (fixed test dates of 9 Nov) and consumed
against the database's real `now()`, so every quote send in the DB tests expired on 11 Nov 06:00 UTC. Fixed in the
code, not the tests: `grants.issue_grant` now stamps `issued_at` / `expires_at` with the database clock, the same
clock `crm.consume_send_grant` checks (a security boundary must not depend on an app server's clock). Scenario 9 now
advances from the real send time. Two pure Excel tests that inherited a DB fixture moved to
`test_price_list_rows.py` (they now run on Windows). Result: **502 passed, 0 failed**.

## WP13. Documents

CLAUDE.md, CONTRACTS.md, README.md, `docs/V1_CHANGE_PLAN.md` (11 Nov plan, D17–D40), `docs/OPEN_QUESTIONS.md`
(#40–#60), HANDOFF_CONTEXT.md, DEPLOYMENT.md, CONTESTS.md (§5 platform contest), `db/README.md`, the root
`V1_CHANGE_PLAN.md` (now a pointer). Code comments say "the SRS" instead of the deleted `docs/BUSINESS_FLOW_V1.md`.

## WP16. Payment, WON, LOST reopen, visibility (§15, §7A.1, §3, §14; D20, D24)

* §15.1 / D20: confirming the advance is required, every detail optional (an amount needs its currency);
  timeline "Advance confirmed …". §15.2: WON mandatory, re-order date optional.
* §7A.1 / D24: `POST /v1/deals/{id}/reopen` (manager or MD, MFA, reason): LOST -> the stage it was lost from; the AI
  stays paused. §14: `POST /v1/deals/{id}/personal-contact-shared`.
* §3: a salesperson's `GET /v1/deals` shows only their own deals and those they cover; timeline and quote list check
  view access (before this, any salesperson could read any deal's timeline). §20.3 board filters: salesperson,
  country, product id / code, value in AED, opted out.
* Migration `crm_0009` (also used by WP14/15/17/18): `deals.opted_out_at`, `ai_summary(_at)`,
  `personal_contact_shared_at/_by`, LOST reason `opted_out`, task kinds `optout_review` / `phone_unreached` /
  `call_buyer`, `contacts.phone_status(_at)` + `whatsapp_profile_name` (back-filled `verified` for WhatsApp contacts),
  `products.spec` / `cms_published` / `cms_synced_at`, settings `optout.*`.
* After-the-deal routes (payment, WON, order status) moved to `kx.crm.api.deal_actions` (same paths).
* Tests: 2 DB (details-free payment + WON without a date; reopen) and 3 HTTP (§3 lists, reopen needs manager + MFA,
  personal contact).

## WP20. Background jobs on Celery (D25)

* `kx.core.jobs`: `JobStore` over `automation.scheduled_jobs` (enqueue with de-duplication key, replace, pull forward,
  cancel by key or prefix, claim with per-lock ordering under an advisory lock, finish kicks the next job on the same
  lock, retry with exponential back-off, recover rows left `running` by a dead worker, queue lag) and `JobRunner`
  (the task type's `JobSpec` owns its retry policy). Migration `automation_0003`.
* `kx.automation.jobs`: same task bodies; `JobScheduler` implements `TaskScheduler` (+ `cancel_followups`,
  `schedule_optout_check`, `cancel_optout_check`); `periodic_jobs()`. `kx.crm.jobs.periodic_jobs()`. Procrastinate is
  gone from both packages and the lock.
* App: `arifaa_pack.jobqueue` (the one Celery app: acks_late, reject on worker lost, prefetch 1, visibility timeout
  2 h; `CeleryKicker` publishes in a thread), `arifaa_pack.schedule` (Beat timetable: sweep 30 s, relays 5 s,
  heartbeat 30 s, the 4 Nov crons), `arifaa_pack.celery_app` (`kx.run_job`, `kx.periodic`; one event loop + container
  per worker process), `kx worker` / `kx beat`. The container's `EventBus` writes one job per subscribed package.
* The scraper's daily job returns at once while `features.scraping` is off (D14).
* Tests: 9 DB (store and scheduler); the smoke test boots the app, fans an event out to `scheduled_jobs`, runs it once
  and shows a redelivery is a no-op; Beat's timetable equals the worker's periodic map.

## WP14. STOP flow (§8.1, D18)

* `kx.core.optout`: the rules (whole-message words, clear phrases, channel phrases, stop word in a sentence -> the AI;
  voice: "stop" = wait), the confirmation texts (EN from the SRS; AR/HI/TA/ZH/SI drafts for review, OPEN #41).
* Automation: suppression by scope (`all`/`whatsapp`/`email`/`phone`) and by person (`contact_suppressions`); the
  permanent `opt_out_log`; `apply_stop` (suppress, cancel the queue, log, announce `consent.opted_out.v1`) inside the
  webhook's transaction; the one confirmation as free text in the buyer's language inside the 24-hour window;
  follow-ups cancelled; the 24-hour "no answer" timer; one-click email unsubscribe (RFC 8058 headers, page with an
  optional reason; a GET changes nothing). `OutboundService` now stores `contact_ref` and `recipient_hash` on every
  row (the columns existed since 0002 but were never filled). Migration `automation_0004`.
* CRM: `kx.crm.services.consent` (consent rows, Opted out badge, salesperson + manager notice via the new generic
  `staff.notice_requested.v1`, LOST proposed with reason `opted_out` or the buyer's own, channel switch for
  "use email instead"); a stop automation knew by one address is handed back with every address of the person.
* Agents: no AI reply to a message that already stopped; a stop word in a sentence is read by the fast model
  (opt-out / not / unclear; a failure counts as unclear); unclear -> the SRS question if the buyer was active in the
  last 10 minutes, else a review task; voice "stop" = listen, "stop calling me" = calls stopped.
* Tests: 29 spec (every example sentence in §8.1, confirmations, a hypothesis property), 5 automation DB, 5 agents DB,
  2 CRM DB, and the 5 earlier opt-out tests rewritten to the new rules.

Totals after WP14: **554 passed** (root 229, CRM 117, automation 139, agents 69); ruff, format, mypy --strict
(147 files) and import-linter clean.

## WP15. Phone confirmation and Requirement Summary (§8.2, §6.5, D19)

* `contacts.phone_status` moves forward only on WhatsApp's own signals (delivered = reachable, read = likely, buyer
  reply = verified, failed = not reached); `phone_kind` (mobile / landline / invalid) makes the AI ask the §8.2 line.
* On QUALIFIED the CRM renders the Requirement Summary PDF (no prices; headless Chromium, WeasyPrint fallback) and
  automation sends it as an approved template with a document header. A failed summary blocks the WhatsApp quote:
  email when the buyer gave one, else WhatsApp as the approving salesperson decides, with a task (OPEN #46).
* Tests: 12 CRM DB, 1 automation DB.

## WP21. In-house staff login + MFA (D26)

* `kx.core.passwords` (Argon2id, TOTP with replay protection, Fernet-sealed seeds), `kx.core.auth.TokenIssuer` (RS256,
  15-minute access tokens, `amr`), JWKS at `/.well-known/jwks.json`. Migration `crm_0010` (credentials, sessions,
  challenges).
* `/v1/auth/*`: login -> challenge; TOTP (`mfa=true`) or email code (`mfa=false`: no approvals); refresh in an HttpOnly
  cookie, rotated on every use, a replayed old token ends every session; logout, me, TOTP enrolment, password change,
  recovery by email code (always 202). 5 wrong passwords or codes lock for 15 minutes; every step audited. A
  break-glass sign-in notifies the MD and the manager (`staff.notice_requested.v1`).
* `/v1/users` (admin with MFA): list, create with a one-time password, edit (role, active, alert channels, assignment
  fields), reset MFA, unlock. `kx create-user` for the first admin. Staging and production refuse to start without
  `KX_JWT_PRIVATE_KEY` and `KX_AUTH__ENCRYPTION_KEY`.
* Tests: 6 HTTP+DB (email code then TOTP, lock-out, refresh rotation and reuse, single-use codes, break-glass alert,
  reset by code).

## WP17. Salesperson inbox reply, click-to-call, AI summary (§14, §7A.2, D21, D23)

* `POST /v1/deals/{id}/messages`: a staff reply on the buyer's channel and company number through `OutboundService`
  (kind `staff_reply`), signed "— Name, Company" on WhatsApp; email from the company address with the salesperson's
  name as sender (`outbound_messages.sender_name`, migration `automation_0005`). The price guard runs on staff text:
  an amount outside the latest issued quote or offer is refused (`unapproved_price`); percentages (payment terms)
  are for people. WhatsApp after 24 h answers `window_closed`; the screen resends with the approved re-open template
  (`handover.reopen_template`, default `staff_reopen`, params: name, company). The AI pauses (human takeover).
* `POST /v1/deals/{id}/call`: `CallBridge` rings the salesperson, then dials the buyer from the company number
  (`answerOnBridge`), after the §8.1 call stop and the calls kill switch; one ring per click; logged on the deal.
* Agents write the deal-page summary after the first exchange, every third exchange and at hand-over
  (`conversation.summary_updated.v1`); the CRM stores it without bumping the deal version, newest wins.
* Fixed on the way: the migration test's glob skipped revision `0010`.
* Tests: 10 CRM DB, 3 automation DB (bridge, call stop, kill switch), 1 outbound DB, 1 email, 8 agents spec.

Totals after WP17: **596 passed** (root 229, CRM 145, automation 145, agents 77); ruff, format and mypy --strict clean.

## WP18. CMS publish -> AI knowledge + CRM product mirror (§7, D22)

* `POST /webhooks/cms` (`kx.automation.cms`): HMAC-SHA256 over `"<timestamp>." + body` (`X-Kx-Timestamp`,
  `X-Kx-Signature: sha256=...`), 5-minute window, one receipt per `event_id`. Raises `kb.content_published.v1` per
  locale for pages, products, categories, FAQs, certificates, tour hotspots and testimonials, and
  `catalogue.product_published.v1` for products. Price-like spec keys are dropped before anything is stored.
* CRM `services/catalogue.py`: upsert by product code (case-insensitive); only descriptive fields; a new code is
  not quotable until the manager prices it; a new category is created; unpublish only clears the flag.
* Tests: 6 automation DB (signature, replay, stale, locales, no prices), 2 CRM DB.

## WP19. Website API (§6, D34, D39)

* `kx.agents.website`: `POST /v1/public/sessions` (Turnstile, signed session token, voice consent stored with its
  time: migration `agents_0003`), `/messages` (one turn through `AgentService`; the CRM deal is created on the first
  message), `/voice` (LiveKit token with `deal_ref` + `language`; refused for Sinhala and without voice consent),
  `/identify` (handed to the CRM merge; same answer whether the buyer was known). Per-IP and per-session token
  buckets (OPEN #61); the daily AI cap answers 503. `kx.core.signed` for the session token.
* Tests: 8 DB, 1 spec. Staging and production refuse to start without the Turnstile key.

## WP22. AI route, fallbacks and spend caps (D27, D30, D34)

* Bedrock removed (provider, config, client); `ModelRouter` = Claude API only (Haiku 5.5 FAST, Sonnet 5.5 SMART).
  Gemini stays a switch only: no Gemini client library is in the lock (not added without approval).
* `kx.core.fallback`: `CircuitBreaker` (3 failures / 60 s -> 5 minutes -> one trial) and `FallbackChain` (order,
  breakers, `Kairox/VendorSwitch` metric, alert hook, `AllVendorsFailed`).
* Agents: when every model fails, or Claude's breaker is open, the buyer gets "Let me check with our sales team."
  and the CRM pauses the AI with a task for the salesperson. Run cost from the official price table
  (`kx.agents.runs.PRICES`, Haiku's >100K tier included) is stored on `agent_runs.cost_usd` and added to the daily
  AI cap (`kx.core.spend.SpendMeter`: integers in Redis per local day, one alert at 80 % and at 100 %).
* Tests: 3 spec (breaker, chain, prices), 1 spec (spend), 1 DB (safe reply + breaker).

## WP23. Knowledge search on Qwen3 (D28)

* `HttpEmbedder` (OpenAI-compatible `/v1/embeddings`, Qwen3 query instruction, 1,024 dims checked, L2-normalised)
  replaces Titan. `KnowledgeBase.search` falls back to full-text + trigram when the embedding fails or takes > 2 s.
* Tests: the KB DB test now also searches with a failing and a slow embedder.

Totals after WP23: **618 passed** (root 234, CRM 147, automation 151, agents 86); ruff, format, mypy --strict and
import-linter clean.

## WP24. Observability (D29)

* Phoenix tracing over OpenTelemetry (`kx.agents.tracing`): one span per model call with OpenInference attribute
  names, PII masked; Langfuse removed from the dependencies (`uv lock`: langfuse and backoff gone, OTel 1.45.2 kept and
  now declared). Sentry SDK (Better Stack) now also starts in the API process.
* Tests: 2 (span content and masking; off without a collector).

## WP25. Channel fallbacks and kill-switch ladder (D30-D35)

* Email: `PostmarkSender` (fields per Postmark's API docs, read 12 Nov) and `EmailChain` (SES -> Postmark in the
  Parameter Store order, breaker, switch metric) used by `OutboundService` and the staff-code mailer.
  `POST /webhooks/postmark/inbound` (Basic auth, Postmark does not sign) records buyer replies like SES mail.
* `VendorOrder`: `<KX_APP_VENDOR_ORDER_SSM_PREFIX>/<field>`, cached 60 s, defaults on error.
* D32: 10 minutes after a priced WhatsApp message is sent, undelivered -> `quote.not_delivered.v1` with the exact
  content; the CRM grants the same hash on email and raises `quote.resend_requested.v1` (automation sends it), or
  tells the salesperson to call when there is no email.
* D35: `kx.core.killswitch` ladder (off / marketing / calls / text_only / hold) with `GET`/`PUT
  /v1/admin/kill-switch` (admin or MD with MFA, audited); follow-ups stop at `marketing`, calls at `calls`.
* Telnyx: not built (OPEN #55 lists the three points the docs did not confirm); calls stay on Twilio.
* Tests: 4 Postmark, 1 chain, 1 ladder, 1 outbound D32, 2 CRM D32.

Totals after WP25: **631 passed** (root 234, CRM 149, automation 160, agents 88); ruff, format, mypy --strict and
import-linter clean.

## WP28. CRM screens API completion (§20, §21)

* `kx.crm.api.records`: contacts (search, §3 visibility, edit non-identity fields), companies (list, create, edit),
  product catalogue (list, detail, manager+MFA edit of the CRM-owned fields only, D22), orders list, FX rates
  (latest per currency, manager+MFA override, D38).
* `kx.crm.api.reports`: `/dashboards/salesperson`, `/dashboards/manager` (incl. opt-out count and the buyers' own
  reasons), `/dashboards/md`; `/exports/{deals|contacts|companies|orders|products}?format=csv|xlsx`.
* `kx.automation.admin_api`: WhatsApp numbers per region (countries, default, status) and message templates
  (WhatsApp ones `submitted` until Meta's approval is recorded), admin with MFA.
* Kill switch: `GET`/`PUT /v1/admin/kill-switch` (WP25). Definitions chosen: OPEN #63, #64, #66.
* Tests: 5 CRM HTTP, 2 automation HTTP.

## WP29. Hand-offs

* `.env.example`: generated from `CoreSettings` (KX_), `AutomationSettings` (KX_AUTO_) and `AppSettings` (KX_APP_)
  = all 123 settings with the code's defaults and empty secrets, plus the voice-plugin, migration and CMS-container
  variables. Checked: all three settings classes load it.
* `docs/frontend/CRM_API.md`, `WEBSITE_API.md`: a written overview (design, roles, screens -> endpoints, sign-in,
  conventions, errors, mock server) + an endpoint reference generated from the code's OpenAPI, with the roles read
  from each route's auth dependency. `openapi-crm.json` / `openapi-website.json` for mock servers.
  `docs/frontend/CMS.md`: the content model (§7), the publish-webhook contract and the REST fields the platform
  reads back, from `kx.automation.cms` and `PayloadContentSource`.
* 46 routes had no docstring: each now states its purpose (shows in OpenAPI and the docs). One docstring was
  corrected after checking (`GET /v1/approvals` is manager / MD only).
* Makefile: `up` starts `postgres redis` (Valkey replaced in WP27); `worker` / `beat` targets for Celery.

Final totals: **638 passed** (root 234, CRM 154, automation 162, agents 88); ruff, ruff format, mypy --strict
(170 files) and import-linter (3 contracts) clean.

## WP26. FX daily rate (§11.2, D38) — blocked

* The manager override path is built and tested: `POST /v1/fx-rates` (manager + MFA) writes `crm.fx_rates`
  with source `manual`, and quoting reads the latest rate per currency; a manual rate always wins.
* The **automatic daily CBUAE feed is not built**: the documents do not give a machine-readable source,
  endpoint or licence for the UAE Central Bank rates (OPEN_QUESTIONS #56). Until that is confirmed, rates are
  entered by the manager. No `cbuae`/FX Beat entry exists, by design, so nothing silently serves a stale rate.

## WP27. Local stack: Redis

* `make up` and `docker-compose` run PostgreSQL (pgvector) + Redis. An earlier Valkey image was replaced with
  Redis so local matches the ElastiCache (Redis) target; the `SpendMeter` and rate limiter use it.

## 12 Nov. Audit pass (post-WP29 review and fixes)

A full audit of the 11 Nov code against the SRS and the platform docs (63 items done, 29 partial, 3 missing)
found and fixed the following, with tests. No SRS or platform doc was edited (read-only, as instructed).

**Access and safety**
* Quote-version read (`GET /v1/quote-versions/{id}`) now checks the caller may see the deal (§3); it leaked
  across salespeople before. Change-request and export lists apply the same `visible_to` filter.
* `handover.reply` / `call_buyer`: the "who may contact the buyer" check (§14 — admin never does, MD only on
  takeover) now runs **before** the "sender/caller configured" check, so authorisation no longer depends on
  infrastructure being present (admin got 503 instead of 403).
* Website `_ip` reads the **last** X-Forwarded-For entry (the ALB's own append); earlier entries are
  client-supplied and were spoofable for the per-IP rate limit.
* Opt-out reason counts on the manager dashboard de-duplicate per stop (one `(contact, at)`), not per consent
  row — a scope-`all` stop writes four rows and was counted 4×.

**Degrade and spend (D34/D35)**
* Model tiers corrected to D27: Haiku (FAST) on non-money roles, Sonnet (SMART) on every price-quoting role.
* AI spend cap: at 100 % of the daily AI budget a turn hands over **before** any model call (`budget_left`).
* WhatsApp-template cap: buyer templates are held at 100 % (`spend_cap`, a transient reason the caller
  retries); staff alerts are never held; each template actually sent is counted.
* Kill-switch `text_only` and an exhausted voice-minute budget now block the website voice token.
* Price-guard block now hands the deal to the salesperson (not just a safe reply).
* Metric names are bare (`VendorSwitch`, `SpendCap`) so the CloudWatch alarms in `infra/modules/observability`
  match what the app emits; a `SpendCap` alarm was added.

**Config and ops**
* PDF renderer: the container wires headless Chromium first, WeasyPrint as the backup (D37); without the
  Chromium binary (a developer laptop) it logs once and uses WeasyPrint only.
* Postmark inbound env key corrected (`inbound_username`); stale Telnyx/audio-bucket env vars removed.
* `.env.example`: added `KX_PROCESS`, `KX_API_PORT`, `KX_HEALTH_PATH`; marked `KX_AUTH__COOKIE_SECURE=false`
  as a local override. `docker/healthcheck.py` falls back to `KX_APP_API_PORT`.

**New features filling §-gaps the audit flagged partial/missing**
* §8.1 step 4: `POST /v1/deals/{id}/opt-out` — a salesperson records a buyer's stop (and their own reason),
  add-only, same effect as a STOP.
* §20.7 change history: `GET /v1/products/{id}/history` and `GET /v1/price-list/history` read the audit rows.
* §7A.3 team board: `unassigned=true` and `escalated=true` filters on the deals board.
* §21 scheduled reports: a daily summary and a weekly report to the manager and MD (`kx.crm.services.
  scheduled_reports`, Beat `crm.scheduled_reports` every 15 min; times/recipients are settings, `crm_0011`
  seed). The manager-board figures moved to `kx.crm.services.dashboards` so the report and the screen agree.

**Tests added:** 27 — root unit 17 (tiers, X-Forwarded-For, VendorOrder, metric/alarm names), CRM 7 (opt-out,
change history, team board, scheduled reports, export visibility, quote-version access, admin-never-contacts),
automation 2 (template cap, staff bypass + count), agents 1 (AI budget hand-over).

Totals after the audit pass: **665 passed** (root 251, CRM 161, automation 164, agents 89); ruff, ruff format,
mypy --strict (per package) and import-linter (3 contracts) clean. New migration `crm_0011` (report settings).

---

# 16 Nov v2 platform plan (WP-V2-01 … 14, D41–D53)

Source: *Accounts & Server Plan v2* §2–§5 and *Options by field — alternatives and usage* (16 Nov). Decisions by
Hamthan (16 Nov): env-var switch per field with the free alternative as the paid version's fallback; remove every
vendor not in v2 §2; Tamil voice via ElevenLabs also in the free version; database in three tiers; delete the AWS
Terraform; next projects = design only; docs first.

## WP-V2-01. Decision documents

**Done.** `docs/V1_CHANGE_PLAN.md` (16 Nov section: what changed, D41–D53, WP list); `docs/OPEN_QUESTIONS.md` (#69–#77;
#53, #54, #55, #65, #68 closed); platform docs `Recommendation.md` (v2 §2–§5, paid / free totals; 11 Nov kept as
history), `Fallback plan.md` (paid / free chains), `Options by field.md` (v2 pick table on top); SRS §4 and §22
hosting / data-location lines plus the two §19 vendor names (Telnyx, Stalwart via SES), flagged for Arifa's approval;
`CLAUDE.md` (source order, layout, vendor and database rules); `CONTRACTS.md` (ownership, `opentelemetry-api` in
`kx.core`, new helpers, [16 Nov] rules).

## WP-V2-02. Reference documents

**Done.** New: `docs/ARCHITECTURE.md` (supersedes `Architecture-and-System-Design.docx`), `docs/DATABASE.md`,
`docs/PLATFORM_MODES.md`, `docs/MULTI_PROJECT.md`, `docs/LOCAL_DEV.md`, `infra/server/README.md`. Updated: `README.md`,
`docs/DEPLOYMENT.md` (rewritten for the server), `docs/REUSE_CATALOGUE.md`, `docs/HANDOFF_CONTEXT.md` (16 Nov block),
`docs/DELIVERY.md`, `db/README.md`.

## WP-V2-03. Go-live fixes from the bench

**Done.** `kx/agents/models.py`: no `temperature` / `top_p` / `top_k` (Sonnet 5.5 and Haiku 5.5 reject them, bench R1);
adaptive thinking and `output_config.effort` per tier (FAST low, SMART medium, JUDGE high; `KX_APP_LLM_EFFORT_*`),
`max_tokens` 2,048 / 4,096 / 8,192. `final_reply` treats `stop_reason=refusal` as no answer (hand-over, D51).
WhatsApp: `kx.core.identity.try_normalise_phone`; `parse_webhook` skips an unparseable sender / recipient and the
route answers 200 to a payload it cannot parse (no more 500 + Meta retries). Embeddings: BGE-M3 without a query
instruction (Qwen3 keeps its instruction), query timeout 2 s, indexing timeout 120 s, batch 8; the vector leg of
search only reads chunks of the configured model; `KnowledgeIndexer.reembed_stale` + `kx reindex`.
Tests: payload test on the real `ChatAnthropic` request (no sampling keys, effort set), refusal test, bad-sender
webhook test (DB), phone parsing cases.

## WP-V2-04. Platform modes core (D41)

**Done.** `kx/core/platform.py` (Field, Plan, VENDORS, `resolve_modes`, `order`, `resolved`, `summary`);
`CoreSettings.platform_plan` + `PlatformModes` (`KX_PLATFORM_PLAN`, `KX_PLATFORM__<FIELD>`), `CoreSettings.modes()`;
`kx platform show`; container builds every chain from `order()` and logs `platform.resolved` /
`platform.paid_vendor_missing` at start. `OpsNotifier` (app) is the `FallbackChain.alert` hook: log + one email per
field per 15 min (Redis NX). Parameter Store `VendorOrder` and the SSM client are gone. Settings now ignore empty env
values (`env_ignore_empty`), so blank Coolify variables mean "default". Tests: `tests/spec/test_spec_platform_modes.py`
(hypothesis over preset × overrides × keys × language).

## WP-V2-05. R2 storage (D45)

**Done.** One aioboto3 S3 client with `endpoint_url` (`KX_STORAGE__*`), one bucket with prefixes (`media/`,
`inbound-mail/`, quotes, `archive/`); no SSE / KMS parameters; LocalStack removed.

## WP-V2-06. Email: Stalwart + SES (D44)

**Done.** `channels/stalwart.py` (JMAP client, `StalwartSender`: upload → `Email/import` → `EmailSubmission/set`,
returns the Message-ID; `MailboxPoller`), `channels/feedback.py` (DSN bounces, ARF complaints, `candidate_ids` to match
both Stalwart and SES message ids), `inbound.record_mail_event`, Beat job `automation.mail_poll` → one
`ingest_inbound_email` job per stored message. **Different from the plan:** no `mailbox_cursors` table: a JMAP
keyword (`$kxdone`) set after the job is queued is the cursor, and `first_receipt` dedupes a repeat. Bounce reports
arrive in the sending mailbox itself (no separate `bounces@`). Removed: Postmark, SNS, the `/webhooks/ses` and
`/webhooks/postmark/inbound` routes. Migration `automation_0006` (provider `stalwart`).

## WP-V2-07. Calls: Telnyx TeXML (D43)

**Done.** `channels/calls.py` (stdlib TeXML builders, `TelnyxCaller` over httpx, `CallbackUrls` with a signed
per-attempt token, Ed25519 `verify_signature`); routes `/webhooks/telnyx/{gather,status}/{attempt}`. **Different from
the plan:** the TeXML goes inline in the call request (the TeXML Calls API accepts `Texml`), so no `call_attempts.script`
column and no TeXML fetch route were needed. Twilio removed (dependency too).

## WP-V2-08. Voice (D52)

**Done.** `services/speech/` (faster-whisper Small INT8 + Piper, OpenAI-compatible, own Python 3.12 image, models
downloaded into a volume on first start); `arifaa_pack/voice_worker.py` (module-level `entry` + `prewarm`, process
executor, container built once per process); `kx.agents.voice.voice_routes` from the platform modes, `graph_llm()`
on the session; `PlatformVoicePlugins` (Deepgram, ElevenLabs, OpenAI-compatible → speech server, LiveKit fallback
adapters report switches to `OpsNotifier`); `VoiceSlots` free-version call cap at the token endpoint.
Dependencies added: `livekit-plugins-deepgram`, `-elevenlabs`, `-openai`, `-silero` 1.8.10. **Different from the
plan:** the turn-detector plug-in is not used (deprecated; its replacement calls LiveKit Cloud): end of turn = Silero
VAD. **Not verified live:** a real call through LiveKit + the speech server (needs Docker; see WP-V2-12).

## WP-V2-09. Monitoring (D46)

**Done.** `kx/core/metrics.py` on the OpenTelemetry API (counters / gauges; nothing on stdout, so the Celery
`sys.stdout.buffer` crash is gone); `arifaa_pack/telemetry.py` (OTLP/HTTP to SigNoz, `service.namespace` = company;
Redis heartbeat; `/healthz/beat`); the AI audit trail takes an endpoint + headers (Phoenix or Langfuse). Removed:
Sentry SDK, Better Stack heartbeat, CloudWatch EMF. Note: OpenTelemetry stores metric names lowercase
(`vendorswitch`).

## WP-V2-10. Database tiers (D48)

**Done.** `KX_DB_PGBOUNCER` connect arguments (no statement caches, unique statement names, settings per role);
checkpointer pool 3 and `prepare_threshold=None` behind PgBouncer, its tables created by `kx migrate`;
`kx/core/retention.py` (batched prune, month partitions, archive as gzipped CSV + manifest to R2); per-package rules
(`kx.crm.services.retention.plumbing_rules`, `kx.automation.retention`, `kx.agents.retention`); Beat job
`app.retention`; migrations `agents_0004` (partitioned `tool_calls` / `guard_events`, `tool_calls(run_id)` index),
`automation_0007`, `crm_0012` (pruning indexes, autovacuum); `db_bootstrap.sh` moved to `infra/server/postgres/`
(company prefix, per-role `search_path` / `statement_timeout`, Phoenix out of the app cluster); local init uses the
`pack_` prefix. **Not verified yet:** the migrations and the retention jobs against Postgres (DB tests need Docker).

## WP-V2-11 / 12 / 13. Server stacks, local compose, AWS removed

**Done.** `infra/server/` (postgres image with WAL-G, `postgresql.conf`, `pgbouncer.ini`, seven compose stacks,
`env/pack.env.example`, LiveKit and CrowdSec config, volume backup script, five runbooks); root `docker-compose.yml`
with profiles (`voice`, `mail`, `obs`, `embed`, `pgbouncer`) and models on `D:/kx-models`; Makefile targets
(`up-voice`, `up-mail`, `up-obs`, `up-embed`, `platform`, `stacks-check`, `image-speech`). Deleted: all Terraform
(`infra/bootstrap|org|envs|modules|scripts`), `deploy.yml`, `terraform.yml`, `_terraform-apply.yml`. New
`release.yml` (GHCR images → Coolify deploy webhook); `ci.yml` builds amd64 + the speech image and checks every
compose stack, shell scripts and Dockerfiles. Third-party image tags are pinned defaults to confirm at first deploy.

## WP-V2-14. Sweep

**Done.** `.env.example` rewritten by field (every `KX_*` key checked against the settings classes); frontend docs
regenerated (no API change); `tests/unit/test_no_removed_vendors.py` guards D42. `resource-usage-bench/` is excluded
from ruff (measurement scripts). Gate on Windows, no database: `ruff` clean, `mypy --strict` clean (182 files),
import-linter 3/3 kept, **434 passed, 264 skipped** (DB / Redis / WeasyPrint tests need the containers).

## 16 Nov. Verification on the local stack (DB tests, server stacks, voice, mail)

**Environment.** Python 3.14.10 via uv 0.13.7 (venv synced to the committed `uv.lock`: Twilio, Sentry, Langfuse
out, the four LiveKit plug-ins in; no dependency added). Docker Desktop 29.3 (WSL 2). Postgres 18.6 + pgvector and
Redis 8.2 from `make up`. Two laptop-only workarounds, nothing changed in the repo for them: the Windows
PostgreSQL 17 service owns :5432, so the compose Postgres was published on :5434 through a local override file;
WeasyPrint cannot load its GTK libraries on Windows (a wrong `libgobject` DLL from Tesseract on PATH: 44 PDF test
failures), so the suite ran in a Linux container like CI (Python 3.14.10, Pango, `redis-server`) on the compose
network, `KX_TEST_PG_DSN=postgresql://postgres:postgres@postgres:5432/postgres`. There is no D: drive on this
laptop: model caches went to `KX_MODELS_DIR=F:/kx-models`.

**Result: 699 passed, 0 skipped, 0 failed** (the 264 skipped DB / Redis / PDF tests now run); `ruff`, `ruff format`,
`mypy --strict` (182 files), import-linter 3/3 kept; `make stacks-check` 7/7 stacks; root compose with every
profile; shellcheck clean.

**Bugs found and fixed (with tests):**
* **The app could not start** (WP-V2-10): `open_checkpointer` passed `max_size=3` (1 for `kx migrate`) but no
  `min_size`, which psycopg_pool defaults to 4, so the pool refused to open in every api / worker / voice process
  and in `kx migrate`. Now `min_size=1` (`kx/agents/memory.py`). Caught by `test_app_smoke` and
  `test_quotation_waits_durably_and_resumes`.
* **Beat never ran two jobs** (WP-V2-06, -10): `automation.mail_poll` (buyer replies + bounce reports, D44,
  every 30 s) and `app.retention` (D48 nightly prune / partitions / archive, now 03:11 Dubai) were registered in
  the worker but missing from `arifaa_pack/schedule.py`. Caught by the smoke test's timetable check.
* **Email never worked against a real Stalwart** (WP-V2-06), two bugs in `channels/stalwart.py`, found by driving
  the app's own `JmapClient` / `StalwartSender` / `MailboxPoller` against `make up-mail`: (1) Stalwart answers
  `/.well-known/jmap` with 307 → `/jmap/session` and the shared httpx client does not follow redirects, so every
  send and poll failed on a non-JSON body; (2) the session's upload / download URLs are absolute templates on the
  container's hostname, and rewriting the host with `httpx.URL` percent-encoded `{accountId}` / `{blobId}`, so
  every upload went to a 404. New unit test `test_jmap_session_follows_the_well_known_redirect` (fails without
  the fix).
* **Stalwart data was outside every volume and backup** (WP-V2-11, -12): v0.14 keeps config, the mail store
  (accounts, mail, DKIM keys) and logs in `/opt/stalwart`, but the compose files mounted `/etc/stalwart` and
  `/var/lib/stalwart` (left empty), so the data sat in an unnamed volume and `volumes-to-r2.sh` backed up empty
  volumes. Now one named volume at `/opt/stalwart` in `compose.mail.yml` and `docker-compose.yml`; the backup
  copies `kx-mail_stalwart-data`. **Before the first server deploy only**; on a running server, copy the
  unnamed volume into the named one first.
* **`compose.app.yml` did not parse** (WP-V2-11): `env_file: [${KX_ENV_FILE:-…}]` is a YAML flow mapping inside a
  list; values quoted. Its CMS env file had no example: new `infra/server/stacks/env/pack-cms.env.example` (keys
  from the root `.env.example`); CI copies it; `make stacks-check` now sets the same dummy variables as CI (it had
  none, so it could not pass anywhere).
* **Telnyx gather on an unknown attempt** (WP-V2-07): a correctly signed URL for an attempt that does not exist
  answered "The manager is being alerted now" while nothing was escalated. `VoiceAlerts.record_digits` now raises
  `NotFound` (404). The test meant to check this had a no-op `.replace(...)`; it now asserts 404.
* Stale test: inbound email provider is `stalwart` (D44), not `ses`.
* Local compose: LiveKit `--dev` serves media on UDP 7882, which was not published (only TCP 7881 worked); added.

**Live checks on the laptop:**
* `kx migrate` (compose `migrate`) against fresh `pack_*` databases: exit 0, checkpointer tables created. The old
  local volume (11 Nov, un-prefixed DBs) was kept; the `pack_*` roles and DBs were added with
  `db_bootstrap.sh` (idempotent).
* **Voice profile** (`make up-voice`, free version): both images build; the speech server loads Whisper Small
  INT8 + Piper en/ar/hi/zh; round trip Piper → faster-whisper: English 0.6 s + 1.8 s, Arabic 0.5 s + 1.8 s, both
  transcripts right. The voice worker prewarms, registers with LiveKit, takes a dispatched room, resolves
  `stt=free:whisper tts=free:piper`, links to a test visitor and speaks the recording notice into the room
  (audio received). Not tested: a real browser call and a buyer turn through `AgentService` (no Claude key).
* **Mail profile** (`make up-mail`): local `sales@example.com` account; JMAP send through `StalwartSender`
  (Message-ID returned), `MailboxPoller` picks the message up once and the second poll returns 0 (`$kxdone`),
  `parse_inbound` reads it. Not testable here: the SES relay, DKIM, and SES feedback forwarding (OPEN #71).

**Notes, not changed:**
* `services/speech/download.py` has no timeout: one Piper voice download from Hugging Face hung at 0 bytes and the
  speech server stayed unhealthy until the file was copied from the bench cache. On the server, pre-seed the
  models volume or add a timeout + retry.
* First call per voice process: LiveKit reports the event loop blocked ≈ 1.2 s (container imports, botocore) and
  ≈ 0.7 s (OpenAI-compatible plug-in import); moving them into `prewarm` would remove that first-call delay.
* `docs/LOCAL_DEV.md` assumes drive D: (models, Docker disk); on this laptop Docker's disk is on C: (≈ 15 GB
  free) and models are on F:.

## 16 Nov (cont.). Embeddings, a real browser voice call, SigNoz, Phoenix

**Result: 700 passed, 0 skipped**; ruff, ruff format, mypy --strict, import-linter clean; 7/7 stacks.

**Knowledge search (D47), `make up-embed`, real code** (`HttpEmbedder` → TEI `cpu-1.8`, `KnowledgeIndexer`,
`KnowledgeBase.search`; scratch DB built by the app's Alembic revisions; 10 catalogue chunks in en / ar / hi / zh with
look-alike facts, 9 buyer questions):

| | BGE-M3 (server default) | Qwen3-Embedding-0.6B |
|---|---|---|
| TEI start / RAM | 49 s, 4.65 GiB (ONNX) | 24 s, 2.79 GiB |
| Right fact first | **9/9** (incl. "box *with* lid" vs "without") | **9/9** |
| Query (embed + SQL) | p50 159 ms, max 176 ms; 18 at once all answered | ≈ 230 ms |

Model switch: with `KX_PLATFORM__EMBEDDINGS=qwen3` and no re-index, the vector leg ignored every BGE-M3 chunk (no
mixed vector spaces); the real `kx reindex` (app image) re-embedded the 10 chunks in 9.5 s, then 9/9 again.
Fallback (D28): server down or over the 2 s cut-off → `kb.embedding_fallback` logged, no error, every answer "weak"
(the safe "team will confirm" + gap). **Finding:** the full-text fallback found **0/9** of these sentence questions:
`websearch_to_tsquery` needs every word and the trigram leg needs 0.6 similarity, so the lexical legs only help
keyword-style queries (decision needed, see the suggestions).
`kx` commands that build the container do not run natively on Windows (psycopg async + ProactorEventLoop in the
LangGraph checkpointer); they run in the Linux image, as on the server.

**Real browser voice call** (Playwright 1.55 + its Chromium + livekit-client 2.15.7, on the compose network, fake
microphone = a Piper WAV): the page called `POST /v1/public/sessions` (voice consent) and `/voice` like the website
(CORS allowed via `KX_APP_CORS_ORIGINS`), joined over WebRTC (ICE connected 0.2 s), published the mic; the agent joined
at 1.8 s. The visitor heard (transcript of the browser's own recording): *"… This conversation is recorded for
quality and to prepare your quotation. Let me check with our sales team."* The worker transcribed the visitor ("…
paper cups for coffee shops, I need about 20,000"), ran the graph, Claude failed (no key here) → safe reply + hand-over,
spoken by Piper. Warning seen under the laptop's load: Silero VAD 1.9 s behind real time.

**SigNoz** (official compose of tag v0.129.0, the last with compose files): app → OTLP/HTTP → collector → ClickHouse
verified: `queuelagseconds` from the real `kx-worker` (Beat heartbeat), `vendorswitch` (field email) and `spendcap`
(85 %) through `kx.core.metrics`, labels `service.namespace=pack`. Found: the collector opens 4317/4318 only after the
first admin account exists (OpAMP); SigNoz has moved to the Foundry installer; the app creates no HTTP / job spans.
Written into `infra/server/README.md` §5 and `docs/ARCHITECTURE.md` §8. Running the downloaded `foundryctl` binary was
blocked by the permission check, so Foundry itself is not tested.

**Phoenix** (server `compose.obs.yml`, pinned `version-12.9.0`): one model call through `kx.agents.tracing.Tracer`
stored as a span in project `kairox`, buyer phone and email masked (`+971*****67`, `s***@example.com`).

**Fixed (with tests):**
* **Phoenix's database could never start on the server** (WP-V2-11): `compose.obs.yml` mounted the `pgvector:pg18`
  volume at `/var/lib/postgresql/data`; Postgres 18 images refuse that (crash loop). Now one mount at
  `/var/lib/postgresql`, verified healthy.
* **Voice processes never exported metrics** (D46): only api and worker called `init_telemetry`, so a mid-call STT /
  TTS fallback's `VendorSwitch` was dropped. `voice_worker.prewarm` installs it (seen live: `telemetry.installed
  component=voice`); test `test_voice_processes_install_the_otlp_exporter` (fails without the fix).

**Bench (resource-usage-bench) re-read against today's code:** fixed since 14 Nov: Claude temperature, voice pickling,
voice LLM, WhatsApp 500, heartbeat stdout, embedding timeouts, pool sizes / worker concurrency, TEI `cpu-1.8` flags,
pruning, SafeLine instead of BunkerWeb. Still open: the voice container is built on each process's first call (not in
`prewarm`); free CPU speech-to-text on the server is unmeasured (OPEN #72; Whisper Small INT8 took 1.8 s per 4–5 s
clip on this laptop, the bench's large-v3-turbo ≈ 13 s); the bench tested Stalwart **v1.1** (data in
`/etc/stalwart` + `/var/lib/stalwart`) while the repo pins **v0.14** (data in `/opt/stalwart`): the mount must follow
the pinned version.

**`docs/Architecture-and-System-Design.docx` updated** (58 pages, schema-validated, rendered and checked): new
"16 November 2026 update" section at the front (platform changes, what was run, what was fixed, what is still open);
Figure 1 redrawn for the dedicated server; stale AWS / Terraform / Twilio / Postmark / Better Stack passages corrected
in §1.3–§10.5; a "Status 16 Nov" row on every defect. Re-checked defects of that guide: D1 resolved by the server
design, D2 fixed; **still open: D3** (price guard passes "I can do 450" and "QAR 500"), **D4** (an email-code session
can re-enrol TOTP), **D5** (reporting role reads every crm table), **D6** (no sweep for messages stuck in `sending`),
**D10** (LOST leaves approvals and grants live), **D12c** (`release.yml` does not wait for CI); D7–D9, D11, D12a/b not
re-checked.

## 17 Nov. Architecture-guide defects D3, D4, D5, D6, D10, D12c fixed; voice first-call delay

**Result: 736 passed, 0 failed**; ruff, ruff format, mypy --strict (184 files), import-linter 3/3. Every fix has a test
that fails without it.

* **D3 price guard** (`kx/core/price_guard.py`): (1) Gulf currencies QAR, OMR, KWD, BHD (codes, short forms, Arabic
  abbreviations) and "riyal(s)"; an amount in a currency not on the quote is a violation. (2) A whole number with no
  currency, keyword or decimals is a price when an offer phrase ("can do", "offer", "go down to", "final", "only" …)
  precedes it in the same clause and no noun follows it. "I can do 450 for you", "Our final offer is 450.", "QAR 500
  total" are now blocked; "Only 3 colours", "in 12 working days", "20000 pieces", "The MOQ is 10000" still pass.
  Checked on the 241 real AI texts (fixed phrases + every eval-scenario line): **no new false alarm**. 14 spec cases.
* **D4 authenticator** (`kx/crm/services/auth.py`, `api/auth.py`): replacing an ACTIVE authenticator needs a TOTP
  sign-in (an email-code session gets 403); the replacement is journalled and the user is emailed. First enrolment
  and lost-phone recovery (admin `reset_mfa`, then enrol) are unchanged. DB test.
* **D5 reporting role** (migration `crm_0013`, `db_bootstrap.sh`): no more blanket SELECT or default grant on future
  tables. Denied: credentials and tokens, cost / markup / freight cost, plumbing; column-limited: minimum price and
  ladder size on price tiers and quote tiers, minimum discount on categories, before/after values of the audit trail;
  the rest allowed by explicit list. The bootstrap no longer re-grants all tables (it re-runs on every deploy).
  Verified on the local `pack_crm` with the migration run as the owner role, like the server. A test fails while a
  crm table is unclassified (rule in `docs/DATABASE.md` §6).
* **D6 stuck sends** (migration `automation_0008` adds `outbound_messages.sending_at`; `jobs.expire_stuck_sending`
  in the 5-minute requeue job): a row sending for over 15 minutes becomes `failed` / `unknown:stuck_sending`, the
  `OutboundStuck` metric counts it (SigNoz rule `outboundstuck > 0`), and the CRM tells the salesperson to check the
  conversation (timeline + staff notice) without touching the buyer's phone status. **Never resent automatically**
  (the provider may have delivered it).
* **D10 LOST** (`kx/crm/services/deals.py`, `quotes.py`, automation `handlers.py`): closing a deal as LOST, in the same
  transaction, cancels its open approvals (they can no longer be decided), declines its open change requests and
  revokes unused send grants (counts in the audit row); `revise_quote` refuses a LOST deal; automation cancels the
  queued follow-ups on `deal.stage_changed` → LOST. **Not changed on purpose:** the AI on a LOST deal (the router lets
  only the concierge re-engage a returning buyer; it cannot state a price).
* **D12c release** (`.github/workflows`): `ci.yml` is also a reusable workflow; `release.yml` runs it first and builds
  / deploys only after it passes. Structure checked by parsing; **actionlint could not be run here** (blocked by the
  permission check) and the chain is first proven by a real tag on GitHub.
* **Voice first call** (`arifaa_pack/voice_worker.py`): `prewarm` now also imports the container modules and the
  speech plug-ins. Live browser call: agent joined after 1.2 s (1.8 s before); the first call's import stall fell from
  ≈ 1.9 s to 0.1 s.

**Bench suggestions not done (need a decision or a dependency):** looser full-text fallback (more answers but may
return a wrong fact), HTTP / job traces (two OpenTelemetry instrumentation packages), building the whole container in
`prewarm` (needs the job's event loop), free STT capacity on the real server (OPEN #72), Stalwart version.

## 17 Nov (continued). Monitoring live in SigNoz, Stalwart v1.1.1, D7–D12 re-check, Groq / Gemini fallback bench

**Result: 755 passed, 0 failed** (Linux container, PostgreSQL 18 + pgvector, Redis); ruff, ruff format, mypy --strict
(184 files), import-linter 3/3. Dependencies added with approval: `opentelemetry-instrumentation-fastapi` and
`-celery` 0.66b2 (lock also pulls `opentelemetry-instrumentation`, `-asgi`, `-util-http` 0.66b2, `asgiref`).

### Defects from the architecture guide (answers from the client)

* **D7 (manager approves):** a manual quote with a catalogue product, or a revision of a line outside every tier, is
  now a `special_price` approval: the manager decides first. Custom items with no catalogue product stay with the
  salesperson. 3 DB tests (`test_hand_priced_db.py`).
* **D8 (AI side only, "nothing more"):** the injection flag and knowledge gaps store masked text; anonymising a
  contact deletes its knowledge gaps, empties its guard details and clears the deal AI summary. CRM audit values,
  timeline rows and quote PDFs are kept (business record).
* **D9:** on the job's final attempt a failed buyer turn still sends the safe reply (same idempotency key as a normal
  reply, never twice) and pauses the AI with reason `exception`. 2 DB tests.
* **D11 re-checked, no code change:** the events without a consumer are informational; PRICE_STALE exists only in
  cost mode (v2, off). **Opt-out timing settings are read when a process starts: restart api / worker / voice after
  changing them.**
* **D12(a) (only the MD manages MD):** creating, editing, deactivating or resetting an MD account needs the MD; nobody
  changes their own role. **D12(b):** one app per project (v2 design); `company.yaml` letterhead filled from
  arifapack.com for now (ARIFA PACKING & PACKAGING LLC, Al Jurf Industrial Area 2, Ajman, +971 6 748 5384,
  info@arifapack.com). **The VAT TRN is still `REPLACE`: production refuses to start until it is filled in.**

### Monitoring: traces, logs and server monitoring, tested live against SigNoz v0.129.0

* **Traces:** every API request (`/healthz*` excluded) and Celery publish / run spans; Beat → `apply_async` →
  `kx.run_job` is one trace; Claude calls appear as `anthropic.messages.create` spans with metadata only (no prompt).
* **Logs:** structlog lines go to SigNoz after the PII mask, with the trace id of their request or job, plus
  `exception.type / message / stacktrace` (masked) for `log.exception`. Library warnings / errors too.
* **Server:** `infra/server/signoz/otel-collector-config.yaml` (SigNoz's file + hostmetrics, docker_stats, filelog) and
  `compose.signoz-overrides.yml` (mounts, `kx` network, OTLP on 127.0.0.1 only). Every stack's logs carry the compose
  service name; app containers are labelled `kx.logs=otlp` and skipped by the file reader (checked: 0 duplicate lines).
* **Live test:** three website chats with no Claude key. In ClickHouse: HTTP spans with status codes (201, 200, 401,
  404 and the 500 below), job traces, 35 app log lines with trace ids, `system.*` and `container.*` metrics for all 13
  containers, Postgres / ClickHouse / collector logs by name.
* **Found and fixed on the way (each with a unit test):**
  1. Every log timestamp was masked as a phone number (`20*****17T13:19…`): the mask ran after the timestamp.
  2. Deal ids and dates inside log values were half-masked (`01a1e9b0-…-b8*****65c9cc247`), so a deal could not be
     found from its logs. UUIDs and real ISO dates are now left alone; a phone typed like `0501-23-4567` is still
     masked.
  3. With console logs (`KX_LOG_JSON=false`, local dev) any `log.exception` raised TypeError and killed the request:
     the visitor's connection dropped instead of getting the safe reply.
  4. Celery's copy of stdout (`celery.redirected`) would have been forwarded a second time.
* Seen in SigNoz, not changed: with no active MD user, a hand-over cannot pause the AI (`no active MD user is
  configured`). Production always has the MD from the first-run setup; keep one active.
* Docker Desktop cancels some `docker_stats` calls (a few container points missing); recheck on the server.

### Stalwart v1.1.1 (newest stable, released 16 Nov), pinned and tested

* v1 is a rewrite: new database layout (no in-place upgrade from v0.x), `/etc/stalwart/config.json` +
  `/var/lib/stalwart`, settings managed over JMAP (`x:` objects) or the web wizard. Our app uses only standard JMAP,
  which worked unchanged.
* Tested locally with the app's own `JmapClient`, `StalwartSender`, `MailboxPoller`: send, inbox poll (second poll 0),
  and relay of an external message through a smart host that **requires STARTTLS and SMTP AUTH (as SES on 587)**:
  delivered, signed with **both RSA and Ed25519 DKIM**. SES setup = a `Relay` route `ses` (host
  `email-smtp.<region>.amazonaws.com`, 587, STARTTLS, user + password from env `SES_SMTP_PASSWORD`) and the outbound
  strategy `if is_local_domain(rcpt_domain) then 'local' else 'ses'` (steps in `compose.mail.yml`).
* **Bug found and fixed:** v1 keeps a record of every JMAP submission and refuses new ones at `maxSubmissions` (500):
  after 500 emails every send failed with `overQuota` and was retried forever. Reproduced with the cap at 10. The
  sender now deletes finished submission records on `overQuota` and resubmits the email already in Sent (never a
  second copy); deleting does not cancel a queued delivery (3 of 3 delivered after an immediate prune). Unit test.
* Files: `compose.mail.yml` (v1.1.1, two volumes, `init`, `KX_SES_SMTP_PASSWORD`, `KX_STALWART_RECOVERY_ADMIN`),
  `docker-compose.yml` (new local volumes `stalwart-v1*`; the old v0.14 volume is left untouched), backup script (both
  volumes), `env/pack.env.example`.

### Fallback bench: looser full-text search, Groq / Gemini free tier (`resource-usage-bench/docs/LLM_FALLBACK_RESULTS.md`)

* **Knowledge search with the embedding server down:** today's fallback (every word must match) answered **2 of 16**
  questions (only "we don't sell that"); an any-word version found the right product for **13 of 16**, the wrong one
  first twice. The answers built from it were right 14–15 of 16 with **no wrong product fact in 48 answers** (three
  models): the model answers only from the facts and declined or used the right chunk lower down.
  **Recommendation: strict first, any-word only when strict finds nothing. Implemented 18 Nov** (`knowledge.py`
  `_ANY_WORD_SQL`, DB test): the real search now answers 13 of 16 with the embedding server down (was 2 of 16).
  Chinese is not split into words by the `simple` text search; only the trigram leg can find it.
* **Free-tier backup model: not recommended.** Gemini 3.8 Flash (the standby named in the code) allows 20 requests a
  day per model (the bench hit it); Flash-Lite answered well but took 4–16 s with "high demand" errors. Groq
  (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`) was fast (0.15–0.5 s) and clean on all 7 price tricks, but its free
  limit is 8,000 tokens a minute (one or two real agent turns) and it returned "over capacity" once. Free Gemini
  terms let Google use the content (buyer messages, PDPL). For a backup, use a paid tier and run the 17-scenario eval
  suite live first (needs `langchain-openai` or `langchain-google-genai`).
* The Groq and Gemini keys were used from the environment only and are in no file. **Revoke both keys** (they were
  pasted into the chat).

**Still open:** VAT TRN for the letterhead; Stalwart v1 setup on the server (wizard,
`ses` route, outbound strategy, raise the 25-per-hour throttle); container metrics recheck on Linux. (The updated architecture guide replaced
`docs/Architecture-and-System-Design.docx` on 18 Nov.)

## 18 Nov. Product workbook: one Excel file for products, prices and website details

Client decisions (18 Nov): staff keep the catalogue in **one workbook**; one upload updates the CRM (prices,
tiers, MOQ, delivery days) and the CMS (product details only, **as drafts**: a manager previews and publishes);
English only; upload by manager / MD / admin (MFA); price changes need no approval, logged, the MD sees them.
Workbook is the master; small text / photo edits stay possible in the CMS.

* **Service** `kx/crm/services/workbook.py`: sheets *How to fill*, *Products*, *Price tiers*, *Categories*.
  Download = today's catalogue filled in. Upload = **preview** (every change old -> new, every error by sheet /
  row / column, warnings) -> **apply** (all or nothing; refused with 409 if the catalogue changed since the
  preview). A blank cell keeps the value, `-` clears it, a missing column or product changes nothing; a product
  in *Price tiers* gets those rows as its next price-list version only when they differ; prices with a currency
  in any text column are refused (they go to the website). Rules that are new (code format, delivery days,
  prices in text) are checked on new or changed values only, so a freshly downloaded file always uploads back.
  Quotable = has prices and is active.
* **API** `kx/crm/api/catalogue_workbook.py`: `GET /v1/catalogue/workbook`, `POST .../preview`,
  `POST .../apply?token=`. Uploads appear in the price-list history (`catalogue.workbook_applied`).
* **CMS drafts**: event `catalogue.product_content_changed.v1` (payload has no price field) -> job
  `app.cms_product_draft` -> `PayloadProductWriter` (Payload REST, `?draft=true`, `_status: draft`; category
  created as a draft if missing; specs merged; photos, rich text and SEO never touched); the CMS id is written
  back to the CRM product. Without `KX_APP_CMS_API_KEY` the job is skipped with a warning.
* **Docs**: `CRM_API.md` §5.1 (screen flow for the CRM developer), `CMS.md` §5 (fields and calls the CMS
  developer must support; the API user now needs create / update on drafts) and §2 (webhook `spec` keys);
  OpenAPI regenerated.
* Tests: 11 planning rules (unit), 3 database round trips (download -> upload unchanged = no change; apply
  creates product, category, tiers and one price-free CMS event; dash clears / blank keeps; stale preview and
  file errors refused), 2 CMS writer tests. **Full suite 771 passed, 0 failed**; ruff, mypy --strict (186
  files), import-linter clean.
* **Mistake made and repaired:** a `ruff --fix --select I001,RUF100` run treated every other `# noqa` as
  unused and removed 120 of them across the repository (with their explanations). All were restored from git
  HEAD, from the source copy in the 17 Nov app image and from this session's history, and checked word for word
  against those sources (0 mismatches). Lesson: never combine `--fix` with a narrow `--select`.

## 18 Nov (continued). Editable message texts and versioned WhatsApp templates

Client decisions: the manager edits (the MD may too and sees every change) the AI's fixed phrases, the buyer
messages that carry quotes and summaries, and the staff alerts; **English only**, the AI translates the buyer /
AI texts into Arabic, Hindi, Tamil, Chinese and Sinhala; WhatsApp template edits must never stop a live
template; manager, MD and admin edit templates. Opt-out confirmations, the opt-out questions and the
call-recording notice stay **not editable** (legal wording).

* **Catalogue** `kx/core/texts.py`: 37 texts (12 AI phrases, 13 buyer texts, 12 staff alerts) with their
  built-in wording (word for word as before; existing Arabic kept), placeholders and a note. Lookup: edit in
  that language -> built-in in that language -> edited English -> built-in English; a broken edit falls back to
  the built-in. Checks on every edit and translation: same placeholders, no amount with a currency, not empty,
  max 2,000 characters.
* **Wired**: `DefaultPromptStore.phrase` (every AI phrase), `pdf.quote_message` / `open_to_discuss` (only lines
  that exist in the buyer's language) / summary caption, labels and email subject, staff alerts in
  `automation/handlers.py` and `alerts.py`.
* **CRM**: table `crm.message_texts` (migration `crm_0014`, readable by the reporting role), service
  `services/texts.py`, API `GET /v1/texts`, `PUT /v1/texts/{key}`, `POST .../reset`, `GET .../history`,
  `POST /v1/texts/translate-missing`. Every change is in the audit trail.
* **Run time**: each process loads the edits at start and every 30 s (`arifaa_pack/texts_sync.py`); event
  `texts.text_changed.v1` -> job `app.translate_text` (Claude FAST tier) stores a translation only for the
  current English version and only if it passes the checks; until then a language keeps its previous text.
* **WhatsApp templates** (migration `automation_0009`): **bug fixed** — an edit used to overwrite the approved
  template and set it back to `submitted`, so that message stopped until Meta approved. Now an edit of the live
  version is a new version submitted under its own name (`quote_ready_v2`); the approved one keeps sending;
  approving the new one supersedes the old (history kept). Email templates go live at once with history.
* Docs: `CRM_API.md` §5.2 (texts screen, template versions). Tests: 11 unit (lookup, checks, AI / staff wiring),
  3 database (edit -> live -> translate with refused bad translations -> history -> reset; stale translation not
  stored; staff texts English only), template versions (WhatsApp and email). **786 passed, 0 failed**; lint,
  mypy --strict (192 files), import-linter clean.

## 18 Nov (continued). Editable company details (letterhead, logo, bank details)

Client decision: admin, MD and manager change the company details printed on quotes without a developer.

* Settings row `company.profile` (migration `crm_0015`): name, address, TRN, phone, email, logo (PNG / JPEG,
  max 200 KB, type checked by its first bytes) and bank {account name, bank, IBAN, SWIFT}. Checks: TRN 15 digits
  (spaces allowed when typed), IBAN checksum (stored in groups of four), SWIFT 8 / 11, email, phone. An empty
  field prints the `company.yaml` value. Settings history, audit and event come with every change.
* `kx/crm/services/company.py`: quotes, Requirement Summaries and the hand-over signature use the current
  letterhead (30 s cache); quotes already sent keep their PDF. The quote PDF now prints the logo and a "Bank
  details" block (only when set); the summary prints the logo.
* **Payment-fraud protection:** any change of bank details alerts the MD and the manager at once (staff notice)
  and is audited with the IBAN masked.
* The production start-up guard (D12b) now checks company.yaml **combined with** the CRM details: entering the
  TRN in the CRM is enough.
* API `GET/PATCH /v1/company`, `PUT/DELETE /v1/company/logo`; `CRM_API.md` §5.3.
* Tests: 10 unit (checks, fallback, the quote prints logo and bank only when set), 1 database (printed details,
  history, alert only on a bank change, IBAN masked, a wrong IBAN refused). Found by the tests and fixed: a TRN
  typed with spaces was refused; the alert showed " 456" instead of the last four IBAN digits.
  **797 passed, 0 failed**; ruff, mypy --strict (195 files), import-linter clean.

## 18 Nov (continued). Automatic daily FX rates

Client decision: automatic rates (the UAE Central Bank has no machine-readable feed). `kx/crm/services/fx.py` +
job `crm.fx_rates` (06:05 Dubai) + `OpenRatesFx` (open.er-api.com, free, no key; pluggable `FxSource`).
Currencies: GCC, USD / EUR / GBP, INR, PKR, LKR, CNY, plus any mapped in `quote.currency_by_country` or already
stored. **Rules:** a manager's rate for that day is never overwritten; a move above 10 % is not stored and the
manager is alerted (with missing currencies); a failing source leaves quotes on the latest rate, dated on the PDF.
`KX_APP_FX_RATES_AUTO=false` switches it off. `CRM_API.md` §5.4. Tests: adapter (AED per unit, failures raise),
database (stored and used by quotes, manual kept, EUR +21 % refused with an alert, missing reported).


## 18 Nov (continued). Gemini 3.8 Flash standby

Client decision: when Claude is down, Gemini 3.8 Flash answers. Dependency added with approval:
`langchain-google-genai==3.2.0` (kx-agent-framework; lock also adds google-ai-generativelanguage, google-api-core,
google-auth, grpcio-status, proto-plus, pyasn1, pyasn1-modules, filetype). `GeminiApiProvider` in
`kx/agents/models.py` (thinking level from the tier's effort); `_model_router` appends it after Claude with
`KX_PLATFORM__LLM_STANDBY=gemini` and refuses to start without `KX_APP_GEMINI_API_KEY` (a **paid** key: the free
tier allows 20 requests a day, measured 17 Nov). It answers inside the same guards as Claude. New command
`kx evals --vendor gemini` runs the 17 eval scenarios live against one vendor (exit 1 on any failure): run it with
the paid key before switching the standby on. Test: the chain is Claude -> Gemini only when switched on.
**803 passed, 0 failed**; lint, mypy --strict (196 files), import-linter clean.

## 18 Nov (continued). AI translation check (client decision: AI first, then a translator / Arifa person)

All 133 non-English strings in the code were read (`docs/translations/Translation review 18 Nov.xlsx`, 63 review
rows + texts not yet translated + matching words).

* **Price guard gap found and fixed:** grammatical Arabic puts the "-an" ending on the currency after numbers such
  as 11-99 ("٥٠ درهماً للقطعة", "50 ريالاً"): these unapproved amounts were **not detected**. Hindi, Chinese,
  Tamil and Sinhala native currency names (दिरहम, रुपये, 迪拉姆, திர்ஹம், ඩිර්හම් ...) were not either. Added
  (only unambiguous currency words); compared old vs new guard on the 114 real AI texts: **0 differences** (no new
  false alarm). 12 spec tests (9 currencies detected, 3 quantity / day sentences in Arabic, Hindi, Chinese stay
  clean).
* **Arabic grammar fixed** in built-in texts: "ستصلك عرض أسعار" -> "سيصلك" (change request), "ستصلك على
  واتساب" -> "سيصلك" (summary), "دفع مقدم" -> "دفعة مقدّمة" (quote message and default clause).
* **Suggestions for the reviewer** (not applied): smoother manager-60 and open-to-discuss Arabic; the Arabic
  recording notice omits the company name (legal: lawyer to approve); Sinhala opt-out confirmation needs the
  object form "ඔබව"; Chinese and Hindi wording closer to the English; the Arabic validity clause is right for 3-10
  days only (default 7). Missing Tamil / Chinese / Sinhala stop words listed with proposals (OPEN #42).
* Hindi, Tamil, Chinese and Sinhala versions of the editable texts are produced by the AI in the CRM
  ("Translate all missing") once the Claude key is set, then reviewed on that screen.
* **815 passed, 0 failed**; ruff, mypy --strict, import-linter clean.

## 18 Nov (continued). Deployment preparation

* `docs/GO_LIVE_CHECKLIST.md`: one ordered list for launch on arifapack.com: accounts to get (server,
  Cloudflare, Claude, paid Gemini, Meta, SES, Telnyx, Turnstile, UptimeRobot, Arifa's TRN / bank / logo), DNS
  records, server deploy order (SigNoz with our override, Stalwart v1.1.1 steps), the 15 WhatsApp templates to
  submit to Meta, data loading in the CRM, live tests, go-live day.
* `kx first-run --md-email … --md-name … --admin-email … --admin-name …`: checks each database is at the code's
  head (new `migrations.status`), creates the MD and the admin if missing (one-time passwords printed once),
  flags letterhead fields still missing (TRN) and prints the platform matrix; idempotent. **Run for real** on the
  local stack: it found `crm_0013` / `automation_0008` behind, `kx migrate` applied `crm_0014`, `crm_0015` and
  `automation_0009` to databases that already hold data, then first-run created both users and a second run left
  them alone. (On Windows `kx migrate`'s checkpointer step times out: psycopg async needs the selector event
  loop; the servers run Linux.)
* `pack.env.example`: `KX_PLATFORM_PLAN=free` (client decision), FX and Gemini standby notes, ops alert address.
* **815 passed, 0 failed**; ruff, mypy --strict (196 files), import-linter clean.

## 19 Nov. Round 2: security and infra fixes, quote polish, message merge, cleanup, restructuring, re-test

Client decisions of 19 Nov: M6 website ≤ 30 % of the daily AI budget; M7 layered price guard; M8 unverified mail
kept, flagged and silent (no auto opt-out, no auto-link, manager and salesperson alerted); TRN stays a placeholder.

* **Security review M2–M8, L1–L8** (`fix/live-test-defects`):
  - M2: CORS split, credentials only for the CRM; the website reaches only `/v1/public/*`.
  - M3: sign-in limits per IP and per account, the per account + IP lock and an account-wide backstop.
  - M4: no spreadsheet formulas in exports.
  - M6: website AI sub-cap and global / IP limits.
  - M7: numbers written in words are caught by the price guard.
  - M8: SPF / DKIM / DMARC from Stalwart's `Authentication-Results`.
  - L1: access tokens end with their sign-in session.
  - L2: body-size cap.
  - L3: salesperson company scope.
  - L4: Admin / IT off deals; exports limited to products.
  - L5: Telnyx signature required.
  - L6: quiet reset timing.
  - L7: one-time password enforced.
  - L8: valid time zones and language tags.
* **Defects and infra:**
  - D-8: circuit breaker on the query embedding.
  - The deal's salesperson updates the order status (SRS §5 step 14).
  - Infra review M1–M16: CI pinning and digests, image scan, stack limits, CrowdSec socket proxy, backups, WAL-G, graceful shutdown, worker recycling, the PDF renderer's CSP.
  - Monitoring gaps: worker health, trace ids on errors, Beat telemetry.
* **Buyer-facing:**
  - Quote email / PDF: no "Hi Customer", a filled "To" block, AI replies titled "Re: <subject>".
  - Quick WhatsApp / email messages within 8 s get one AI answer.
* **Cleanup:**
  - 7 indexes added and 1 duplicate dropped (`crm_0016`, `automation_0010`, `agents_0005`; `docs/DATABASE.md` §7).
  - Exports and workbook parsing moved off the event loop.
  - Dead code and duplicated blocks removed; `get_or_404`; shared role aliases.
* **Architecture (ADR-0001, branches `arch/phase0-tooling` and `arch/slices`):**
  - `kx map` and `docs/FEATURE_MAP.md` (CI), CODEOWNERS, PR template, ADRs.
  - CRM in 22 feature slices plus a public surface (`kx/crm/__init__.py`); 3 automation slices.
  - 10 import contracts, with baselines that may only shrink.
  - OpenAPI byte-identical and `kx map` path-only on every move.
  - Details: `docs/arch/REPORT.md`, `docs/arch/PROGRESS.md`.
* **Re-test** (`live-test/TEST_REPORT.md` §15):
  - 991 tests pass.
  - API matrix: 0 reachable without a token, 0 server errors.
  - Security probes: 43 / 43. Business flows with the real AI: 31 / 31.
  - Live checks pass: M8, and one real quote email to Gmail.
  - Load at 10 / 30 / 50 users: ≥ 98 % of WhatsApp replies within 60 s, 0 unanswered.
  - Six problems found and fixed:
    - an admin unlock now also lifts the per-IP lock;
    - a known IP skips the per-account sign-in limit (lock-out DoS);
    - logout ends the token's session at once;
    - a NUL character now gets 400 instead of 500;
    - security headers on every answer; no API docs in production;
    - a company's customer type now gets 422 instead of 500.
* **Tester pack** (branch `docs/tester-pack`): Postman collection and environments generated from the code (117 operations, 20 negative tests); the Word guide `docs/testing/TESTER_HELPER.docx`.

## 19 Nov (continued). Website AI + CMS: the CMS package, the site import, the ERP items (WP-C0, C1, C2, C9)

Branch `feat/website-ai` (from `docs/tester-pack`), one commit per WP, plan `docs/V1_CHANGE_PLAN.md` (D54–D61).

* **WP-C0:** `docs/frontend` and `docs/testing` merged into `docs/handoff/`. One generator, `make handoff`,
  writes the API docs, the OpenAPI files and one Postman collection per package.
* **WP-C1:** `packages/kx-cms` (`kx.cms`, its own database `cms`). Drafts, publish, versions and restore;
  media on R2; preview tokens; the site manifest; public `/v1/content/*` and admin `/v1/cms/*` APIs;
  website revalidation (HMAC); the content-editor role. No prices in any content (`kx.core.no_prices`).
* **WP-C2:** `kx content import-site` loads the current website (8 families, 78 products, pages with their
  section ids, 7 tour chapters, 7 stations, synonyms, Arabic): 128 documents, idempotent.
* **WP-C9 (D61):** Arifa's ERP stock list in the CRM.
  - `kx catalogue import-erp <file> [--dry-run]` and `POST /v1/catalogue/erp-import`. The ERP export is
    read as it is: no item codes, the header repeated on every page, thousands commas.
  - Every row is kept. Packing material, raw material and scrap are marked not sellable, never quoted and
    never sent to the CMS. Each item keeps its ERP category, description, packing ("1*1000 PCS",
    "1*1.400 KG"), measure (pcs, kg, carton, packet) and closing stock. Its CRM code is generated from
    description + packing (`8325-ALUMINIUM-CONTAINER-1X1000-PCS`), so the same file updates the same items.
  - A CMS publish no longer creates CRM products. It remembers the website product and links the ERP
    items that fit it (model number; "30 cm" + the family word; RETAIL = the self range; the CMS field
    `erp_match` where the site's ref differs, e.g. the trade pots XS–XL). A tie or no fit is left for the
    salesperson (`PUT /v1/catalogue/products/{sku}/website-link`). On the pasted sample, 13 of 13 sellable
    rows link correctly; the one item the site does not show (1065) waits for the salesperson.
  - `GET /v1/catalogue/website-products/{id}/variants` and `CrmGateway.product_variants`. The AI gets each
    variant's packing, measure, availability as a word (in stock / limited below the
    `stock.limited_below` setting / made to order) and the quantities where better pricing starts. It never
    gets an amount. Container + lid are two variants, so two quote lines.
  - Opt-ins (D59, CRM part of WP-C6): `ContactPatch.whatsapp_opt_in` / `email_opt_in` write `consents`
    rows with the words the buyer saw and where.
  - Migration `crm_0018`. Tests: `test_erp_variants.py` (the pasted ERP rows), `test_catalogue_db.py`
    rewritten for variants.
* **WP-C3 (D55, D57, D58, D59): Website API v2** (`kx/agents/website/`).
  - `MessageIn.context` (`SiteContext`: page, family, product, section, enquiry list, text or voice) and
    `MessageOut.actions` (at most 3; each has an intent id, its layer and its resolved EN / AR path).
    The visitor's latest place is saved on the visitor row (`agents_0006`).
  - The instant resolver runs before the agent: a clear "show me kitchen foil" sends `show_family foil`
    without waiting for the model. Every action is checked against the site manifest, and the same intent
    is sent once.
  - `Accept: text/event-stream`: `action` events first, then the reply in sentence `delta`s, then `done`
    (an `error` event on failure). The deltas come after the whole reply passed the price guard. Token-by-
    token streaming with a guard per sentence is still to do.
  - One thread per visit, `web:{session_id}`, for chat and voice (D58). The voice token metadata carries
    `session_id`.
  - `POST /sessions/{id}/events`: the place is saved. Nudges come only after the visitor's first message,
    at most 3 a visit and 30 s apart: a product open for 20 s, an enquiry-list add (with the contact card
    when no phone or email is known yet), 45 s idle on Contact. Fixed English and Arabic texts (no model
    call), quiet while a salesperson has the deal.
  - `POST /sessions/{id}/contact`: the chat's contact card with the WhatsApp / email opt-ins and their
    wording (D59).
  - `POST /enquiries` (CT-01, replaces `mailto:`): the desk's own field names, a session token or
    Turnstile. `CrmGateway.website_enquiry` opens a `web_form` deal (or joins the visit's deal), applies the
    contact rule D-4 and the opt-ins, saves the requirement and an English-labelled note, then assigns the
    salesperson (DEAL_ASSIGNED alert) even when some §5 fields are still missing.
* **WP-C4 (D55, D56, D61): the agent drives the site and works as a team** (`kx/agents/tools/site.py`).
  - Site tools, website channels only: `show_family`, `show_product`, `go_to_page`, `start_factory_tour`,
    `add_to_enquiry_list`, `fill_enquiry_desk`, `ask_for_contact`. Each action is checked against the site
    manifest, sent once (intent id) and sent to the browser at once, so the page moves while the reply is
    written.
  - On every channel: `find_products` (the site manifest; ids, names, refs, packing, never a price) and
    `product_variants` (D61: packing, availability words, quantity breaks, never an amount).
  - Specialists (D56): `ask_product_specialist`, `ask_manufacturing_specialist`. Fast-model calls that see
    only approved facts, answer the assistant (not the buyer), may run together, and are metered on the
    same run. The buyer only sees the assistant's reply, which the price guard checks.
  - The prompt carries the visitor's page and a short website guide (show what you talk about; give value
    first; the contact card once; WhatsApp / email only with the visitor's yes). Call limits 10 model / 14
    tool calls.
  - Router words per client (`TopicWords`); the app passes Arifa's aluminium-packaging words in EN / AR
    (`arifaa_pack/topics.py`). Fixed on the way: the Arabic price word كم matched inside عندكم ("do you
    have"), so "do you have containers?" in Arabic counted as a price question.
  - Navigation eval (`kx/agents/evals/site_nav/cases.json`, `tests/integration/test_site_nav_eval.py`): 65
    cases on the real site imported into the CMS (50 moves, 15 that must not move). Result: 0 wrong moves,
    0 missed. It led to scored page / section matching (a named page wins; Home loses a tie), Arabic section
    keywords and page names in the manifest. The cases go to the website as
    `docs/handoff/vectors/site-nav.json`.
* **WP-C5 (D55, D57, D58): voice does everything chat does** (`kx/agents/voice/bridge.py`).
  - A call runs the visit's own website turn (`WebsiteTurns.turn`): the instant resolver moves the page on
    the final speech-to-text words before the agent starts; the agent's site tools move it again while it
    answers; the reply is checked by the price guard and once more before text-to-speech.
  - On the LiveKit data channel: `kx.site.actions` (page actions), `kx.captions` (visitor and assistant
    captions, §9), `kx.chat.in` (typed text during the call, answered in the call, one ordered stream) and
    `kx.site.context` (the visitor moved).
  - The recording notice plays once per visit (`agents_0006 recording_notice_at`): a page reload that
    rejoins the room does not repeat it, and the agent never greets twice.

## 20 Nov. Website AI: the whole-app test, the live test with the real website, the hand-off documents

* **Whole-app test** (`tests/integration/test_whole_app_flow.py`): one visitor's journey through every package
  on real Postgres and Redis, through the real API, CLI, outbox relay and job runner (only the model is
  scripted). It covers launch (migrate, staff, `kx content import-site`, `kx catalogue import-erp`), the content
  reads (no price), page moves (instant and agent layers, JSON and SSE), the contact card and the enquiry
  desk, and the CRM record. Passes on Linux in 28 s.
* **Live test with the real website** (`live-test/TEST_REPORT.md` §16): Arifa's site (Arifa-Pack `0e160eb`,
  `next dev`) against the live stack (image from this branch) with the real AI (Groq / Gemini). The round-1
  defects were fixed and the test re-run until clean:
  - invented certificates and capacity → `ClaimsGuardMiddleware`;
  - English replies to Arabic → `LanguageGuardMiddleware`;
  - markdown on the site → plain text;
  - asking for details in every reply, internal ids, tool talk → prompt rules;
  - "8325 is not in our system" (D61 codes) → `patch_requirement` resolves website ids and refs;
  - the guard cutting the buyer's own words → visitor messages count as facts.

  Final round: page moves in 13–131 ms (instant layer), 0 prices, 0 invented facts, Arabic in Arabic; the
  browser run passed 6 / 6 with 0 console errors.
* **Hand-off (WP-C7):**
  - `WEBSITE_API.md` §2a (site actions, speed layers, SSE, voice topics, nudges) and §5 (what the live test
    found on the site);
  - `FRONTEND_GUIDE.md` / `.docx` (8 steps, each with a check);
  - `website-adapter/arifa-site-actions.patch`;
  - `vectors/site-nav.json`;
  - TESTER_HELPER S22–S28 (CMS, ERP variants, page moves, consent and nudges, enquiry desk, no invented
    facts, voice);
  - Postman names, bodies and tests for the new requests;
  - `build/md2docx.js`.
* **Docs (WP-C8):** CLAUDE.md (kx-cms, site slice, commands, rules), CONTRACTS.md, ARCHITECTURE.md §5a,
  DATABASE.md, REUSE_CATALOGUE.md; OPEN_QUESTIONS #85–96.

## 20 Nov (evening): the SRS brought in line with the build, with diagrams; Word copies of every document

* **SRS, first one-time permission:** six lines state where the build goes beyond the SRS or differs from it
  (§2 ERP stock list, §4 CMS, §5 / §9 website enquiries, §6 the AI's first messages, §6 step 8 contact card and
  enquiry form, §7 variants). Each is dated and flagged "⚠ Arifa must approve"; a "Changes since 5 Nov" list at
  the top names them.
* **SRS, second one-time permission (reading aids, no rule changes):**
  - 21 Mermaid diagrams, three of them replacing the empty "embedded content" placeholders of §4, §5 and §12;
  - the role map, a diagram per role, and §7A.7 (the content editor's flow);
  - §18.1–18.3: which agent answers a message, each agent step by step, what an agent receives and never
    receives;
  - §5, §7A.3 and §15 follow D61 where stock is mentioned.

  The diagrams draw the text's rules; where they differ, the text wins.
* **Word copies (`make word-docs`, `scripts/word_docs/build.js`):** 66 documents plus `00 Read me first.docx`
  in `docs/word-documents/`, in numbered folders in reading order. Each copy has a cover, clickable contents,
  real Word headings, tables sized to their text and the diagrams as pictures. The folder is git-ignored; the
  `.md` files stay the originals.

## 21 Nov: the architecture guide brought up to date throughout

`docs/Architecture-and-System-Design.docx`. The 20 Nov edition had only added an update chapter at the front, and
the body still described the system before the CMS package and the 19 Nov restructuring. Now:

* **Body:** the CMS package appears wherever the system is described (sections 1 to 10). Rewritten:
  - the overview (1.1, 1.3, 1.4);
  - the components and processes (2.1, 2.3);
  - the communication paths and trust boundaries (2.4, 2.5);
  - the packages and interfaces (3.1, 3.2), the code map (3.3, 3.4), the databases (3.5);
  - the website session (4.2) and knowledge indexing (4.8);
  - the agent system (5.1, 5.2, 5.6 to 5.9, 5.13, 5.14) and LangGraph use (6.2, 6.4, 6.5);
  - data, authorisation, approvals and controls (7.1, 7.2, 7.5, 7.7);
  - the reference appendix (10.1 to 10.5).
* **New sections:** 4.9 (a CMS publish reaches the website, the AI and the CRM), 4.10 (a website turn: page moves,
  the specialists, the stream, voice) and 4.11 (the ERP stock list and variants).
* **Figures:**
  - redrawn: 1 (deployment, kx.cms inside kx api instead of Payload), 2 (relay.cms), 3 (five packages, 13
    import contracts) and 9 (the four guards, 22 tools, limits 10 / 14);
  - labels corrected: 7 and 8 (the router moved);
  - new: 7a and 7b.
* **References:** every file reference follows the feature folders (old flat paths such as
  `kx/agents/orchestrator.py` and `kx/crm/services/*` mapped to their new homes). Line numbers were removed because
  they moved with the files. Every path the guide names was checked to exist.

## 21 Nov (evening): every document checked against the code

Each hand-written document was compared with the code line by line, and every incorrect, stale or missing
statement was fixed in place.

* **Generated documents** (`docs/handoff/*_API.md`, OpenAPI, Postman, `endpoints.json`, `docs/FEATURE_MAP.md`):
  regenerated from the code; they matched. The hand-written heads were corrected, then the pack was regenerated.
  `FRONTEND_GUIDE.docx` was rebuilt.
* **Design:** `ARCHITECTURE.md`, `DATABASE.md`, `PLATFORM_MODES.md`, `MULTI_PROJECT.md`, `REUSE_CATALOGUE.md`,
  `CONTRACTS.md`, `README.md`, `CLAUDE.md` (facts only). Fixes include the `kx.cms` import rules, the cms table names,
  the `worker-ai` service, a non-existent event and class, and counts.
* **Maps and records:** `docs/arch/*`, the ADR index (ADR-0003 added), `db/README.md` (the `cms` database is no
  longer Payload's), `ARIFAA_AUTO_NOTES.md`.
* **Running:**
  - `LOCAL_DEV.md`;
  - `DEPLOYMENT.md` (settings that do not exist removed, about 15 missing ones added);
  - the server README;
  - the restore runbook (its check query could not run, and `pack_cms` was missing);
  - the rotate-secrets and switch-mode runbooks.
* **Plans:**
  - `V1_CHANGE_PLAN.md` (states, moved paths);
  - `OPEN_QUESTIONS.md`: about 20 moved paths; #35, #56, #65 and #74 marked resolved; new rows #97–#108 for SRS rules
    the code does not follow yet. #97 is a defect: only the day-10 follow-up is sent.
* **Architecture guide:** 50 corrections, including:
  - the Gemini standby and the automatic FX rates (built 18 Nov);
  - the D9 fix in the body;
  - the two worker services;
  - about 20 missing settings;
  - two paths my 21 Nov rename had broken.

  Contents refreshed in Word; 63 pages.
* **Cross-check:**
  - 445 file paths across 41 current documents exist; the only ones that do not are history the documents present
    as history;
  - the generated pack regenerates with no change;
  - `kx map --check` passes.

## 1 Dec: Hamthan's answers to every open question; the documents updated (no code changed)

Hamthan answered every open question of `OPEN_QUESTIONS.md` part 1 (#2–#110), added decisions (#113 the AI never
silent, #114 pieces and cartons, #115 several products / several deals, #116 Telegram), and gave a one-time
permission to update the SRS. A few points his answers left open were asked and answered the same day: follow-ups
on days 2, 5, 10, 17, 24; a buyer reply cancels the pending follow-ups, then the new quote's sequence or the rest of
the current one (superseded the same evening: a fresh 2/5/10/17/24 sequence, see below); the 2-in-7-days cap stays as a fixed rule; the expiry "keep refreshing" switch is per deal;
READY_TO_CLOSE is a takeover of the buyer's channel; the AI judges ladder steps 2–3; the below-minimum ladder
(0 salesperson + manager, 30 salesperson on the preferred channel, 60 call, 120 manager); qualification in two levels
(basic → manual quote, full → automatic quote; country, city, company optional); Telegram as a buyer channel like
WhatsApp; the AED reference line on converted quotes; 83120 L = 831120 and 8389 LID = 8389 R, each with a warning for
Arifa; other brands named on the quote line only; stop words English + Arabic only (Hindi removed).

* **Checked live first** (`live-test/TEST_REPORT.md` §17): the `kxlive` image rebuilt from the current code and
  restarted. #97 confirmed on live data (each quote send scheduled day 2/5/10 under one key; only one survived; on
  19 Nov the day-5 job was sent and the others cancelled). Website nudges behave as today's rules say. Two new
  findings: a claims-guard false positive ("manufacture … 8325" read as a capacity) paused a deal and silenced the
  website (#117); STOP typed in the website chat records no opt-out (#118). 166 flow tests pass in the Linux image
  (scenarios, automation, approvals, agents). New harness script `live-test/scripts/decisions_check_1dec.py`.
* **`OPEN_QUESTIONS.md`:** every answered row moved to part 3 with the decision and "Code to change (not done yet)";
  part 1 keeps only #110 (three ERP links for Arifa to confirm) and #117 / #118 (need a go-ahead; both decided the
  same evening, see below); new go-live tasks
  #119 (Arifa approves the 1 Dec SRS changes), #120 (Telegram bot), #121 (Web Push keys); #79 approved by Arifa.
* **SRS:** updated in §2–§26, every changed line marked *(updated 1 Dec)* and **⚠ Arifa must approve**, listed under
  "Changes since 5 Nov"; diagrams updated (system overview, deal flow, stages, website, negotiation, follow-ups,
  handover, who answers). The example figure for the AED reference line is AED 12,500.09 (USD 3,403.70 × 3.6725).
* **`V1_CHANGE_PLAN.md`:** the 1 Dec decisions plan, D62–D77 and WP-D1 … WP-D16 (all "to do").
* **Platform documents:** Telegram added to the server plan v2 §2 table (the .docx; checked by rendering it with
  Word), `Recommendation.md`, `Fallback plan.md`, `PLATFORM_MODES.md` (planned field).
* **Hand-off and go-live:** FRONTEND_GUIDE §1 / §5 / §7 and the checklist (nudge timer rules, product pages, section
  ids, empty replies), the WEBSITE_API and CMS_API heads and their generated copies (product pages, approved specs),
  `GO_LIVE_CHECKLIST.md` (A12, A13 Telegram, C Web Push keys, D new templates, E specs / product pages / #110 / browser
  notifications / SRS approval, F four new tests).
* **Also:** `ARCHITECTURE.md` (known limits: the 1 Dec decisions not built yet), `DATABASE.md` (keep everything for
  now), `CLAUDE.md` (the 1 Dec SRS permission, the plan list), `docs/README.md`, `live-test/TEST_REPORT.md` §17,
  `docs/CLAUDE_MEMORY.md`.

### 1 Dec (evening): every 1 Dec document cross-checked against Hamthan's words

Three independent read-only reviews compared each changed document with Hamthan's own answers (his message and the
four rounds of follow-up questions). They found old lines that still said the opposite of an answer, a few rules
written that he had not said, and #117 / #118 recorded as decided while still waiting. Hamthan answered the points
that were his to decide, and the documents were corrected (still docs only; no source code changed):

* **His new answers:** #98 a buyer who stays with the old quote and goes quiet again gets a fresh 2/5/10/17/24
  sequence from their last message; #73 nothing is deleted or anonymised (the §22 business rules are switched off
  too); #7 the advance amount is optional in v1, required in v2; #101 the 30/60/120 ladder counts working hours (to
  confirm with Arifa: new OPEN_QUESTIONS #122), and a declined special price is told by the salesperson while the AI
  keeps the buyer engaged (the AI handling it is v2); #100 the expired quote's follow-ups are cancelled and the quote
  is kept as AI context; the contact name is required; a container and its lid may share a deal (not required);
  #117 model numbers from the catalogue are never a capacity claim; #118 a stop is read by its meaning (all channels
  or one; no nudges after an opt-out; a one-channel stop changes SRS §8.1, so Arifa must approve).
* **Old text corrected:** SRS (cost data in v1, Hindi stop words, USD 3,403.70, Telegram in §11.4 / §19, the "open to
  discuss" example, the ladder lines and the §12 diagram, the advance and "after advance payment", the unclear stop as
  a pause, day 2/5/10 in §23, the website never silent, the brand on the quote line only); `DATABASE.md` (retention,
  CMS versions); `CMS_API.md` ("limited"); `ARCHITECTURE.md` (Payload webhook, #117 / #118); `TEST_REPORT.md` §17.3;
  `GO_LIVE_CHECKLIST.md` (FX rates, the preferred channel, `negotiation_paused`); `FRONTEND_GUIDE.md` (8325, v2 AI
  nudges, no nudges after an opt-out); `WEBSITE_API.md` (website STOP); `CLAUDE_MEMORY.md`; `V1_CHANGE_PLAN.md`
  (D63–D77, WP-D2/D3/D4/D11/D13/D15).

### 2 Dec: second cross-check of every document in the repository

Four read-only reviews (the SRS; the plans, memory and top-level files; the architecture, platform, server and
deployment documents; the hand-off, test and bench documents, the last finished by hand after a usage limit) compared
every document with Hamthan's answers. Hamthan answered three more points: only the manager or the MD declines a
special price; a declined change request is told by the AI with the salesperson's reason while it keeps the buyer
interested (Arifa Pack's history, product quality, a related product; OPEN_QUESTIONS #123); pausing the AI is a
takeover (one channel or all, the 12-hour fallback). Corrected (docs only, no source code):

* **SRS:** the consent log kept permanently (§22), the follow-up diagram (fresh sequence), who declines a special price
  (§7A, §12 diagrams and list), the one-channel stop in §18 / §22, pausing = takeover, the per-piece below-cost check
  for the manager and MD only, the §13 diagram's payment edge, the declined change request, Telegram in the suppression
  check and the handover channels, the thank-you never mentioning payment, Scenario 4 without stock words, #122 in §26.
* **`CONTRACTS.md`:** a "1 Dec, decided, not built yet" block over the hard rules it changes.
* **Plans and indexes:** OPEN_QUESTIONS (#47, #103, #115, #108, #116, #36, #101, #85; new #123), the change plan
  (D63, D65, D66, D73, D77, WP-D15, WP-D16), `README.md` (1 Dec status and plan), the root plan pointer,
  `docs/README.md` (#1–#123, `CLAUDE_MEMORY.md` row), `CLAUDE_MEMORY.md`, this log's 1 Dec morning entry.
* **Platform and server:** the server plan v2 (Telegram rows in both cost tables at $0, the header dated 1 Dec;
  checked in Word), `Options by field.md`, `Official sources.md`, `Recommendation.md` (processor list),
  `DEPLOYMENT.md` (Payload approved, follow-up settings, the 12-hour takeover setting, Telegram and Web Push go-live
  steps), `infra/server/README.md` (Payload, `/webhooks/telegram` allow-list), ADR 0003 and the ADR index (#79
  approved), `DATABASE.md` (retention flags, the tables the 1 Dec decisions add), `ARCHITECTURE.md`,
  `REUSE_CATALOGUE.md`.
* **Left as they are:** `docs/handoff/CRM_API.md` is generated from the code and still says a reopened LOST deal keeps
  the AI paused (today's code; it changes with WP-D4); the 16 Nov "Options by field — alternatives and usage.docx"
  still suggests a nightly prune (an option weighed then, overruled by #73); history files (archive, older log
  entries and plans).

### 2 Dec (later): hand-off, go-live, test and bench documents read line by line

The review of these documents had stopped at a usage limit; it was redone by two read-only reviews (the hand-off
pack; the go-live checklist, the test report, the tester guide, the bench documents and the Word guides). Hamthan
also confirmed that Arifa's bank details stay on the quote PDF (company information, not payment talk). Corrected:

* **CRM hand-off** (`scripts/handoff_heads/crm_head.md` and its copy in `CRM_API.md`): it carried none of the 1 Dec
  decisions. New block "1 Dec decisions the CRM screens need" (notifications, open requests and per-channel takeover,
  follow-up pause, expiry switch, special price, the quote approval screen, qualification, several deals, roles and
  audit, payment, Telegram, data), and today's lines marked with their WP (push channel, cost view, MD, backup).
* **Website / CMS hand-off and frontend guide:** the name required on the enquiry desk and contact card (#103), the
  chat kept open after the form (#85), the website STOP sentence (#118, "when that is what it means", Arifa's
  approval), the empty reply on a taken-over website channel, the 90 s check, "we can supply it" instead of "in
  stock" (#91), "an approved quotation", version history with the actor (#105), the hand-off README's "WP-Dx" note.
  The three API files still start with exactly their heads.
* **Tester guide** (`docs/handoff/build/build_tester_guide.js` text, `TESTER_HELPER.docx` rebuilt): a section
  "Decided on 1 Dec, not built yet" and "After WP-Dx" notes on every scenario a decision changes (S3, S5, S8, S23,
  S25, the roles table, special price by the manager or the MD).
* **`GO_LIVE_CHECKLIST.md`:** eleven new tests in F (buyer reply, follow-up stops, expiry, never silent, special
  price decision, model numbers, converted quote, no payment talk, stop words, stock words, nudges); E5 the takeover
  setting and keep-everything retention; E7 the one-channel stop and Arifa's answers to #110 and #122.
* **Architecture guide** (`Architecture-and-System-Design.docx`): a "1 December 2026 update" chapter (decided, not
  built yet), the three "until D54 is approved" lines corrected, the contents table refreshed in Word.
* **Also:** `TEST_REPORT.md` header (1 Dec, §17), the bench `RESOURCE_USAGE.md` and `PLAN.md` (keep everything, no
  audio), OPEN_QUESTIONS #7 and D69 (bank details), `docs/README.md`.
* **Left as history:** the 20 Nov two-page PDF summary, the older live-test Word reports, past test lines in
  `TEST_REPORT.md`.

### 2 Dec (evening): Hamthan's answers to the doubts found in the cross-check

Fourteen doubts were put to Hamthan; he answered eleven (docs only, no source code):

* **#98:** one fresh follow-up sequence per quote; when it ends, only the salesperson restarts follow-ups.
* **#100, reworked:** on expiry the system checks the catalogue price: changed → a re-quote for the salesperson (the
  approval reminders 30 / 60 / 120 if nobody acts), the old follow-ups cancelled; unchanged → the same quote stays and
  its follow-ups go on. After a price-list change the manager sees the open quotes with outdated prices and re-prices
  and re-sends them with one click.
* **#113:** the website chat cannot be taken over or paused (this also corrects a line of the frontend and website
  guides that said it could); the 12-hour fallback counts working hours.
* **#103:** a verified channel is enough to qualify; the name is asked, not required; the salesperson sees what is
  missing (replaces "name required" of the same morning).
* **#9:** the AI never jumps straight to the minimum, and how fast deals reach it is monitored.
* **#101:** the holding line says "as soon as possible" ("within 1 hour" only when the conversation suits it).
* **#124 (new):** a buyer's request to delete their data opts them out on every channel and alerts the manager, who
  deletes it; only the opt-out record stays.
* **#118:** the meaning of the stop decides the channels (unchanged).
* **#116:** a Telegram buyer gives a phone number or an email before a quote.
* **#125 (new):** the quote states its date and that prices are valid on that date; a buyer reading it later checks
  with the team on the mobile number printed on it.
* **Still to decide (OPEN_QUESTIONS part 1.3):** #126 other-brand items without a price row, #127 the WhatsApp cost
  of the extra follow-ups, #128 a reminder for deals left in READY_TO_CLOSE.

Updated: the SRS (change list, §8, §8.1, §11.1, §12, §12.2, §14, §16 and its diagram, §18, §19, §22, §24),
`OPEN_QUESTIONS.md` (#9, #73, #98, #100, #103, #113, #116, new #124, #125, open #126–#128), `V1_CHANGE_PLAN.md`
(D63, D64, D65, D67, D68, D72, D73, WP-D3, WP-D5, WP-D11), `CONTRACTS.md`, the CRM / website hand-off heads and their
API copies, `FRONTEND_GUIDE.md`, `GO_LIVE_CHECKLIST.md` (expiry, buyer reply, never silent, deletion request tests),
the tester guide, `DEPLOYMENT.md`, the architecture Word guide, `CLAUDE_MEMORY.md`, `docs/README.md`.
* **Added later on 2 Dec:** the remaining doubts and suggestions went into OPEN_QUESTIONS part 1.3 as #129–#137 (an
  expired quote that stays, one-click re-pricing of negotiated quotes, a price rise during validity, deletion against
  VAT records, "Hi Customer" without a name; build order, Arifa's approval first, go-live blockers, committing the
  documents). Hamthan will answer #126–#137 later.

## 2 Dec: WP-D1 … WP-D5 built (follow-ups, stops, quote expiry, never silent, negotiation)

Tests run in the app image (Linux, WeasyPrint, Chromium) against a throwaway `pgvector/pgvector` Postgres, one
package suite per run (their `conftest` modules clash otherwise). Windows runs only the pure and the automation
tests (PDF and the checkpointer pool need Linux).

* **WP-D1 (D62; #32, #97, #99).** `kx/core/followups.py`: days 2/5/10/17/24, the 2-in-7-days cap and the LOST delay
  are constants read by the CRM and automation; LOST is proposed on day 38. Each follow-up has its own job key
  `followup:<deal>:<reason>` (the live defect #97: one shared key let only one survive); cancelling uses the
  `followup:<deal>` prefix, so jobs written before today are cancelled too. Templates `followup_4`, `followup_5`.
  Removed: `KX_AUTO_FOLLOWUP__MAX_PER_WEEK` and the CRM settings `followup.cadence_days`, `followup.max_per_week`,
  `followup.lost_after_days` (crm_0019 deletes the rows). Tests: `tests/spec/test_followups_spec.py` (the cadence
  never breaks the weekly cap; keys; hypothesis), the job-store test now proves all five stay queued.
* **WP-D2 (D63; #98).** `kx/crm/deals/followups.py`: a sent quote starts a sequence; a buyer reply re-plans the one
  fresh sequence from their last message (debounced 30 min in a live chat); after it ran to day 24 only the
  salesperson restarts them. Stops: a manual pause (`POST /deals/{id}/followups/pause`, `/resume`: salesperson,
  manager, MD), an open request, a takeover, READY_TO_CLOSE / PAYMENT / WON / LOST, opt-out. New event
  `deal.followups_stopped.v1` (cadence only: a buyer-asked `custom` follow-up stays). crm_0020. Tests:
  `tests/scenarios/test_followups_d2.py`.
* **WP-D3 (D64; #100).** `kx/crm/quotes/expiry.py`: on expiry the catalogue price of every line is checked
  (today's tier at the line's own FX rate): unchanged → the same quote, validity extended, follow-ups go on;
  changed → expired, follow-ups cancelled, one re-quote drafted for the salesperson ("prices updated"), the approval
  reminders run; `deals.auto_refresh_quote` (manager / MD) repeats it. The follow-up 2 days before expiry carries
  the `quote_expiry_reminder` template. `GET /quotes/outdated` and the one-click `POST /quotes/outdated/reprice`
  (manager or MD with MFA; the click is the approval). **Interim until Hamthan answers #129–#131 (recorded there):**
  no "still valid" message to the buyer; the one click re-prices drops only and never a negotiated quote. crm_0021.
  Tests: `tests/scenarios/test_quote_expiry_d3.py` (each on its own future year, so its price versions stay
  private).
* **WP-D4 (D65, D66; #113, #101, #102, #7, #117, #123).** The deal's "AI off" switch is now only the opt-out.
  `kx/crm/deals/takeover.py`: open requests (a below-minimum `below_range_review`, an `ai_review`, a change request)
  and `channel_takeovers` (crm_0022; the website chat can never be taken). The router (`channel=` added) goes
  silent only after an opt-out or on a taken-over channel; after `takeover.ai_fallback_hours` (12) working hours
  without a staff reply it sends a fixed holding line there; on an open request it answers that topic with a
  holding line (full once, then two shorter variants, never word for word) and re-alerts the salesperson (at most
  hourly), and answers every other question as usual. READY_TO_CLOSE takes over the final quote's channel; a staff
  reply takes over its channel; the MD's takeover and a reopened deal take every buyer channel; the manual AI
  switch is a takeover (salesperson, manager or MD may resume). The reply clock counts working hours (21:40 →
  08:40). Below the minimum: 0 min salesperson + manager, 30 min the salesperson's `preferred_alert_channel`
  (WhatsApp or email), 60 min a call, 120 min the manager (`LadderTicket.for_below_range`). Only the manager or
  MD declines a special price (`POST /deals/{id}/offer/decline`): the salesperson gets a `tell_buyer_decline`
  task. A claims-guard block no longer hands the deal over (#117). The AI uses the buyer's latest turns on the
  deal's other channels (a website visitor has its own deal until confirmed, so the #113 safeguard holds). A
  declined change request is told to the buyer by the AI with the salesperson's reason (#123; it had no
  subscriber before). Inbox and dashboard follow the takeovers. Old migrated pauses are converted. Tests:
  `tests/scenarios/test_never_silent_d4.py`, new evals s09/s11/s12, the ladder and review-alert automation tests,
  and the older tests updated from "AI off" to takeovers / open requests.
* **WP-D5 (D67; #9).** Steps 2–3 need a basis from the conversation (a bigger quantity, or the AI's `basis`:
  repeat orders, a firm order today, another commitment), still one step at a time and never below the minimum
  (hypothesis property). `negotiation.minimum_reached` is audited with rounds and hours; `ManagerBoard.minimum_reach`
  and the daily / weekly summary report it. Tests: `tests/spec/test_spec_negotiation_d5.py`, a deal-graph test.

Found and fixed on the way: a route clash (the channel takeover first used `/deals/{id}/takeover`, the MD's
route), `CounterVerdict.traded_for` rejecting the new bases, the reporting role's classification of the new table.
Not built (still open with Hamthan / Arifa): #127 (WhatsApp cost of five follow-ups), #128 (READY_TO_CLOSE
reminder), #135 (Arifa's approval before #113 / #118 / #124: the user asked to build from the documents, so #113 is
built; nothing is deployed).

## 2 Dec (continued): WP-D6 … WP-D10 built (deal flow, buyer texts, roles, staff notifications, quote money)

* **WP-D6 (D68; #103, #104, #115).** Two qualification levels (`rules.qualification_level`, crm_0023
  `deals.qualification`): FULL = every line a catalogue item with its quantity and a channel (the automatic
  quotation); BASIC = a product description and a channel, only when accepted (`try_qualify(accept_basic=True)`:
  a deal a salesperson enters by hand, or the AI judging the buyer will not give more) and its quote request is a
  "Pricing needed" task. Country, city and company are optional; the name is needed only while no channel is
  verified. `POST /deals` creates a deal by hand. READY_TO_CLOSE only through Approval 2 (`mark_agreed` no
  longer moves the stage; the approval of the final quote does; a manual move without it is refused). #115 A
  fixed: a patch goes to its own line (`requirement_id`, or the same product) and a different product becomes a
  new line, never overwriting; a quantity on a multi-product deal without its line is refused so the AI asks.
  **Not built (D6b):** a separate deal per product with the AI choosing the deal a message is about; several
  products stay separate lines of one deal (allowed by #115 when the buyer wants it).
* **WP-D7 (D69; #7, #27, #22).** No payment or advance in the quote clauses, the quote message, the delivery
  text ("after order confirmation") or the AI's rules; the default payment terms are cleared (crm_0024; typed
  terms stay). A payment question gets `ai.payment_to_salesperson` ("Sara from our sales team will go through the
  payment details with you …") and the salesperson's card, never an "updated quotation" promise. The three
  "open to discuss" lines only hint (EN + AR for all three); the cover-note prompt follows.
* **WP-D8 (D70; #14, #23, #105).** The MD is the master user (`Principal.has` grants every role; approvals of
  any deal and special prices, messages, without a takeover). A special price alerts the manager and the MD (a
  staff notice, and the below-minimum request notifies both). Going Away with a backup gives the open deals to
  the backup for good (`reason="backup"`). ERP stock changes are audited with the old and new quantity (manual
  stock moves already were).
* **WP-D9 (D71; #2).** `kx/crm/notifications/` (crm_0025): the CRM bell (`GET /notifications`, `POST
  /notifications/read`), browser subscriptions (`POST /push/subscriptions`, `/remove`, `GET /push/public-key`)
  and payload-less Web Push (`kx.core.webpush` VAPID helpers; `WebPushSender` in the app adapters; no new
  dependency; off until `KX_APP_VAPID_PRIVATE_KEY` is set). Staff-alert events (staff notice, approval,
  below minimum, change request, assignment) become one notification per person; a gone browser is removed.
  Default channels `in_app, browser, whatsapp` (existing users get the first two); a person who adds email gets
  the WhatsApp alerts by email too. The CRM screens' service worker is the frontend developer's part.
* **WP-D10 (D72; #6, #8, #114, #125).** `kx.core.currencies` (249 countries → their currency; the manager's map
  still wins; AED when no country or no stored FX rate); the FX job fetches every currency in it. A line total is
  the printed unit price × quantity in the quote currency (0.068074 × 50,000 = USD 3,403.70) and the PDF shows
  the AED figure once, for reference (AED 12,500.09); the approver sees an internal warning when it differs
  from the AED list total. Quantities round up to whole cartons (`cartons_up`; the ceiling bug of `-(-a // b)`
  on Decimal caught by the check) and the PDF shows "= N cartons of M" and the price per carton. The PDF states
  "Prices are valid on <date> … check with our team on <team mobile>" (`CompanyProfile.team_mobile`).
* **WP-D11 (D73; #42, #46, #118, #124).** Stop words English + Arabic only (the Hindi rules came out; the
  Hindi confirmation text stays). The AI has a `record_stop` tool for a stop in any language (every channel or
  the one named; `delete_data` for a deletion request); after it the runtime sends no reply (automation sends
  the one confirmation). The website chat runs the stop rules and the AI's stop reading (#118); an opted-out
  contact gets no nudge. A deletion request (rules in EN + AR, or the AI) stops every channel and alerts the
  manager; `POST /deals/{id}/buyer/erase` (manager / MD, MFA) anonymises the person across the three databases
  (CONTACT_ANONYMISED) and keeps only the hashed stop; deals, quotes and orders keep their figures (#132). A quote
  is refused for a WhatsApp number not reached or not a mobile when no email exists (#46: the salesperson is
  told). **Not built:** the email domain (MX) check and the bounced-email hold: no DNS library is in the lock
  file (adding one is a decision for you).

## 2 Dec (night): WP-D12 built (Arifa's real ERP file, brands, stock words, website links, ERP cost)

* **The import (#80).** It reads AppSoft's "Stock Status – Location" export (`PartNo, Item Description, Brand,
  Unit, Quantity, CostPrice, CostValue`); the old Category layout is refused with a message. An ERP item is
  **PartNo + Brand + Unit** (crm_0026: `products.erp_part_no`, unique with the brand and the packing); odd part
  numbers stay (`2`, `838.9`: Excel's numbers are read back as written); an item of the old description-based
  import is re-keyed in place and keeps its code. A new item gets the code `8325-01-ARF-1X1000-PCS`, is not
  quotable until priced, and goes to the category `ERP_FOR_SALE` or `ERP_NOT_FOR_SALE`. For sale: everything except
  a PartNo with PM / RM and the packing and raw-material words of #80, plus the word RM in the description (the
  foil coils `3012` … `4524` and the resins carry it only there). `PUT /catalogue/products/{sku}/for-sale` is the
  manager's switch and survives later imports. `measure()` reads `1*1.300KG` and `24*50PCS`. The quantity becomes
  the item's stock (in the ERP unit); an item no longer in the list has none. The pure rules (pack size, pieces,
  kg, retail, colour) are in `kx.crm.catalogue.items`.
* **Stock and brands (#91, #109).** No "limited": the setting is deleted (crm_0026) and `Availability` is
  `in_stock` / `made_to_order` / `unknown`. The free stock of the exact item in pieces or kg (1,441.4 cartons of
  1,000 = 1,441,400 pieces) is compared with the buyer's quantity (the deal's line, `product_variants(...,
  deal_id)`), else the MOQ. The AI sees one line per item, Arifa's own brand standing for the same item in other
  brands, and says "available" or "made to order", never a stock level or a brand. The quote
  (`list_pricing_inputs` -> `catalogue.offered_item`) takes Arifa's own item, or, when it cannot cover the
  quantity, the same PartNo + Unit of another brand that can and has a price; the quote line names the brand
  ("Brand: NJM", English and Arabic). A colour kept in Brand (BLACK, CLEAR, WHITE) is part of the item's name.
* **Website links (#92, #110).** The matcher reads "500 cc" as 500ML, the colour from Brand, retail from RETAIL /
  RET in the PartNo and (interim, to confirm) a pack of 20 pieces or fewer as a retail pack. Arifa's three #110
  cases are seeded link rules (`erp_link_rules`, crm_0026) that win over the matcher and carry a warning until a
  person sets the link (`PUT .../website-link`, admin or manager; an unknown website product is refused). On the
  27 Nov file: 105 of 320 rows for sale; 91 linked (66 before), 3 for a person (the 8576/8582 lid, the spoon and
  the fork with no colour), 11 with no website product yet (#111). The import report names every unlinked item
  and every link to confirm; the admin and the manager get one notice per distinct list. `GET
  /catalogue/erp-items` serves the catalogue screen.
* **ERP cost (#112).** `erp_costs` (crm_0026, DENY for the reporting role) keeps the cost per ERP unit, one row
  per change (who imported which cost when; the amounts never go to the audit log). `GET /catalogue/erp-costs`
  (manager or MD, MFA) shows the cost per pack and per piece (or kg), the stock value and the lowest minimum of
  the price list, flagged when below the cost. A quote version with a line below the ERP cost per piece alerts
  the manager and the MD (no figure in the notice; the salesperson's approval card never shows a cost).
* **Fixed on the way.** The AI's variant tool raised KeyError for an item the ERP never listed (`unknown`); it
  now says nothing about stock for it.
* **Tests.** `test_erp_variants.py` (64: the pure rules, Arifa's real file against the website catalogue, the
  import, re-keying, the switch, links and warnings, brands and stock, the quote with another brand and the
  below-cost alert), `test_erp_api_db.py` (guards, the cost view, the switch, links), the brand line on the PDF.
  Linux: CRM 781, agents 198, automation + CMS 218, all passed. The hand-off pack and FEATURE_MAP are regenerated
  (with the D11 erase route).
* **Review (2 Dec, a review workflow over WP-D12; seven findings confirmed and fixed).** (1) The manager's one-click
  re-price rebuilt the quote and could switch the brand at a higher price: it now keeps every line's item,
  quantity and currency and never raises a price, else the deal is skipped with the reason (`_only_lower`). (2, 6)
  The deal's quantity is matched per item (`demand_for`): a line for another product never counts, and a quantity
  in pieces never decides a kg item. (3) A website product whose one item exists in two brands resolves to that item
  (`one_item`), so its quotation is automatic. (4) A link or "no link" a person set is never undone by the matcher
  (`products.link_manual`). (5) Another brand is offered only when its MOQ and price list cover the quantity. (7)
  The price breaks the AI states are the current price list of the brand the quote would take.

## 2 Dec (night, continued): WP-D13 and WP-D14 built (spec guard, model numbers, website nudges and enquiry)

* **WP-D13 (#87, #117).** `kx.agents.guard.specs`: a product size, capacity, weight, thickness, dimension or
  packing in a reply stands only when a tool result or the visitor's words contain it (one canonical form: 1 litre
  = 1000 ml, 45 cm = 450 mm, 1.5 kg = 1500 g, cc = ml); otherwise the model answers once more, then the sentence
  becomes "Our team will confirm." and a knowledge gap is logged. Recorded as a `citation` guard event (detail
  `spec`; no agents migration), which never pauses or hands over. The website map (`ManifestProduct.specs`, from
  the CMS `specs`) and `find_products` carry each product's approved specifications. The claims guard reads a
  product code (AC-8325) or one of the catalogue's references (8325, 83120, 22) as a model number, not a capacity,
  unless a quantity word follows it ("8325 containers a day" is still checked). The role prompt says the same.
* **WP-D14 (#85, #86, #90).** Nudges (agents_0007: `visitors.nudge_kinds`, `last_turn_at`, `voice_until`): each
  kind once a visit, at least 90 s after the latest visitor message or assistant reply (chat or voice), never
  while a voice room the site asked for may be open; only an opt-out (or the AI off for everyone) stops them (#113
  rule 4). The product view follows the CMS switch `site.product_pages` (on in Arifa's seed). After the enquiry
  form with a chat open, the answer carries `reply`: one follow-up question written by the lead-qualification role
  (`AgentService.tell_buyer(role=...)`), saved in the visit's thread; without a chat the salesperson follows up
  (interim: a form sent without a chat has no session to continue). The frontend guide and the website, CMS and CRM
  hand-off heads no longer say "pending" for what is built.
* **WP-D15 (#73, #106, #108).** Nothing is deleted or anonymised for now: every retention value defaults to 0 = keep
  for ever (`RetentionSettings`; a day value is 0 or at least 7), `prune_batches` and `drop_old_partitions` keep
  everything at 0, the agents' run logs are neither archived nor deleted, and the `cms` outbox / inbox have their
  rule too (`kx.cms.retention`, #108). The CRM's §22 business rules take 0 = never and crm_0027 sets all three to 0
  (a test switches one on to prove it still works); `retention.audio_days` is gone. A buyer's WhatsApp voice note
  is transcribed through the stt field (`kx.core.contracts.SpeechToText`, the app's `VoiceNoteTranscriber`:
  Deepgram pre-recorded, then our faster-whisper server, which now reads OGG / Opus; a switch is logged, counted
  and alerted) and arrives as a text message marked `voice_note` ("Voice note: ..." on the timeline); no audio is
  stored. Interim: when every speech vendor fails, the audio is stored as before so a person can listen (the
  buyer's message is never lost). The env examples (`.env.example`, the server stack's) say "keep".
* **Review round 2 (2 Dec, two more review areas; six findings, all fixed).** A unit as written on a deal line
  ("pieces", "PCS", "kgs", "kilogram") is normalised before stock is compared (`items.unit_of`; a word we do not
  know never counts); the item the deal names decides the stock word and the price breaks (an item of another
  brand someone chose stays); an Arifa item the manager took off sale never blocks the brand for sale; the quote's
  brand counts even when that item is not linked to the page; the import records each item's creation and each
  change with the old and the new value, and every automatic link (#105); a test proves the ERP cost reaches no AI
  or buyer payload (#112). Five more review areas run when the usage limit allows.
* **WP-D16, part 1 (#79).** The Payload webhook (`kx.automation.cms`, `POST /webhooks/cms`), its setting
  `KX_APP_CMS_WEBHOOK_SECRET`, its test, the compose service `cms`, `env/pack-cms.env.example`, the CI step and the
  tester pack's CMS webhook requests (S20 retired, N11 / N12 retired) are gone; deployment, go-live and server docs
  updated. Telegram (#116) is next.
* **Found by the whole-app test (2 Dec):** the enquiry answered 500 when the AI could not write its follow-up
  question; the enquiry is saved before, so it now answers 201 with `reply: null` and logs the failure. The
  site-navigation vectors (`docs/handoff/vectors/site-nav.json`) now open the product page (#90 switch on).

## 2 Dec (afternoon): the live Claude run's quote stop fixed; WP-D16 Telegram built; email through Stalwart

* **Live run with the real Claude API** (Haiku 5.5 on every turn; $0.005 of the $4 cap): the buyer gave the
  product, quantity, company and a two-week delivery wish; the AI raised a *change request* for the delivery date
  although no quote existed, and the router then answered every later "please prepare the quotation" with the
  change request's holding line (D65), so no quote was ever made. Fixed (SRS §13: a change request changes an
  issued quote): before the first quotation a product, specification, quantity or delivery wish is part of the
  requirement (`needed_by` for a date) and `raise_change_request` refuses it with that instruction; printing,
  samples and payment still go to the salesperson; before any quote an open change request holds only its own
  topic, never the first quotation (`about_open_request`, §13 rule 6). The base prompt says the same. Tests:
  `test_routing.py`, `test_change_requests.py`.
* **Prompts (email live run on Gemini):** the AI asked an email buyer for "the product SKU" and for "the best email
  address", and saved no requirement line, so the deal stayed NEW. Lead qualification now looks the product up
  (`find_products`; a model number such as 8325 is enough, never ask for a SKU), saves it at once with
  `update_requirement` and asks only for what is missing (a container with its lid is two lines, #115); contact
  capture asks only for what the deal context does not have.
* **WP-D16 Telegram (#116) built.** The bot's webhook `POST /webhooks/telegram` (the secret token compared in
  constant time; refused when Telegram is not configured; private chats only; `/start` = "Hello", `/stop` = STOP,
  the buyer's own shared contact = their number); messages, voice notes (transcribed like WhatsApp's, #106) and
  photos through getFile; sending: plain text, the quote PDF as a document, a template sent as its WhatsApp
  wording (#139), no 24-hour window, no D32 receipt check, never a staff message; the stop confirmation in the chat
  the stop came from; order updates on the buyer's chat (`OrderStatusChanged.buyer_channel`); the CRM knows the
  buyer by chat id (`contacts.telegram_chat_id`, the recipient hash, contact merges; anonymise also clears
  `whatsapp_profile_name`); the agents answer in plain text on Telegram. The bot token is in every Bot API URL:
  httpx request logs are held at WARNING platform-wide and the client raises `ChannelError` from None, so no URL
  reaches a log or an error. Migrations automation_0011, crm_0028, agents_0008. CLI `kx telegram info` and
  `kx telegram set-webhook`; env `KX_AUTO_TELEGRAM__*`; GO_LIVE_CHECKLIST A13. Tests: 259 unit and 205 DB tests
  (Linux) pass; the fake Bot API in `fake_services.py` (`/telegram`) for the live stack.
* **Email through Stalwart (live, `live-test/scripts/email_e2e_2dec.py`):** a buyer email in the company Inbox is
  found by the platform's poller, answered by the AI by email through Stalwart, and arrives in the buyer's mailbox
  as "Re: <subject>" in the buyer's thread (In-Reply-To), from the company address, with List-Unsubscribe, no
  price, no cost or stock words. Found: Stalwart's spam filter files an unauthenticated sender under Junk Mail,
  which the platform never reads (OPEN_QUESTIONS #145); an Inbox email that fails SPF / DKIM / DMARC gets no AI
  answer and alerts the manager and the salesperson (M8, as designed).
* **D6b (#115) built: one deal per product.** The AI adds a second product to a deal only with `same_deal` (the
  buyer asked to keep it there, or it is the matching lid); otherwise `update_requirement` is refused
  (`new_product`) and the AI calls `open_new_deal`: a new deal for the same buyer, with the same salesperson,
  currency and channel, the new product as its first line, and a timeline note on the first deal. `DealContext`
  lists the buyer's other open deals (number, stage, products; no prices) and `switch_deal` moves to one by its
  number (only this buyer's deals). The reply goes with the deal the turn ended on, so the buyer's thread follows
  it (`InboundTurn.retarget`). Staff add lines freely. Tests: `test_one_deal_per_product.py` (agents),
  `test_one_deal_per_product_db.py` (CRM).
* **Live on the stack, after the fixes:** Telegram 9 of 9 (`live-test/scripts/telegram_live_2dec.py`, the fake Bot
  API): the secret token check; /start and the enquiry answered in the chat in plain text, no price, no stock
  word; the CRM contact by chat id with its deal; a replayed update answered once; a group ignored; a voice note
  fetched through getFile and kept; /stop confirmed once in the chat and logged (all, telegram); silence after.
  Found and fixed on the way: the app's reply-address book read only WhatsApp and email threads, so every bot
  message was skipped (`arifaa_pack.adapters.ThreadAddressBook`; regression test `tests/db/test_reply_address_db.py`);
  Linux has no `.oga` MIME type, so Telegram file types are now mapped in the client. Claude (Haiku 5.5, $0.0063):
  the two-week delivery wish no longer raises a change request (0), the deal reaches QUALIFIED and the Requirement
  Summary goes out; the AI saved the matching lid with `same_deal` after D6b refused it once.
* **Two AI gaps the live runs showed, fixed:** `product_variants` now gives each item's code, so the AI saves the
  exact stock item and the deal can reach the full level (the automatic quotation) instead of the website product
  with several items; and the turn that qualifies the deal now sees the new stage and requests the quotation the
  buyer asked for (`try_qualify` refreshes the deal; `request_quote` is a tool of the two qualification roles only).
* **Regression (Linux, whole suite):** 1,461 tests, 0 errors; the two failures found (the `.oga` type and the WP-D6
  scenario that still expected a second product line without `same_deal`) fixed and re-run green. `make lint`
  clean: ruff, format (559 files), mypy (355 files), import-linter (13 of 13 contracts).
* **Last live Claude run (Haiku and Sonnet 5.5, $0.0041; all five Claude runs today $0.026 of the $4 cap):** after
  the buyer's second message the deal was QUALIFIED, the Requirement Summary went out, the AI requested the
  quotation and told the buyer a salesperson will send it; the 8325 items are priced by the sales team, so the
  request became "Pricing needed" (D68 basic, by design), 0 change requests. Fixed on the way: when only the exact
  catalogue item is missing, `try_qualify` tells the AI the item is ours to match (save the item code, or accept
  the basic level and request the quotation), never the buyer's ("a photo or a link" was asked once); and a deal
  keeps one open "Pricing needed" task (a second request returned two; `test_pricing_needed_once_db.py`).

## 3 Dec: WP-E6 … WP-E13 built (the rest of the 2 Dec end-to-end test findings)

Hamthan asked to build every planned item ("BUILD THIS") and decided #138 (CRM-09): the staff are alerted when the
AI does not make the final quote and may make it, as the worst case only; CRM-21 stays (salespersons see the
minimum price). Each item was in `docs/V1_CHANGE_PLAN.md` first; the table there lists the changes.

* **WP-E6** a hand-entered deal gets its first quote (`quotes.draft_first_quote`, shared with the AI's tool).
* **WP-E7** `kx channels list / add`, `kx templates import`, `POST /v1/admin/channel-accounts` (fresh install).
* **WP-E8** inbox tasks "buyer not reached" / "stop to review", `POST /v1/tasks/{task_id}/done`.
* **WP-E9** carton and brand figures on quote lines, the contact's company, the sent PDF, no payment terms, the
  team mobile, the production letterhead guard.
* **WP-E10** CMS preview path and editor names (`cms_0002`). **WP-E11** reopen pauses follow-ups; ERP colour guard.
* **WP-E12** `quote_sku` default, voice refusal text, OpenAPI problem+json and stream events, the standby-model
  switch logged and alerted. **WP-E13** `POST /v1/deals/{deal_id}/final-quote` and the `final_quote_needed` task
  (`crm_0029`).

**Tests:** Linux runner (production image), every package: `kx-core-crm` 390/390,
`kx-core-automation` 281 (0 failed, 4 skipped: no local redis-server), `kx-cms` 29/29, `kx-agent-framework` 285/285,
root `tests/` 560 (unit, spec, migrations up and down incl. `crm_0029` and `cms_0002`; 1 skipped: needs Redis):
1,545 tests, 0 failures. ruff, ruff format, mypy --strict (360 files) and import-linter (13 contracts): clean.
Found and fixed on the way: a hand-entered deal's own test sent no buyer name (#103 needs it while the phone is
unverified: the code was right); a "not confirmed" phone task now stays open until the buyer answers (a number
that only takes deliveries may still be someone else's), while "not sent" closes when the number works;
`test_won_lost_db.py` expected the old reopen takeover (WP-E11 now pauses the follow-ups); a 1 Dec automation
test drew random `+9715x` numbers, some of them invalid. Handoff pack regenerated (`make handoff`): every CRM and
CMS operation documents its problem+json errors. Not yet re-checked live: Hamthan's Postman run
(`live-test/RUN_FROM_SCRATCH.md` §6) covers them.

Hamthan runs the stack from scratch himself with `live-test/RUN_FROM_SCRATCH.md` (his own clone and stack `kxuser`).

## 3 Dec (afternoon): WP-E14 … WP-E22 built (Hamthan's answers to #126 … #142, and what was missed)

Hamthan answered the open questions of 2 Dec and asked for everything missed to be fixed and tested, then a live
test on the real platforms (Telegram first, with him as the salesperson and a colleague as the buyer, then
e-mail to outside addresses). Two answers were read two ways and were asked back the same day: the quote expiry
(**rule A**: a list-price quote has no end date, it expires only when a CRM price of one of its products
changes; negotiated, special-price and hand-priced quotes keep 7 days) and the website stop (**a stop counts only
on the channel it is said on; the website chat is never stopped**). Plan first (`V1_CHANGE_PLAN.md`), then code:

* **WP-E14 (#133)** "Hello," when the buyer's name is not known (quote message and the summary caption, which
  said "Hi , here's").
* **WP-E15 (#142)** the four switches no code reads are hidden and refused; deleted before go-live.
* **WP-E16 (#126)** a product without a price warns the manager and the MD (once a day per product);
  `GET /v1/products/unpriced`.
* **WP-E17 (#128)** READY_TO_CLOSE reminders: salesperson at 2 working days, manager at 4 (`crm_0030`).
* **WP-E18 (#129-#131)** rule A: no end date on list-price quotes; the `price_list.changed` event expires the
  outdated ones at once and drafts the re-quotes; the one click re-prices rises too and approves those drafts;
  no silent extension any more.
* **WP-E19 (#140, #147)** `kx.core.optout.where_said` everywhere (WhatsApp, e-mail and its unsubscribe link,
  Telegram, voice notes, calls, the AI's reading and tool); the confirmation says "on this channel" and goes
  only to the channel the stop was said on (found by the tests: a calls stop was confirmed on WhatsApp);
  the website chat records no stop.
* **WP-E20 (#132)** a deletion request also deletes the buyer's stored files.
* **WP-E21 (#141)** two SigNoz silence alerts in `infra/server/README.md` §5.
* **WP-E22** OPEN_QUESTIONS (every 3 Dec answer), GO_LIVE_CHECKLIST ("Blocks go-live / After go-live", #136),
  the stale lines of this plan, the hand-off pack, `live-test/RUN_FROM_SCRATCH.md` §8 (the real Telegram test:
  `live-test/compose/telegram.yml` and `live-test/scripts/telegram_forward.py`, which hands the bot's messages to
  the local stack because Telegram cannot reach a PC without a public address).

**Tests (3 Dec, after the last change; Linux runner, production image):** `kx-core-crm` 399/399, root `tests/` 561 (560 passed, 1 skipped: needs Redis; scenarios, spec, unit, migrations up and down incl. `crm_0030`), `kx-core-automation` 281 (277 passed, 4 skipped: no local redis-server), `kx-agent-framework` 288/288, `kx-cms` 29/29: 1,558 tests, 0 failures (5 skipped). ruff, ruff format, mypy --strict (362 files) and import-linter (13 contracts): clean. Found and fixed by the run: a stop for calls was confirmed with a WhatsApp message (now only on the channel the stop was said on), the tests that still expected "every channel", and three set-up slips in the new tests. Hand-priced lines keep the 7 days like negotiated ones (found in review: their price is a person's decision, so a catalogue change would never end them). Not yet tested live: the real Telegram and outside e-mail tests (`live-test/RUN_FROM_SCRATCH.md` §8) and the SigNoz alerts on Hamthan's SigNoz.


## 3 Dec (evening): the live Telegram test; WP-E23 and WP-E24 built

**Live test, part 1** (real Telegram, a colleague the buyer on @ArifaPackbot, Claude the salesperson through the
CRM API with real MFA, the real Claude model): welcome, no price in the chat, #126 manager notice, the special-price
and initial approvals and the quote PDF in Telegram all worked; six defects (report
`live-test/TELEGRAM_LIVE_TEST_3DEC.md`). **Part 2**: the whole flow with a scripted buyer through the real webhook
(`live-test/scripts/telegram_sim_buyer.py`, the stack on the fake Bot API for an hour): range, foil, order, quote,
ladder step, special price via the manager, accept, final quote, READY_TO_CLOSE, /stop (Telegram only). Each defect
was fixed, deployed and the conversation run again from the start (five buyers, D-2026-00023 … 00027).

* **WP-E23** (12 defects): the empty user turn Claude refused (system-started messages); foil search ranked below
  containers; an unrequested lid; "by email" / "to your phone" promises (the AI now gets the CRM's own
  `quote_channel`); consent recorded as "web_chat" on Telegram; no product list (the range from the CMS site map in
  every turn); talk about searches; "Hello again" and the contact question in every reply; "AED 0.406700"
  (`kx.core.money.plain`); "Total" without "before VAT"; and **a Telegram buyer's quote sent to WhatsApp and
  blocked** (Telegram now before WhatsApp without a written preference, for the quote and the order update).
* **WP-E24** (Hamthan: "my code won't load .env"): the `kx` command reads `./.env` (never over a set variable);
  every event loop is a SelectorEventLoop on Windows (psycopg refused the Proactor loop); `KX_DEV_PG_PORT` /
  `KX_DEV_REDIS_PORT` for the host side of the compose ports. Checked on Windows: `kx migrate` exit 0, `kx api`
  served the CMS page from the database, `kx worker --pool solo` ready. Runbook §9.
* New questions: #148 (quote "here and by email"), #149 (staff alerts while WhatsApp is not live), #150 (the
  special-price holding line offers "a sample or the lid option"), #151 (four-decimal ladder steps).

**Tests (3 Dec evening, after the last change; Linux runner, production image):** 1,571 tests, 0 failures,
0 errors (5 skipped: redis-server / Redis URL). ruff, ruff format (579 files), mypy (364 files), import-linter
(13 contracts), `kx map --check`: clean. Hand-off pack regenerated: no change from these work packages. Still to
do: the colleague's re-test on the real bot (report part 3).


## 4 Dec: WP-E28 built (a stage needs what it stands for; the same holes elsewhere)

**Found by Hamthan's CRM test (3 days):** the stage button moved a website-chat deal with no product, no contact
and no quote NEW → QUALIFIED → QUOTATION → NEGOTIATION, every move 200 (deal D-2026-00001, screenshots of 4 Dec).
Why the tests missed it: `check_transition` checked only the stage map (plus LOST's reason, WON's payment and
READY_TO_CLOSE's Approval 2), and the unit test `test_happy_path_is_allowed` asserted that every move passes with
no facts at all, so the test pinned the hole as correct.

* **The fix, in one place:** `kx/crm/rules.py` `StageFacts` (every fact False: a caller that forgets one is
  refused) and `STAGE_GATES` (QUALIFIED = basic level §8 #103; QUOTATION = a quote waiting for Approval 1;
  NEGOTIATION = a quote approved and sent; READY_TO_CLOSE = the latest version is the approved final; PAYMENT and
  WON = the advance). `move_stage` reads the facts from the database (`deals.service.stage_facts`), so the button,
  the AI and the jobs pass the same check. 422 `reason` codes: `needs_qualified` (+ `fields`),
  `needs_quote_waiting`, `needs_quote_issued`, `needs_final_quote`, `needs_payment`, `own_action`.
* **The button:** QUALIFIED by hand goes through `try_qualify(accept_basic=True)`: the level is kept, `deal.qualified`
  is announced and the Requirement Summary goes to the buyer (before: none of the three). PAYMENT and WON answer
  `own_action` (the payment form records the advance; "Mark WON" creates the order). The deal page has
  `next_stages`: the moves that will work now.
* **The same kind of hole elsewhere** (an audit of every CRM state change, each finding re-read in the code before
  fixing): a payment in any stage (now READY_TO_CLOSE / PAYMENT, the row written before the stage move); quotes
  revised after Approval 2, even on WON deals (now QUOTATION / NEGOTIATION only); a reopened final quote revised as
  "final", so Approval 2 and READY_TO_CLOSE without the buyer agreeing (now a revision, Approval 1); a change request
  "resolved" with the quote it asked to change (now a newer version, `no_new_version`); the manager's special price
  on closed deals or above the offer (now QUOTATION / NEGOTIATION, not above the current offer, §12.2 rule 1);
  Shipped without tracking and statuses dated in the future (§15.3); a special price rejected on the approval
  screen left the buyer's below-minimum request open for ever, so the AI kept its holding line and nobody told the
  buyer (now the same as "Decline special price", #101).
* **So it cannot come back:** a unit test fails if a stage is added to `TRANSITIONS` without a gate; a hypothesis
  property checks every (stage, stage, facts) against the gates and that `next_stages` offers only moves that pass.
* **Left for Hamthan** (decisions, not changed): #155 Admin on stock, "away" and records; #156 the manager's
  special price going live without a revised quote (T6).
* Docs: `V1_CHANGE_PLAN.md` WP-E28, `OPEN_QUESTIONS.md` #155–#156, the CRM API head (`scripts/handoff_heads/
  crm_head.md`: stage buttons and reason codes), hand-off pack and `FEATURE_MAP.md` regenerated.

**Tests (4 Dec, after the last change; Linux runner, production image, real Postgres):** `kx-core-crm` 424, 0
failures (10 new in `test_stage_gates_api_db.py`, the 4 Dec session replayed through the API; 7 new or rewritten in
`test_rules.py`, two hypothesis properties); root `tests/` 565 (564 passed, 1 skipped: needs Redis). ruff, ruff
format, mypy (364 files), import-linter (13 contracts): clean. `kx map` regenerated.


## 4 Dec (afternoon): #155 / #156 decided, the full SRS review, the 2 Dec bug tickets (WP-E29 … WP-E33)

* **Decided by Hamthan:** #155 Admin / IT, manager and MD keep stock, "away" and record edits (no change); #156
  the manager's special price goes to the buyer straight away (**WP-E29**: `negotiation.special_price_set`, the AI
  tells the buyer on WhatsApp / email / Telegram through the price guard).
* **Full SRS review** (§5–§24 against the backend, three read-only reviewers; every finding re-read in the code
  before a fix): **WP-E30** consent (a deletion request stopped one channel only; a buyer who wrote again after
  STOP never got an answer, §8.1 step 7; "send it by email as well" unsubscribed WhatsApp); **WP-E31** pricing (the
  AI confirmed a different quantity than the CRM drafted; the price was reopened after the final quote; a
  quantity in a cheaper tier kept the old price); **WP-E32** follow-ups and data (none on Telegram; the AI's
  follow-up after the final quote; site-chat replies did not cancel follow-ups; LOST proposals and closing
  reminders repeated daily; a deletion left the buyer's words in several places). The findings not fixed yet are
  listed in `V1_CHANGE_PLAN.md` ("Found by the 4 Dec SRS review, not fixed yet"); #157 (audit log and deletion)
  waits for Hamthan.
* **WP-E33**: the 2 Dec Postman run's tickets: 001, 002, 004, 006–011 fixed; 003, 012, 013 are not bugs (the SRS
  and decisions say so). Answers per ticket for the tester: `docs/handoff/ARIFA_TICKETS_STATUS.md`.

**Tests (4 Dec, after the last change; Linux runner, production image, real Postgres):** `kx-core-crm` 438,
`kx-cms` 29, `kx-agent-framework` 307, `kx-core-automation` 282 (4 skipped: redis-server), root `tests/` 574
(1 skipped: Redis): 1,630 tests, 0 failures. ruff, ruff format, mypy (364 files), import-linter (13 contracts):
clean. Hand-off pack and `FEATURE_MAP.md` regenerated.


## 4-5 Dec (night): the 4 Dec bug report (branch `Bug_Fix_1`, WP-F1 … WP-F11)

Hamthan's report (4 Dec, 23:13) and his four answers before the run (soft delete + deleted view; Telegram deep link;
live test from the Desktop repo, test contacts only; frontend repos `Arifaa-Pack/CRM`, `/CMS`, `/Website`). Plan
and root causes: `V1_CHANGE_PLAN.md` "4 Dec bug report fixes". Questions for later: `OPEN_QUESTIONS.md` #158–#172.

* **Code** (each WP its own commit on `Bug_Fix_1`): WP-F1 the second product never replaces the first (website
  conversation keeps its deal; ProductKey; no duplicate deal; line ids and other deals in every turn); WP-F2 no
  glued sentences; WP-F3/F4 quantities in the ERP unit, shipping cartons suggested and confirmed; WP-F5 staff pick a
  line's catalogue item (`line_not_matched`); WP-F6 exactly one MD; WP-F7 soft delete, deleted-items lists and
  restore (CRM + CMS; crm_0031, cms_0003); WP-F8 ERP import -> CMS packing drafts; WP-F9 Telegram deep link;
  WP-F10 one website visit keeps its deals (renew, merge); WP-F11 guard and prompt clarity.
* **Docs**: SRS lines *(updated 5 Dec)* (one-time permission; ⚠ Arifa must approve), the frontend hand-off
  `docs/handoff/BUGFIX1_FRONTEND_CHANGES.md`, API docs / OpenAPI / Postman / FEATURE_MAP regenerated, RUN_FROM_SCRATCH.
* **Live test** (stack `kxlive` from the Desktop repo, image `kxlive/app:bugfix1`, real Claude, fake Telegram Bot
  API, test staff; Claude as the buyer): `live-test/scripts/bugfix1_live.py` (every scenario checks its result and
  fails loudly); results `live-test/results/bugfix1/*.json`.

  Final run (5 Dec, after the last change): two_products 23/23, units_talk 12/12, grammar 15/15,
  quote_and_approve 12/12 (the AI-quoted 8342 container, 6 units = 6,000 pcs, approved by the salesperson: 200),
  telegram_link 11/11 (the t.me link joins the chat to the website buyer; the next Telegram message updates the
  same deal), deleted_items 7/7 (delete with reason, the deleted list with who / when / why, restore; a salesperson
  is refused; the MD is never deleted), three_products_and_lid 16/17 (the "45 cm cling film" exists only as an ERP
  item with no website product, so the AI could not find it: OPEN_QUESTIONS #173). The live runs also found three
  defects, fixed the same night: an explicit `units` field (the AI re-saved "6" as pieces), a pack written as the
  unit, and the same product named differently treated as another product.

**Tests (5 Dec, after the last change; Linux runner, production image, real Postgres):** `kx-core-crm` 456 (+ 98
re-run after the last two fixes), `tests/db` 36 (migrations up and down, crm_0031, cms_0003), `kx-cms` 32,
`kx-agent-framework` 318, `kx-core-automation` 282, root `tests/unit` 168, `tests/spec` 293: 0 failures. ruff,
ruff format, mypy --strict, import-linter (13 contracts): clean. Hand-off pack and `FEATURE_MAP.md` regenerated.

## 8-9 Dec: debug logging for local end-to-end tests (branch `Debug_Logs`, WP-G1 … WP-G7)

Why: a negotiation "froze" in Hamthan's e-mail test and neither SigNoz nor `docker logs` showed why (plan:
`docs/V1_CHANGE_PLAN.md`, "8 Dec debug logging"). Built: one log line per business step in every package, each
line carrying its request / job / deal / message ids; texts only with `KX_LOG_CONTENT` (local; production refuses
it); `kx debug deal` with "Waiting for:"; the `debug.yml` add-on, a local SigNoz starter and a log-capture script;
`live-test/DEBUGGING.md`.

Found on the way: structlog's JSON stack traces listed every frame's local variables (job args, buyer texts, quote
figures being computed), unmasked, in production too. They are now off (WP-G3). Loggers cached before telemetry
started never forwarded to SigNoz (the forwarder went into a new processor list): now changed in place (WP-G2).

Tests: `tests/unit/test_logging_debug.py` (ids, content switch, allow-list, production refusals, job / request /
refusal / vendor / model / journal lines, the verdict rules), a log check in
`test_auto_outbound_db.py` and `test_telegram_channel.py`, `tests/db/test_debug_story_db.py`. On Windows: root
unit + spec and every package's non-DB tests pass; ruff, mypy --strict and import-linter clean. The DB tests run
in the Linux runner (`live-test/scripts/pytest_in_linux.sh`), which needs Docker Desktop running.


### 9 Dec: errors and warnings made unmistakable (WP-G8, same branch)

Hamthan asked whether the setup shows errors and warnings clearly, with no restriction in local tests (on the
server only secrets hidden). Checked against the real output, it did not: library records (Celery's "Task …
raised unexpected", uvicorn, SQLAlchemy) printed as a bare sentence with no level, time or ids; `job.retry`,
`http.refused` and `llm.error` hid their message behind `KX_LOG_CONTENT`; a retried job had no stack trace;
the readable renderer would write colour codes into `docker logs` files.

Built: library records go through the same structlog renderer (time, level, source logger, ids, stack trace;
Celery's copy of our own stdout passes unchanged); error and warning messages always in the line, `job.retry`
with its stack trace, `job.failed_final` with `error=`; colours only on a terminal; local-only switches
`KX_LOG_MASK=false` and `KX_LOG_LOCALS=true` (each frame's variables, Python's plain format so a Windows
terminal can print it) and every state field with `KX_LOG_CONTENT`, all three refused in production and on in
`debug.yml`; `capture_logs.ps1` keeps each container's own order, keeps a stack trace with its line, always
writes `<run>_errors.log` and prints "ERRORS: n WARNINGS: m" with the kinds; `live-test/DEBUGGING.md` section 4
"Errors and warnings" and section 8 (local vs server).

## 9 Dec: detailed logs on the server, the DEBUG switch, where / who, the whole AI turn in Phoenix (WP-G9 … G15)

Hamthan's decisions (9 Dec): after deploy he works only from SigNoz and Phoenix, so the server must show what a
local debug run shows, only secrets hidden (SRS §22 changed with his one-time permission, ⚠ Arifa must approve,
OPEN_QUESTIONS #174); INFO plus a runtime DEBUG switch; stack-trace variables on the server too; SigNoz logs 30
days. And Phoenix must show every detail of the AI calls (memory, history, summaries, channel, endpoint, errors and
where).

Built (one commit per WP on `Debug_Logs`):

- **WP-G9** (21842fd) secret scrubber, always on: registered secret values (the settings' SecretStr fields, DSN
  passwords, `*_KEY / *_TOKEN / *_SECRET / *_PASSWORD` env, `arifaa_pack.secrets_scan` at every process start),
  credential formats (Telegram, sk-ant, sk-, gsk_, AIza, Telnyx, AKIA, JWT, Bearer, DSN, PEM, `?t=`), secret-named
  fields and stack-trace variables -> `[secret]`; before the PII mask (which cut a bot token in two); on stdout,
  the SigNoz forwarder, library records, FastAPI span URLs and Phoenix.
- **WP-G10** (07f6908) production allows the three detail switches, still refuses `KX_LOG_SQL` and refuses the
  detail switches when no secret was registered; `pack.env.example` INFO + content + unmasked + locals.
- **WP-G11** (0fcfe58) the DEBUG window: everything or one deal, at most 4 hours, in Redis, read every 15 s by
  each process; `kx log debug`, `GET/POST/DELETE /v1/admin/logging/debug` (admin / MD, MFA).
- **WP-G12** (6d20fba) `where=` on every line, `raised_at=` on exceptions and refusals, `(at …)` in a failed job's
  last_error, `user_id` / `user_role` on staff requests, Python warnings logged: #153 closed.
- **WP-G15** (3476155) Phoenix: one trace per turn with session (conversation), buyer, channel, trigger, endpoint,
  memory (summary, replayed turns, other channels), the router's decision, every model call as chat messages with
  tools, tokens and stop reason, TOOL / RETRIEVER / GUARDRAIL spans, summaries, errors with where; the 128-attribute
  span limit raised.
- **WP-G13** (284d21a) the SigNoz collector's `transform/kx_secrets` (second layer).
- **WP-G14** docs: SRS §22, CLAUDE.md, OPEN_QUESTIONS #174 (and #153 done), server README §5 (retention, access,
  saved views, alerts, disk), GO_LIVE_CHECKLIST, `live-test/DEBUGGING.md` sections 8-11, `debug.yml`.

Tests: `tests/unit/test_secret_scrub.py` (new), `tests/unit/test_logging_debug.py`, the agents' `test_tracing.py`;
the Windows suites (unit, spec, every package, not DB) pass, `ruff`, `mypy --strict` (378 files) and the import
contracts clean (the one ruff finding, S608 in crm_0031, was there before).

Still to do: the DB tests in the Linux runner (Docker Desktop was off); load the collector config once in the local
SigNoz v0.129.0 to confirm the release has the `transform` processor; the local "server rehearsal" (plan step 3:
pack.env-like settings, a forced vendor error with a real-looking token, `kx log debug --deal`, Phoenix).

## 15 Dec: website chat quality (WP-H1 … H6)

Hamthan's live website transcripts (live.yml, Groq / Gemini through the test proxy) replayed against the kxuser
stack with a scripted visitor (`/v1/public/sessions/*/messages`, SSE). Before: "Let me check with our sales team."
alone on most turns (proxy stats: Groq 429 on all three models, every Gemini call 400 "missing thought_signature",
28 all-failed in one conversation), hold lines on "send me the quotation", "send it on WhatsApp" for a visitor who
never chose, no page moves on "navigate" / "that page". After (four replays, 25 turns): no failed turn
(`all_failed` 0), every reply ends with a question, the page moves on every show / go-to request, the visitor is
asked WhatsApp / email / Telegram before anything is promised or qualified, details typed in the chat are used
(no card, no enquiry-page redirect), the Telegram link is always given. SigNoz: the proxy's attempts and
fallbacks (`kx-llmproxy`), no anonymous `<sys>:0:` warnings; Phoenix: one trace per turn.

Tests: `kx-agent-framework` unit 100 % pass, root unit + spec pass, `make lint` parts clean (one pre-existing S608
in crm 0031, two pre-existing format diffs in migrations). DB tests on a throwaway Postgres: every test touched
passes; the failures left are the Windows-only PDF engine (WeasyPrint GTK) and two that fail on the unchanged
code too (`test_quotation_waits_durably_and_resumes` pool timeout, `test_the_story_of_a_deal_whose_buyer_got_no_answer`).
The full DB gate stays on the Linux runner.

WP-H7 (same day, Hamthan: "email extraction is not happening correctly; many times not at all"): replays against
the stack with the real models: a typo ("ismail@gmial.com") asked once ("did you mean ...@gmail.com?") and saved on
"yes"; a spelled-out address ("ismail dot N at gmail dot com") read in full, asked once, saved; "no, it is
hamthan@kairoxaitech.com" saved the correction; two addresses asked about once; plain addresses saved before the
AI answered (no card, no repeat). Found on the way: the price guard read the digits of an email address as an
amount (blocked reply + hand-over), fixed in `kx.core.price_guard`. Tests: `tests/unit/test_contact_text.py`
(table + hypothesis), the price guard spec, four website DB tests.

## 15-16 Dec: Hamthan's answers in question rounds; the 16 Dec build plan

No code changed in these rounds: each answer went into `docs/OPEN_QUESTIONS.md` part 3 ("Decided 15 Dec" /
"Decided 16 Dec (Hamthan)") with the work package that builds it.

* **15-16 Dec, the contact details and the chat:** #175-#180 decided on 15 Dec (contact details by chat text only on
  every channel, no card, form or ticks; consent from the buyer's own typed words; one short check when in doubt;
  the contact check with a double tick ✓✓; the CRM pipeline by buyer), then #181-#188 (the "already registered"
  flow, returning visitors, what is asked and when, a name from an email signature, a strong model for doubts) and
  the new decisions #291-#314 (test with paid models, chat style, page moves, no predefined keywords #301 and what
  stays fixed, thinking steps, voice speed, clear errors).
* **The tester's two 5 Dec lists** (Fathima Nishath, "ARIFA – Fixed Issues" and "ARIFA – Not Fixed Issues", 102
  items, refs F- / N- / K-): checked against the code on 15 Dec (part 1.9, rows 189-290) and all answered by Hamthan
  on 16 Dec in 29 rounds, with the new decisions #315-#325 (authentic testing, CRUD on almost every field and what
  stays read-only, the stage flow without a PAYMENT stage, transport, translations for the salesperson, six buyer
  languages, price tiers only). **Nothing is closed until the whole application passes several end-to-end scenarios
  (#316).**
* **The 19 older questions** of 2-5 Dec (#144, #145, #148-#151, #154, #157, #158, #161, #162, #164, #165,
  #167-#170, #172, #173) answered on 16 Dec, and #326 (the test models: one Gemini Pro call reads a money turn, Flash
  writes the reply; target under 10 s a money turn). #153, #159, #160, #163 and #166 were answered with the tester
  items (the logging work of WP-G1 … G17, #282, #284, #267, #317).
* **Questions for Arifa:** one list in OPEN_QUESTIONS part 1.10, each with what is built meanwhile; Hamthan asks
  Arifa later (#289).
* **The build plan** (`V1_CHANGE_PLAN.md`, "16 Dec build plan"): A = WP-H11 (the authentic test stack) → WP-H9 →
  WP-H8 → WP-H10 → the live end-to-end test → WP-H12; frontend owners Rizwan (website) and Nishath (CRM, CMS);
  everything pushed to `Debug_Logs` at the very end. Replaced later on 16 Dec by the 18 steps below.
* **Commits** (local on `Debug_Logs`): `0f08664` WP-H1 … H7 (code), `1cfb2d3` the live-test proxy and mail bridge
  (WP-H5, WP-H6), `6160b60` the WP-H1 … H7 plan and progress and the decisions of 15-16 Dec (#175-#188, #291-#314),
  `a29812c` the 102 tester items, #315-#325 and part 1.10, `60cbe87` the 19 older questions and #326, `f004ea7`
  WP-H11, `14e81ea` the `dnspython` 2.9.2 dependency for the MX check (#144, Hamthan's OK of 16 Dec; the check
  itself comes with WP-H12) and the Linux test runner on the `kairox/app:local` image.

## 16 Dec: milestone A built (WP-H11): the product tested as it runs on the server (#315)

Hamthan (16 Dec): the live-test stack put test code in the product's path (an AI proxy that sent Claude calls to
Groq / Gemini, a "fakes" container for WhatsApp, calls, SES, Telegram and storage, a mail bridge), so it was not an
authentic test. Built in one commit (`f004ea7`):

- **Product:** `KX_PLATFORM__LLM_PRIMARY` (claude | gemini), the AI that answers first; with gemini, Claude (when its
  key is set) is the standby. The Gemini model per tier is a setting (`KX_APP_GEMINI_MODEL_FAST` / `_SMART` /
  `_JUDGE`); start-up refuses gemini-first without its key; `kx platform show` lists it. Production keeps `claude`
  until the side-by-side test (#294).
- **Local stack = the root `docker-compose.yml`** with the server's processes: worker (queue `kx`) and worker-ai
  (queue `kx.ai`, threads); a `storage` profile (MinIO, the S3 API of R2) and a `tunnel` profile (Cloudflare quick
  tunnel, so Telegram calls the product's real webhook); the API port is a setting (`KX_DEV_API_PORT`).
- **Postgres health checks over TCP** (local and server): on the first start the set-up server answered on the
  socket only, so `migrate` met "connection refused".
- **#154:** the OTLP exporter's retry messages show once per 5 minutes, not every few seconds; the local stack
  exports nothing while `KX_APP_OTLP_ENDPOINT` is empty.
- **live-test:** the AI proxy and the mail bridge removed; the old `live.yml` stack, its add-ons and the dated
  one-off scripts moved to `live-test/archive/`; `local-stack.env.example` holds every setting of the authentic
  stack; `RUN_FROM_SCRATCH.md` rewritten (project `kxlocal`; logins before the data load); `telegram_tunnel.ps1`;
  `website_live_api.py` sends the Turnstile test token and takes `--project`.

**Checked on the developer's PC (16 Dec):** a fresh stack built and started (`migrate` exit 0), mail set up, data
loaded (128 CMS documents, 78 website products, 320 ERP items of which 105 for sale, all priced with test prices,
223 knowledge chunks). The website test (`live-test/scripts/website_live_api.py`) passed against the real product:
76 model calls, all Gemini 3.8 Flash (median about 2 s, the longest 7 s), Claude never called; the pages moved,
Arabic was answered in Arabic, no price in any reply; the deal, the WhatsApp consent and the enquiry note were
saved. Turns took 5-22 s because a turn makes about 8 model calls: fewer calls per turn (#326) and the 25 s turn
limit (#243) come with WP-H9, voice speed with WP-H10. Report: `live-test/TEST_REPORT.md` §18.

Tests: 378 unit / spec passed; ruff, mypy --strict, import-linter clean.

Not done yet: the Cloudflare tunnel for the real Telegram test (starting it needs Hamthan's permission), a buyer's
e-mail sent to the local mail server, voice; the data loader still seeds two fake WhatsApp channel accounts (they go
when the safe loader is committed, #259). Next: WP-H9.

## 16 Dec: one session, step by step; the last answers (#327-#330); the documents (step 1)

* **Parallel agents tried and stopped.** To go faster the work was split into units for parallel agents (up to 14
  at once). They hit the 5-hour usage limit within minutes; runs with 4, 6 and 3 agents followed, and Hamthan then
  chose **one session, no agents**. No agent code was committed; the partial work of two units (the AI router, the
  AI runtime) is kept as patches outside the repo and is the starting point of steps 2 and 3. The unit design (the
  interface names, the migration numbers in order: `crm_0032` …, `agents_0011` …, `automation_0012` …, `cms_0004` …)
  stays.
* **How the work runs (Hamthan, 16 Dec):** documents first, then the backend step by step, then the frontend code;
  the Word copies are made once the product is built; each step ends with its tests passing, a local commit and a
  short update; push to `Debug_Logs` at the very end. The 18 steps with their hours: `V1_CHANGE_PLAN.md`, "Steps
  and hours" (about 57-61 h).
* **The last answers of 16 Dec:** #302 no answer is not a stop; #209 a hand-typed price goes to the manager only
  below the minimum, a product with no tier still to the manager; #319 the delivery date is required for the full
  QUALIFIED; #327 a revised quote keeps the deal in NEGOTIATION with the badge; #328 Gemini prices in the AI spend
  cap; #329 no work-package numbers in the SRS; #330 the day-10 follow-up reason is written by the AI and never offers
  a sample or a lid; #297, #303, #279 and #173 as Claude suggested. OPEN_QUESTIONS part 1 now holds only what waits
  for Arifa (1.1, 1.10); sections 1.2-1.9 are one-line pointers to where their rows went.
* **Step 1, the documents (16 Dec):** the SRS (7th one-time permission: the lines the 15-16 Dec decisions change,
  marked *(updated 16 Dec)* and "⚠ Arifa must approve"), CLAUDE.md (two new rules: no predefined keyword lists,
  #301; live tests run the real product, #315), CONTRACTS, ARCHITECTURE, DATABASE, PLATFORM_MODES, LOCAL_DEV,
  DEPLOYMENT, REUSE_CATALOGUE, GO_LIVE_CHECKLIST, the server README and runbooks, the live-test guides and report
  (§18), CLAUDE_MEMORY; the hand-off folder: `FRONTEND_CHANGES_16DEC.md` (new: every frontend change of 15-16 Dec, by
  owner, with the backend step it waits for), `ARIFA_TICKETS_STATUS.md` (the 102 items of the 5 Dec lists with their
  decisions), notes in the older pages and the API heads, the generated API documents regenerated. Not regenerated
  yet: the Word copies (after the product is built).

## 16 Dec: step 2 built (WP-H9 part a): the AI reads the buyer's words; no word list decides (#301)

Started from the partial work of the stopped agent run (its patch, reviewed and finished here).

* **The router** (`kx/agents/router/service.py`) routes from the deal's state alone: an opt-out is silent, a
  channel a person took over is quiet (then the holding line after the fallback hours), every message after a
  quote goes to the deal graph, before it to the conversation agent; won and lost deals keep their roles. The
  price, counter, agreement, payment, change and topic words are gone with `arifaa_pack/topics.py`,
  `TopicWords` and `PAYMENT_TOPIC` (#244-#250, the tester's K-1 ... K-5).
* **The deal graph** (`graphs/deal.py`) makes ONE reading of each message after a quote on the SMART tier, with
  the conversation's last turns and the quotation as the buyer saw it: the intent (counter, acceptance in any
  wording, question, change, refusal, closing, other), the numbers the buyer wrote (a price the buyer never
  wrote is dropped), the payment part, and whether it is about the request our team is deciding (#247-#251);
  the FAST tier writes the reply (#326). A message about something else goes to the conversation agent. The
  fixed lines (holding, change request, payment, special price) keep only their fixed sentence and the AI writes
  the question after it, never a sample or a lid on its own (#150; `graphs/hold.py`); when the model fails, the
  question comes from what the deal still needs.
* **The first quote at full qualification** (#246): the CRM drafts it when the deal is fully qualified and has a
  channel (`jobs.on_deal_qualified`), with no price word from the buyer; the AI's own request in the same turn
  and a replayed event find the version waiting and never draft twice (both take the deal row first).
* **The cover line (D9)**: the quotation graph wrote it in the turn that asked for the quote; now that the CRM
  drafts the quote, the AI writes it when Approval 1 opens (`quote.submitted.v1`, new handler
  `agents.cover_note`), on the FAST tier, once per event, never with an amount; a line already on the version is
  never replaced. Without it the CRM's approved variants are used, as before.
* **Payment before a quote** goes to the salesperson with the payment line ("{name} will go through the
  payment details with you"), not the change-request line that promised an updated quotation (#7).
* **Model tiers (#326):** the quotation role and the role that answers other questions on an open quote moved to
  the FAST tier (the money is read once on SMART); the price second opinion, a hard read, moved to SMART. To
  measure at checkpoint 2 (step 14): a priced reply can now take a SMART reading, a FAST reply and a SMART
  second opinion; the target is under 10 s.
* **The daily AI cap counts Gemini (#328):** `kx/agents/runtime/runs.py` prices Gemini by family (Gemini reports
  the version it ran, e.g. `gemini-3.1-pro-preview` for the alias `gemini-pro-latest`): Flash $1.50 / $0.15
  cached / $7.50 per 1M (its 2027 price, so the cap never counts less than the bill), Flash-Lite $0.30 / $2.50,
  Pro $2 / $12 (above 200K prompt tokens $4 / $18; Google's price page, 16 Dec). A model without a price logs
  `agent.model_unpriced` once (cause `model_unpriced`).
* **Also:** `docs/FEATURE_MAP.md` regenerated (stale since WP-H6: relay every 2 s, mail read every 10 s; the new
  `quote.submitted.v1` subscriber); the lint note on CRM migration 0031 (its table names are a constant); the
  Linux test runner no longer copies `.claude/` (Claude Code's agent worktrees, 764 MB) or `data/`.
* **Tests:** the scenario tests, the stop-reading tests and the tier tests follow the new flow (the quote is
  asked for with `request_quote`, the reading comes first after a quote, the fixed lines end with the AI's
  question, D27 tiers as #326 changed them); new: `test_ai_router.py` (the reading, the hold, the tiers),
  `test_cover_note_db.py` (the cover line), the Gemini costs, the AI deal drafted once at full qualification.
  Non-database: 1,377 passed, 0 failed. Database (Linux runner, one session per package, as their `conftest`
  imports need): scenarios and agents 129, CRM 241, automation 131, CMS 15, root db and integration 41 (1
  skipped), all passing; `test_debug_story_db` made deterministic (its Telegram message, dated in whole seconds,
  sorted before the deal created in the same second now and then). Ruff, mypy --strict, import-linter clean.
* **Not done here:** the translation review workbook still shows the old endings of the fixed lines (the
  sample / lid question): it is refreshed with the other text changes in step 15.

## 16 Dec: step 3 built (WP-H9 part b): how a chat reply reads

Started from the partial work of the second stopped agent unit (prompts, question order, texts, contract fields),
merged with step 2 and finished here.

* **Short replies (#292):** the base prompt asks for one to three sentences and one follow-up question; a chat
  reply longer than that is logged (`turn.reply_long`) so long replies can be found and the prompt tuned.
* **One emoji (#295):** at most one in a website, WhatsApp or Telegram reply, none in an email: the prompt rule
  and a check on the AI's own reply (`kx/agents/guard/text.py` `one_emoji`; a family or skin-tone emoji counts
  as one).
* **The AI says what it is (#229):** the first reply of every conversation, on every channel, says it is the
  company's AI assistant: when the AI's own reply does not, the editable line `ai.assistant_intro` ("I'm
  {company}'s AI assistant.", six languages) goes in, after a short greeting ("Hello Ahmed!") or first. The app
  passes the company's name (`AgentService(company_name=...)`). This also applies to a first reply that is the
  safe reply or a guard's line.
* **Closing read by the AI (#309):** the fixed thanks / bye list is gone. When a reply asks nothing, one FAST
  reading of the buyer's message and our reply decides whether the buyer is closing (then a warm goodbye with
  no question); otherwise, or when the reading fails, the next question is added (WP-H3).
* **What the AI asks, and when (#184, #183, #298, #238, #322):** product and quantity; on the website where the
  quotation should go and that address; the name once; the delivery place; then by when (the needed-by date,
  worked out from today's date, which the AI now sees in the buyer's time zone) and collect-or-deliver, each
  once. The fallback question never asks a detail our earlier replies asked. On WhatsApp and Telegram a missing
  email is asked once, after the Requirement Summary, with the reason. The check of the AI's own wording for a
  known detail comes with step 6.
* **Collect or deliver (#322):** `deal_requirements.delivery_terms` ('collect' / 'deliver', migration
  `crm_0032`) on the deal, in the AI's facts and in the staff API (`RequirementIn` / `RequirementOut`); the AI
  never prices freight, the salesperson adds it as a separate quotation line.
* **No contact card, no form (#176, #177, #306):** the AI's `ask_for_contact` and `fill_enquiry_desk` tools are
  gone; the AI reads the buyer's choice of channel (no word list), and the buyer's own message goes with it as
  the consent proof (`consent_wording`, kept by the CRM with the channel and the time).
* **Moved:** the contact check (#179) to step 7: it shows the buyer their stored phone and email, which the AI
  never sees, so the backend builds that message with the ✓✓ storage.
* **Tests:** the question order, ask once, the buyer's words as consent, no card, the closing reading, the
  emoji check, the intro and the facts (`test_next_step.py`, `test_reply_style.py`, `test_step_limit_handover.py`);
  the collect-or-deliver answer saved (`test_delivery_terms_db.py`); the tests of first replies now expect the
  intro, and scripted turns whose reply asks nothing script the closing reading. Non-database 1,385 passed;
  database: agents and scenarios 116, CRM 242, root 41 (1 skipped), all passing; ruff, mypy --strict,
  import-linter clean.

## 16 Dec: step 4 built (WP-H9 part c): the automatic stage flow, no PAYMENT stage

* **The flow (#319, #320, #198):** NEW -> QUALIFIED by itself at the FULL level, which now needs the needed-by
  date too (without it the deal is BASIC and the salesperson moves it on; the AI asks for the date once). The
  quote is drafted right away (step 2) and the deal stays QUALIFIED with the "Quotation in progress" badge
  (`quotation_in_progress` on `GET /v1/deals` and `GET /v1/deals/{id}`) until the approved quote is sent: then
  QUOTATION (`grants.consume_grant`). Any buyer message after the quote reached them moves QUOTATION to
  NEGOTIATION (`jobs.on_message_received`); a quote only approved never counts (`needs_quote_sent`). The final
  quote approved (Approval 2) and sent moves the deal to READY_TO_CLOSE.
* **A revised quote keeps NEGOTIATION (#327)**, with the badge; there is no NEGOTIATION -> QUOTATION move any
  more. A quote in progress can be revised while the deal is QUALIFIED.
* **No PAYMENT stage (#321, #193):** gone from the code and the database (migration `crm_0033`: a deal in
  PAYMENT moves back to READY_TO_CLOSE with a stage history row; `deals.stage` allows the seven stages left;
  old history rows that name PAYMENT read as READY_TO_CLOSE). WON straight from READY_TO_CLOSE; Mark WON
  (`POST /v1/deals/{id}/won`) takes the advance (`advance`, optional); a payment is recorded in READY_TO_CLOSE
  or on a WON deal (a later balance) and never moves the stage.
* **A separate order (#223):** `open_new_deal(separate_order=true)` from the AI; the CRM opens a new deal even
  for a product the buyer already has a deal for.
* **Also:** stage history now uses the same clock as the move (the reply-after-the-quote check compares with
  it); a staff final quote before any quote was sent says `quote_not_sent`.
* **Tests:** `test_rules.py` (the map, the gates, the date for FULL), `test_stage_flow_16dec_db.py` (drafted ->
  badge, sent -> QUOTATION, a reply -> NEGOTIATION, no PAYMENT, WON with the advance and a later balance, a
  separate order), the separate-order tool; the test helpers that qualify deals give the delivery date, and the
  tests of the old flow follow the new one. Non-database 1,386 passed; database: CRM 246, agents and scenarios
  116, automation 130, root 41 (1 skipped), all passing; ruff, mypy --strict, import-linter clean.

## 16 Dec: step 5, part 1 built (WP-H9 part d): the website chat while the AI works

* **Thinking steps (#313):** the website stream sends `status` events (`{"step", "text"}`): "Preparing your
  answer…" at once, then at most one line per kind of tool step ("Looking up aluminium containers…", "Checking the
  8325 container packing…", "Checking the details for you…", "Preparing your quotation request…"); editable texts
  `ai.status_*` (English, Arabic); a line that would carry a price gives the general one. The tool wrapper sends
  them (`runtime/middleware.py`), the website passes the stream (`InboundTurn.on_status`).
* **25 seconds at most (#243):** a website turn stops waiting after `KX_APP_WEB_TURN_SECONDS` (25): the visitor
  gets the short line and the next question, the log names the models (`cause=website_turn_slow`).
* **Telegram on the enquiry card (#226):** `channel: "telegram"` on `POST /v1/public/enquiries`; the answer carries
  `telegram_url` (the signed link to the bot).
* **The page follows the product named (#293, #305, #296):** a family name moves the page at any length, with no
  "show me" word (a product code still opens the product); the AI names at most five products of a family,
  never a price, then points to the page and offers to narrow it down. A new navigation vector covers it.
* **Clear website errors (#312, #224):** a failed turn says what happened and to send the message again; the day's
  limit says to use the form; both with `cause=` in the log.
* **Tests:** the status lines (first at once, a price never in one), the family at any length, the stream order
  (status, action, words); non-database 1,388 passed; database agents and scenarios 116 passed; ruff, mypy
  --strict clean.
* **Next, part 2:** the browser key (#182), the "continue the chat" link (#299) and the greeting for new visitors
  (#233, #308).

## 16 Dec: step 5, part 2 built: returning website visitors and the one greeting for new ones

* **The browser key (#182):** the website sends `visitor_key` (kept 90 days in the browser) on session start; only
  its SHA-256 is stored (`visitors.visitor_key_hash`, migration `agents_0011`); the same key in the last 90 days is a
  returning visitor. Linking it to the buyer for the salesperson comes with step 7.
* **The "continue the chat" link (#299):** `kx.core.signed.continue_token` (30 days; its claim is not a session's,
  so neither token stands in for the other). `POST /v1/public/sessions` takes `continue_token` and answers
  `continued`: the visit opens on the buyer's deal while it is open; an old or broken link is an ordinary visit.
  The link (`<website>/?continue=<token>`, text `buyer.continue_chat`) is in the quotation message (the CRM, through
  `CrmDeps.continue_link`, signed by the app with the website's session secret) and the Requirement Summary email
  (event field `continue_url`); the WhatsApp summary template needs Meta's approval first (GO_LIVE A13b).
* **One greeting for a new visitor (#233, #308):** the website sends a `greeting` event after about 40 seconds; the
  FAST model writes one greeting from the page (what the assistant can do, a question that fits the page), with the
  AI line (#229), no price, at most one emoji; once a visit, never after the visitor wrote, never for a returning
  visitor or a continued chat. It creates no deal: it waits on the visit (`visitors.greeting`) and joins the chat,
  and the deal's timeline, when the visitor writes, so the AI does not introduce itself twice. Its cost counts in
  the AI budgets.
* **Nudges (#176):** the enquiry nudge no longer brings the contact card; the contact-page nudge no longer promises to
  fill the form ("Tell me here what you need and I will pass it to our sales team").
* **Tests:** `test_website_returning_db.py` (the token, a new visitor's greeting and no deal, the greeting joining the
  chat, a returning browser, a continued chat); non-database 1,389 passed; database: website 36, CRM 246,
  automation 130, root 41 (1 skipped) passing; ruff, mypy --strict, import-linter clean.

## 16 Dec: step 6 built (WP-H8 part a): the AI's contact tools

* **What became of a typed detail (#175, #181, #188):** `CrmGateway.set_contact` now answers a `ContactOutcome`
  (phone and email each saved, registered to another saved buyer, or none; the visitor proved to be a saved
  buyer). A registered detail is never copied (D-4); the other one becomes the new buyer's main channel. The AI
  asks the visitor once to check the registered detail, then says the fixed line (`ai.already_registered_phone`
  / `_email`, English, Arabic), never whose it is.
* **Both details other buyers' (#297, #300):** the visitor checks them once, then hears `ai.details_registered_both`
  with the deal's salesperson's work phone and email (from the CRM profile, never a private mobile); the
  salesperson has the note. The CRM action "these details now belong to a new buyer" comes with step 7.
* **A saved buyer with another name (#241):** the record stays; the typed name becomes a note for the salesperson.
* **Names from email (#185):** a new email contact is named from its address (`name_from_email_address`: role
  addresses such as info@, sales@, accounts@ give none); on email the AI may take the name from the signature of
  the buyer's own newest message (never quoted or forwarded parts). The contact check (step 7) confirms it.
* **The stronger model for hard reads (#186):** the website contact reader already reads a doubt on SMART; email
  names are rules.
* **WhatsApp click-to-chat (#165):** with `KX_AUTO_WHATSAPP__DISPLAY_NUMBER` set, the website AI's
  `offer_whatsapp_link` gives a wa.me link whose prefilled message carries a 24-hour signed reference; automation
  reads it from the buyer's first WhatsApp message (`inbound.website_ref`), and the CRM joins the number to the
  website buyer as verified (`link_whatsapp`; a saved buyer's number moves the visit to them). Works once
  WhatsApp is live (GO_LIVE A13c).
* **Moved:** the second channel for a quote (#148: "here and by email") to step 11, with the CRM's sending.
* **Tests:** the AI's answers per outcome, the wa.me link and its reference, the CRM outcomes (one registered,
  both other buyers' with the work contact, a saved buyer's new name as a note), `link_whatsapp` (a new number, a
  saved buyer's); non-database 1,392 passed; database: agents and scenarios 121, CRM 251, automation 130, root 41
  (1 skipped) passing; ruff, mypy --strict, import-linter clean.

## 16 Dec: step 7 built (WP-H8 part b): who the buyer is, in the CRM

* **The contact check (#179, #187):** once the CRM holds the buyer's name, a phone or an email, and the delivery
  country, the backend adds one message after the reply (`ai.contact_check` with the labels `ai.check_*`, six
  languages; the country by name) with the stored values, only those not confirmed yet and never the same ones
  twice (`contacts.contact_check`: short hashes of what was shown and confirmed, crm_0034). The AI's own history
  keeps only which details were shown, never the values; on the buyer's next message one FAST reading (#301)
  says which they confirmed and which they say are wrong (`CrmGateway.confirm_contact`). A full yes is the double
  tick (`contacts.confirmed_at`; `confirmed` on the contact, the deal and the board); a changed detail loses it
  and only that detail is shown again. The quotation never waits. Not on calls, after a hand-over, or when a
  detail in doubt is asked that turn. **To confirm:** the check needs a phone OR an email (not both).
* **The board by buyer (#180):** `GET /v1/deals/buyers` (one card per buyer with their deals; `identified` false
  for a website visitor not identified yet); every deal row carries `contact_id`, `buyer_name`, `buyer_confirmed`,
  `buyer_identified`; `GET /v1/deals?contact_id=`.
* **Staff corrections (#216, #217) and "these details now belong to a new buyer" (#297):** `PATCH
  /v1/contacts/{id}` takes the phone, email and Telegram id (and a note); another buyer's value gets 409 with the
  reason (D-4, never merged). `POST /v1/contacts/{id}/claim-details` (note required) moves a detail from the buyer
  that held it, kept there as an expired detail (`contact_expired_details`, crm_0034; not readable by the
  reporting role) and listed on the contact (`expired_details`). Anonymising a buyer clears their check hashes and
  their expired values.
* **"Probably <buyer>" (#182):** the first message of a visit from a browser that came before sends the earlier
  visits' deals to the CRM (`CrmGateway.note_probable_buyer`), which notes "Probably <name> ..." once on the new
  deal (timeline kind `probable_buyer`) when one belongs to a saved buyer; nothing moves, the AI is told nothing.
* **Already there:** a typed detail registered to another buyer is never copied (only the other one is kept,
  step 6).
* **Tests:** the check's message, history line and reading, when it is not added; the CRM check (once, the double
  tick, only the changed detail, a wrong detail), the board by buyer (rows, cards, pages, a salesperson's view),
  the staff edit (409), claim and expired history with anonymising, the probable-buyer note once; the website end
  to end (the visitor reads the values, the stored turn does not hold them; the yes is confirmed; the earlier
  deal sent on the first message only); scenario 10 now ends with the check. Non-database 1,402 passed; database:
  CRM 256, agents and scenarios 123, automation 130, root 41 (1 skipped), CMS 15 passing; ruff, mypy --strict
  (389 files), import-linter clean.

## 16 Dec: step 8, checkpoint 1: the whole product tested, the website chat live

* **Tests:** every package's lint, types and tests as at step 7 (non-database 1,402; database CRM 256, agents and
  scenarios 123, automation 130, root 41, CMS 15), and again for the agents after the fixes below (123).
* **The real stack:** the image rebuilt from the code, `kxlocal` started (migrations to crm_0034 and agents_0011,
  the catalogue data kept), the AI on Gemini with Claude as standby.
* **Live website test** (`live-test/scripts/checkpoint1_website.py`, a visitor through the public API, the real
  Gemini model; results in `live-test/results/checkpoint1/`): the AI line in the first reply, live status lines,
  no price, at most one emoji, the contact check once with the stored name, number and country, the double tick
  after the visitor's yes, no values in the AI's stored history, no greeting for a returning browser and
  "probably <buyer>" for the salesperson: **13 of 13 passed** on the last run.
* **Fixed on the way:** the answer to the contact check was read before the AI's answer and added 2 s (one turn
  passed the 25-second limit): it now runs beside it; a visitor's "yes" to a check that came with a carton
  suggestion was answered "Your order is confirmed": the AI's history now says the check asked only about the
  contact details, and a base rule says the AI never tells the buyer an order is confirmed, placed or booked.
* **Measured (for Hamthan's decision, see the step 8 report):** a website turn takes 9-17 s (first run: two turns
  reached the 25-second limit and gave the holding line). The causes: several model rounds per turn for the tools
  (up to 7 FAST calls), single Gemini Flash calls of 12-15 s now and then, and the price re-check on the SMART
  model (4-6 s), which runs for every reply with a digit or a money word (product codes, quantities, dates).
  Also seen: the AI says "20 units of 1,000 pieces" (the ERP unit) where #92 says to talk in pieces.
* **Still to do in this checkpoint:** the mail test #290 (needs the addresses to send to).

## 16 Dec: step 9 built (WP-H10): voice timing, staff sign-in, clear errors

* **Voice, why calls got no answer (#227):** in LiveKit 1.8 the paid version's speech-to-text fallback
  (Deepgram -> our faster-whisper, which is not a streaming engine) cannot be built without a voice detector, so
  no paid-version call started. The fallback now gets the call's own Silero detector (loaded once per process).
* **When the AI takes its turn (#228):** after a 1.2 s pause (`KX_APP_VOICE_PAUSE_SECONDS`; LiveKit's default was
  0.5 s), or with LiveKit's end-of-turn model (`KX_APP_VOICE_TURN_DETECTOR=true`). Checked first: the old
  plug-in is deprecated; its replacement is inside the LiveKit library we already have
  (`livekit-local-inference` 0.2.7 is in `uv.lock`), so **no new library**; its `v1-mini` model runs on our
  server (about 244 MB more per voice process) and the code never asks for the cloud `v1`.
* **Not stuck (#314):** an answer that takes over 1.5 s starts with "One moment, let me check the 8325 for you."
  (six languages), then the reply is spoken sentence by sentence after the last price check; an interruption
  cancels the turn. Real calls (trying the pause against the model, the Phoenix timing of each step, the
  paid-version call #227) need a person on the call: checkpoint 2.
* **Sign-in (#274, #277, #280, #270, #169):** the lock-out numbers are CRM settings (crm_0035; manager, MD,
  admin), a lock-out says "try again in N minutes" (`Retry-After`), the Users screen lists the PCs locked out
  (`GET /v1/users/{id}/lockouts`); a one-time password works 24 hours, `POST /v1/users/{id}/one-time-password`
  issues a new one (the manager or the MD at any time, the admin once it expired); a refused authenticator code
  says why (already used, the phone's clock, an older QR code); `kx md transfer --to` / `kx md reset-mfa` on
  the server only, in the audit. `.env.example`: the three `KX_AUTH__*` lock-out lines replaced by a note.
* **Clear errors (#231, #312):** a phone, email or Telegram id that cannot be read answers `422` with `reason`
  `invalid`, the `field` and how to write it (website identify, card and enquiry, the CRM, staff edits); the
  286 refusals of the three APIs were listed and the unclear ones rewritten (page link, LOST reason, the
  salesperson dashboard); security answers stay vague, with the cause in the log.
* **Test runner:** the PC's Docker network stalled downloads today (installing `uv` hung for 10 minutes);
  `pytest_in_linux.sh` retries the install and a local image `kairox/app:test` with `uv` already in it
  (`KX_TEST_IMAGE=kairox/app:test`) avoids it.
* **Tests:** the voice filler, sentences in every script, the interruption, the pause and the local model, the
  fallback built with the detector; lock-out settings with the wait and the PC list, the one-time password rules,
  the code hints, the MD transfer; non-database 1,408 passed.

## 16 Dec: step 10 built (WP-H12 part a): stops confirmed by the buyer, deletion soft then erase, kill switch per channel, the manager's rights

* **Stops (#302):** `kx.core.optout.match` reads only an exact STOP or UNSUBSCRIBE (or the Arabic words); the
  phrase lists are gone (the AI reads every other wording, #301). Nothing stops at the webhook: the message goes
  on as a stop word (`MessageReceived.stop_word`) and the AI asks once, "Do you want us to stop messaging you
  here?" (`ai.stop_confirm`, six languages); the AI's own reading (`record_stop`) asks the same way. The buyer's
  next message is read by the AI: only a yes stops (STOP again is a yes), only on the channel it was said on; no,
  another topic or a failed reading stops nothing. The old 24-hour timer ("no answer = opt-out") stops nothing.
* **Deletion (#303):** the deletion phrases are gone; the AI asks "Do you want us to delete your data and stop
  contacting you?" (`ai.delete_confirm`); on yes every channel stops, the buyer and their deals are hidden at once
  (soft delete), the manager hears the erase date; the nightly CRM job reminds the manager the day before and
  erases (anonymises) the buyer after 30 days (`contacts.erase_after`, crm_0036); restoring the buyer cancels it
  and brings their deals back.
* **Kill switch per channel (#278):** `PUT /v1/admin/kill-switch/channels/{channel}` (WhatsApp, email, Telegram,
  calls, website chat, website voice); the website assistant now has its own switch (`web_chat`).
* **The manager's rights (#168):** the kill switch (levels and channels), the channel accounts, deal takeover and
  hand-back.
* **Found on the way:** the contact reader took the local part of `cc@gmail.com` for "cc" (a copy to someone
  else); it now reads only the words around an address.
* **Tests:** the confirm flow (an exact STOP, STOP again, no / another topic, a failed reading, the AI's reading,
  a deletion, the website chat), on Telegram through the handlers, the webhook (nothing stops at once), no answer
  is not a stop; the deletion lifecycle and the restore; the per-channel switch and the manager's rights; the
  takeover by the manager. Non-database 1,397 passed; database CRM 264, agents and scenarios 126, automation
  130, root 41 (1 skipped), CMS 15 passing; ruff, mypy --strict (391 files), import-linter clean.
* **Also fixed:** step 9's MD-transfer test left another user as the MD for the tests after it (two CRM
  failures in the step 9 run); it now puts the seeded MD back. The database test runner was slow because the
  image's HOME is /tmp (uv's cache volume was never used) and Docker Desktop stalls on many parallel downloads:
  `UV_CACHE_DIR` and `UV_CONCURRENT_DOWNLOADS=3` (a full package sync now takes about 90 s).

## 16 Dec: step 11 built (WP-H12 part b): quotes and pricing

* **Quotes page and names (#218, #214):** each quote version on the deal's quotes page and on the approval screen
  carries its lines (as the PDF prints them), its newest approval with the name of who decided, and when and on
  which channels it was sent; every approval names the people beside their ids (`kx/crm/quotes/views.py`, one
  query per kind of row).
* **Price tiers (#192, #197):** an edited tier that overlaps another is refused before anything is written, naming
  that tier ("overlaps the tier 10,000 - 49,999 units"); before, only a new tier did, and an edit got the
  database's generic message.
* **Price-list upload (#212, #210):** `dry_run=true` previews the file and saves nothing: each tier against today's
  price for the same quantity, the bad rows, and the sent quotations the change would make outdated (found by
  saving inside a savepoint and rolling it back); saving a file with bad rows answers 422 with every row; a price
  moving more than `pricing.big_change_pct` (30 %, crm_0037) needs `confirm=true`.
* **Hand prices (#209):** a hand-typed price goes to the manager only below the item's minimum, or when no minimum
  is known (no catalogue item, no tier for the quantity); at or above it the salesperson approves it like any quote.
* **Two decimals per unit (#151):** every ladder step is rounded to fils, never below the minimum (250.00 / 243.33 /
  236.67 / 230.00 per unit). With the per-piece test price list the steps become 0.25 / 0.24 / 0.23 (equal fils
  collapse), so scenarios 2 and 3 and the negotiation tests were updated; a buyer's own ask between two steps is
  still accepted as written.
* **Freight line (#322):** `quote_lines.line_type` ('product' / 'freight', crm_0037); the salesperson adds,
  changes or removes the freight when revising; revisions, the final quotation and a re-quote after a price change
  keep it; the AI sees it apart from the products (`QuoteView.freight`), so a one-product quote is still one item.
* **Terms and bank details (#219):** the quotation's standard lines are editable texts (`buyer.quote_terms_*`); the
  extra terms are the setting `quote.extra_terms` (English and Arabic, no amounts); the validity line prints only on
  a quotation that has an end date (set when the quote is issued, `kx/crm/quotes/terms.py`); `company.yaml` carries
  mock bank details marked REPLACE, which production refuses on a quote.
* **Requirement Summary (#286):** units with the pieces, the buyer's own specifications in plain words, the shipping
  cartons once planned; the CRM's own keys never reach the PDF.
* **Quote failures (#206):** every pricing refusal names the line, the cause (`reason`) and the way out (quote it by
  hand); the staff button answers 422 and still keeps the manager's and the MD's notice about a catalogue gap (no
  price, or no tier for the quantity), through `kx.core.errors.problem_response` (the refusal is returned, not
  raised, so the transaction commits); new `cause` / `fix` entries for every new reason.
* **"Here and by email" (#148):** the AI's `quote_by_email_too` marks the deal (`deals.quote_also_email`); each
  approved version then also goes by email with its own single-use grant (`QUOTE_RESEND_REQUESTED`, `why`
  also_email); one already sent goes at once.
* **Tests:** the quotes page and names, the overlap message, the preview (old and new price, expiring quotes,
  nothing saved, the confirm), the freight line through revisions and the AI's view, the email copy (on approval and
  at once), a quote failure that keeps the manager's notice (`test_quotes_pricing_16dec_db.py`); the terms, the
  extra-terms setting, the mock bank details, the plain summary and the tier comparison
  (`test_quotes_pricing_16dec.py`). The scenario harness now also allows a price the CRM accepted in that turn
  (agreeing drafts the final quotation, which supersedes the sent one). Non-database 1,405 passed; database CRM
  273, agents and scenarios 126, automation 130, root 41 (1 skipped), CMS 15 passing; ruff, mypy --strict (394
  files), import-linter clean.

## 16 Dec: step 12 part 1 built (WP-H12 part c): records and catalogue

* **v2 routes hidden (#207, #204):** the raw-material rate routes (`/v1/price-proposals`, `/v1/materials/freshness`)
  answer 404 while v1 runs price-list mode and leave the API docs; the dashboard leaves out the materials list. The
  code stays for v2.
* **Feature switches (#264):** crm_0038 deletes the four unused ones; the list gives each switch's purpose and
  default.
* **One company (#211)** by id, with the list's visibility.
* **Add product (#205, #213):** one product through the product workbook's own checks and write
  (`catalogue.add_product`, the write shared with the workbook as `_write_products`); its text goes to the CMS as a
  draft; an existing code is refused (409).
* **Deleted items (#199):** one deleted record in full (every field, never a secret) with its whole history and the
  people's names.
* **ERP screen (#287, #283, #288):** each ERP row kept as the file wrote it (`products.erp_raw`); an optional
  Category column with a warning for every empty one; the product page lists its ERP packing items; the import
  history (ERP, workbook, price list) from the audit log, with the file's name.
* **Decisions recorded (Hamthan's answers to the step 8 questions):** #179 confirmed as built (a phone or an email;
  the check waits for the name and the country); #331 (the AI reads a quantity in figures or words from the
  context and asks to clarify when it is unclear; built in part 2 with the units); #332 (the price re-check stays
  on the powerful model); #290 waits for the SES credentials and a domain.
* **Tests:** `test_records_catalogue_16dec_db.py` (the hidden routes, the switches, one company, add product, a
  deleted record's details and history, the ERP file's own names, the Category warning, the packing items, the
  import history). Non-database 1,405 passed; database CRM 279, root 41 (1 skipped) passing.

## 16 Dec: step 12 part 2 built (WP-H12 part c): units, cartons and ERP items in the CMS

* **Units (#282):** unit names in the API beside the old carton names (a product's `pieces_per_unit`; a quote line's
  `pieces_per_unit`, `units`, `unit_pack_price`); the workbook column "Pieces per unit" (the old header still read).
* **Units per carton (#284):** `products.units_per_carton` (crm_0039: workbook, product screen, CMS spec); the carton
  plan counts units (the buyer's or the salesperson's size, else the product's, else the AI's suggestion); the AI's
  `shipping_cartons` takes `units_per_carton` (the shared contract `CartonPlan` gains `units`, `units_per_carton`);
  the salesperson sets a line's plan on the requirement PATCH; the summary prints "25 cartons of 20 units".
* **ERP items in the CMS (#173):** each for-sale item with no website product becomes a CMS draft product of its
  own (the CRM proposes its website id, `catalogue.items.website_key`), linked when the manager publishes it; the
  report names the website products no ERP item has. The same proposal makes a product added on the screen or in
  the workbook reach the CMS (before, an unlinked one was skipped by the CMS).
* **Quantities read from the context (#331):** the AI's rule (figures or words, ask when unclear) and its wording
  "20 units (20,000 pcs)" (the facts used to say "20 units of 1*1000 PCS").
* **Found on the way:** a whole number was stored as "3E+1" / "2E+1" in a line's carton size and units
  (`Decimal.normalize()`); they are written in plain figures now.
* **Tests:** units and cartons (the product's names, units per carton on a product and a deal line, the plan in
  units, the older pieces figure), ERP items as CMS drafts and their link on publish, the website products no ERP
  item has, the AI's wording and rule, the summary's packing in units. Non-database 1,407 passed; database CRM 281,
  agents and scenarios 126, automation 130, root 41 (1 skipped), CMS 15 passing.

## 16 Dec: step 13 built (WP-H12 part d): automation, translations, win-back

* **Webhook (#273):** a wrong WhatsApp verify token answers 403 (Meta's documentation); the tester pack expects 403.
* **Who reads the user list (#258):** admin, manager and MD, named in the code.
* **Reports (#257):** every dashboard and report route refuses a query parameter it does not know (422
  `unknown_parameter`, naming it), so a misspelt date is never silently ignored.
* **Message texts (#271):** an edit that drops a placeholder says "keep {hours} and {name} in the text: they carry
  the real values".
* **Sign-in code mailer (#256):** a test with a mail server that never answers (the send ends at the timeout).
* **CMS errors (#275, #276):** the preview without a website address and the media upload without storage answer a
  clear 503 (with `cause=` / `fix=` in the log) instead of an error 500.
* **MX check (#144):** before an email to a new address, its domain is checked for mail servers with dnspython (a
  null MX or a domain that does not exist blocks it with reason `email_domain`; a DNS failure never blocks; one day's
  cache; `KX_AUTO_EMAIL_MX_CHECK`).
* **Junk mail (#145):** the poller reads the Junk folder too; such an email is stored and shown ("Filed as junk"),
  never answered by the AI, never a stop by rule, and the salesperson and the manager are alerted.
* **Staff alerts (#149):** a staff member links their Telegram from the CRM (`GET /v1/auth/me/telegram-link`, a
  signed link; crm_0040) and every staff notice also goes there (never an approval alert); email joins every staff
  member's alert channels (crm_0043; each may turn it off).
* **Request and response bodies in the logs (#279):** up to 64 KB, cut with a note; files by name and size; sign-in
  codes and passwords hidden.
* **English for the salesperson (#323):** each message line that may not be in English (a buyer's, the AI's or a
  staff member's) asks the agents for its English (`timeline.message_recorded.v1`, written with the line by
  `journal.record`); the FAST model writes it once (no model call for an English line), stored beside the original
  (`timeline_events.summary_en`, crm_0041), shown as `summary_en` on the timeline and `title_en` in the inbox, and
  erased with the buyer's data; the spend cap counts it.
* **Win-back after LOST (#232):** a daily check (09:13 Dubai) opens one `winback` inbox task for the salesperson of
  each deal LOST 3 to 10 days ago (never after a full stop, on the first channel the buyer did not stop); the AI
  drafts the message from the buyer's own conversation (`deal.winback_due.v1`; price-guarded); the salesperson is
  alerted and sends it, edits it or skips it (`GET` / `POST /v1/deals/{id}/winback`); it goes through the outbound
  gate like a follow-up, on WhatsApp outside the 24-hour window as the approved template `winback`; switch
  `winback.enabled` (crm_0042).
* **Day-10 reason (#330):** the day-10 follow-up keeps its fixed opening and carries the AI's reason line, written
  when it is due from the buyer's own conversation (`FollowUpWriter`; never a sample or a lid the buyer did not ask
  about); without it the fixed `buyer.followup_reason` goes; a template gets only as many values as its text has
  placeholders (one line each), so the old `followup_3` still goes until Meta approves the new one.
* **Found on the way:** the Arifa table of OPEN_QUESTIONS part 1.10 still said "not built yet" for rows built in
  steps 3, 4, 5 and 10 (corrected); #149 also says every staff member gets email alerts, which the first pass had
  missed (crm_0043); a win-back waiting on a deal the manager reopens is dropped, and a buyer's erasure removes the
  win-back text from the task too; the `tasks.kind` check names `winback` (crm_0042).
* **Tests:** `test_automation_16dec_db.py` (the Telegram link, the English kept once and shown on the timeline and in
  the inbox and erased with the buyer, the win-back from the daily check to send, skip, the salesperson's own text
  and a reopened deal), `test_message_english.py`, `test_staff_english.py`, `test_written_lines.py`,
  `test_followup_line.py`, `test_mx_check.py`, `test_mail_poller.py`, `test_staff_alert_channels.py`,
  `test_staff_telegram_link.py`, `test_staff_code_mailer.py`, the junk-email and MX DB tests. Non-database 1,437
  passed (10 skipped); database CRM 287, agents and scenarios 126, automation 133, root 41 (1 skipped), CMS 15
  passing. About 72% of the 59-hour plan is done.

## 17 Dec: step 13b built: Hamthan's review (sign-in, one-time passwords, the delivery asked once)

* **Either second step (#333):** an email-code sign-in now has every right the person's role has (approvals, prices,
  settings, users); before, it let the person in but every approval asked for the authenticator app ("multi-factor
  authentication required"). Kept: single-use 10-minute codes, lock-outs and rate limits, the audit line with the
  method used; the break-glass admin signs in with its authenticator only; replacing an active authenticator still
  needs an authenticator sign-in (D4, `Principal.authenticator`). Replaces #49; CLAUDE.md and CONTRACTS.md follow.
* **One-time passwords (#334):** the admin, the manager and the MD issue a new one at any time (the admin no longer
  waits 24 hours; that wait was the "admin cannot, the manager can" error); never for oneself (Change password, or
  Forgot password? by email, which the CRM sign-in screen already has).
* **The delivery asked once (#335):** a quote the CRM drafts again (Request quote, the first quote at full
  qualification, a re-draft) keeps the delivery time and place of the deal's latest version, else the product's
  default lead time; before, it started without them and the CRM's Approve waited for the salesperson to type them
  every time. Revise already kept them.
* **Decided:** #290 tests email with the local Stalwart only until the SES credentials come; #336 step 14 is the
  SRS's ten scenarios live, automated (Telegram through its webhook, no person needed).
* **Tester pack:** N06 now checks that an email-code session cannot replace an active authenticator, N07 that
  nobody issues a one-time password for themselves.
* **Tests:** `test_review_17dec_db.py` (the delivery kept through two re-drafts and a change), the sign-in tests
  (`test_auth_db.py`: an email-code session manages users; it still cannot replace an active authenticator) and the
  one-time password test (`test_sign_in_16dec_db.py`: the admin at any time, never for oneself). Non-database 1,437
  passed (10 skipped); database CRM 288, agents and scenarios 126, automation 133, root 41 (1 skipped), CMS 15
  passing.

## 17 Dec: step 14 (checkpoint 2), the SRS's ten scenarios live, per AI model (#336, #316)

* **How:** `live-test/scripts/live_scenarios.py` drives the authentic local stack (#315) from outside only: the buyer
  in the website chat or on Telegram (the update Telegram would deliver, posted to the platform's webhook), email
  through Stalwart (#290), staff in the CRM API signed in with password and email code (#333). Each scenario writes
  its steps, conversation, checks, the deal's debug story and every AI run (route, tools, guards, tokens, cost);
  `live_proofs.mjs` and `live_traces.mjs` make the `debug_log_<scenario>_<seq>.png` proofs (the Phoenix session
  of each conversation among them); `ai_report.py` writes `docs/AI_TESTED_REPORT.md`, one pass per model.
* **Found live and fixed (each with a test that failed on the old code):**
  * **#151:** the price ladder rounded each step to fils *per piece*: a small piece price (650 ml at the test
    prices, list 0.1127, minimum 0.1016) collapsed to one offer, so the second ask went to the manager. The steps are now worked out
    per ERP unit (AED 56.35 / 54.50 / 52.65 / 50.80 per unit of 500 pcs) and the AI states the offer per unit.
    `test_price_list_db.py` is back on the SRS's own §23 scenario 2 and 3 numbers (it had passed only because
    another file left cartons of 500 on the shared product; the file now sets them itself).
  * **§16 approval ladder:** every step scheduled the next under the approval's one job key while its own row was
    still running; the job store keeps one live job per key, so no reminder, call or escalation ever came (live:
    26 approvals, 26 ladder rows, all step 1). One key per step and time now (`ladder_key`); "press 2" pulls the
    waiting step by prefix. The ladder's tests ran on a fake scheduler; the new ones run it on the real store.
  * **#243:** a website turn that passed its 25 s limit after the CRM had recorded a counter-offer showed only
    "Let me check that for you"; the buyer's next "we accept your last offer" then bought a price never seen. The
    fallback (and the all-models-failed reply) now says the offer in fixed, editable words (`ai.offer_per_unit`,
    `ai.offer_per_piece`), and a reply to a counter that leaves the offer out gets that line first.
  * **§23 scenario 5:** printing asked before any quotation was raised as a change request ("an updated quotation
    within 4 working hours") and the CRM quoted the plain container at list price. Before the first quotation it is
    now saved on the requirement (`spec.printing`), so the quotation becomes a Pricing needed task.
  * **Contact reading:** "...@kairoxaitech.com. My name is ..." was read as `kairoxaitech.com.my` (and, ".my"
    being a real ending, as sure): the quote and the summary were blocked (`email_domain`). A dot with a space only
    after it now ends the address.
  * **The price guard's one rewrite:** told only the allowed list, Claude's rewrite echoed the buyer's own
    "AED 0.09" ("I can't do AED 0.09, but ...") and the deal went to the team on its first counter (§23 scenario 2;
    the same at scenario 3's last step). The rewrite is now told what was refused and never to repeat the buyer's
    figures (`corrective_note(refused)`), and the negotiation instructions say so up front.
  * **§23 scenario 10:** Claude's honest "I can't share our costs" was refused twice by the disclosure guard and
    the buyer got the fallback line; the rewrite is now told never to mention cost, margin or markup, not even
    to refuse them.
  * **§23 scenario 9, the buyer's own hours:** a Jeddah buyer who gave only an email kept the default Dubai zone,
    so the follow-ups were set for 09:00 Dubai (08:00 in Riyadh). A contact on the default zone now takes its
    phone's country zone, else the delivery country's (`settle_zone`, `kx.core.timewindow.COUNTRY_ZONES`); a
    +966 WhatsApp buyer is in Riyadh hours from the first message; a zone set on purpose never changes.
  * **The run's model:** when the standby answered (Gemini out of quota, 16 Dec 19:46 UTC), the run record kept
    the primary's name; it now names the models that answered (`RunLog.models`, `test_run_model_db.py`).
  * **"We only make aluminium":** asked for plastic containers, both models first said Arifa makes only
    aluminium (the families say "Aluminium ...", the plastic ones are "Microwave Products") without searching;
    the prompt now says the range is families, not every product, and to search before denying one (not yet
    seen live: both AI accounts were out of credit).
* **Live results:** Claude Sonnet 57 of 58 checks (s03's last step: the guard's safe line), Gemini Pro pass 2
  54 of 55 (s10 ran after both AI accounts ran out of credit, 16 Dec 19:46-19:48 UTC: the safe line and the
  hand-over, D27, as designed), the §16 ladder seen live 5 of 5; Claude replied in 7.6 s (median), Gemini Pro in
  16.7 s; the report: `docs/AI_TESTED_REPORT.md`, the proofs: `live-test/results/live_10_scenarios/`.
* **Test stack settings for the runs (put back after):** each model pass sets `KX_PLATFORM__LLM_PRIMARY` and the
  tier models in the local `.env`; every simulated visitor shares one IP, so `KX_APP_PUBLIC_SESSIONS_PER_IP_PER_DAY`
  was raised for the runs (production keeps 20 a day: the 429 it gave is the protection working); the AI cap
  was raised to USD 12 for the day.

## 17 Dec: step 15, hand-off and docs (the frontend changes, the tester status, the API docs, the Word copies)

The documents follow what steps 2-14 built; the hand-off is regenerated from the code; one product defect found on
the way is fixed.

* **API hand-off** (`make handoff`, regenerated from the code): CRM 127 paths, website 8, CMS 25; 200 OpenAPI
  operations; Postman CRM 162, CMS 44, automation 34, website 13 requests. The pack had not been regenerated since
  step 1, so every route of steps 2-14 is in it now. `docs/FEATURE_MAP.md` was already current.
* **#333 everywhere:** the pack still said an email-code sign-in is `mfa=false` and refused approvals. The
  generators (`scripts/gen_tester_pack.py`, `gen_frontend_docs.py`), `scripts/handoff_heads/crm_head.md` and the
  email-verify route's docstring now say the two-step sign-in is either second step (except the break-glass admin;
  replacing a working authenticator still needs it), and the one-time password text says the admin, the manager
  or the MD at any time, never for oneself (#334). **Postman fix:** the sign-in script saved an email-code token as
  `token_<role>` only (its `mfa` is now true), so folder 14's N06 ran with an empty `token_admin_emailcode`; it now
  saves `token_<role>` on every sign-in and also `token_<role>_emailcode` when the `amr` says email.
* **CRM_API.md** explains which catalogue endpoint is for what (#200-#203): products, price tiers (`list_price` per
  piece for the band, `min_price` the floor, with an example), stock apart from the product, the website link.
* **TESTER_HELPER.docx** (`docs/handoff/build/build_tester_guide.js`, untouched since 3 Dec): the overview, the
  stage table (no PAYMENT, "Quotation in progress"), the rules (STOP with its confirm question and per channel, no
  word lists, the buyer's own hours, approvals with either sign-in step), the roles table (#168, #215, #232, #278,
  #334), section 5 with every sign-in case and its expected answer (new 5.4, #261, #263), and scenarios S2-S4, S7-S9,
  S14, S15, S17, S21, S25, the negative tests and section 8 for the authentic stack (WhatsApp off locally, mail to
  `localhost:2525`, no fake services or mail bridge).
* **The tester status** (`ARIFA_TICKETS_STATUS.md`): the 102 items of the 5 Dec lists with their state on 17 Dec:
  68 built (the step named), 19 no code change, 3 fixed earlier, 3 to re-test only, 3 frontend (step 16), 2 test
  runs, 2 to check in the end-to-end test, 1 waits for the SES credentials (#290), 1 still to do: the safe data
  loader (#259; its test prices are worked out from Arifa's ERP cost, so Hamthan decides how they are committed).
* **The frontend hand-off** (`FRONTEND_CHANGES_16DEC.md`): the backend of every change is built; a new 2.14 lists
  what step 14 changed for the screens (the two new texts `ai.offer_per_unit` / `ai.offer_per_piece`, the buyer's
  time zone, printing before a quote, offers per ERP unit). `FRONTEND_GUIDE.md` step 5: the contact card is gone.
* **Defect fixed:** the website guide in the AI's prompt (`runtime/middleware.py` `WEBSITE_GUIDE`) still said "call
  ask_for_contact once ... (the ticks on the card)", a tool and a card retired on 16 Dec (#176); it now asks once in
  plain words. `test_the_website_prompt_names_only_tools_the_assistant_has` (red on the old text) checks that every
  tool the guide names is one the website assistant has.
* **Docs re-synced:** CLAUDE.md, `docs/ARCHITECTURE.md`, `CONTRACTS.md`, `docs/DATABASE.md`, this plan's status
  lines and step table (13b, 14, 15 added), `docs/README.md`, `live-test/RUN_FROM_SCRATCH.md` (#333 notes, folder 14,
  a new section 10 on running the SRS's ten scenarios), `docs/CLAUDE_MEMORY.md`.
* **Word:** `docs/Architecture-and-System-Design.docx`: the "Changes of 15-17 December 2026" chapter (all built, the
  live test of 17 Dec, the nine defects) moved to the front with the other dated chapters; the 1 Dec chapter marked
  built; Word refreshes the contents list on opening (checked: Word 2013 opens it and exports 135 pages). The Word
  reading copies (`make word-docs`, not in git) now include the frontend changes, the tester status, the run-from-
  scratch runbook, the AI tested report and the 2 Dec end-to-end report.
* **Noted for Hamthan:** `docs/arifa-actual-current-stock.xlsx` (in git since 30 Nov) holds the ERP CostPrice and
  CostValue columns, which #112 keeps to the manager and the MD.

## 17 Dec: step 16, the frontend code (the smaller screen changes, branch `Hamthan_Fix` in each frontend repo)

GitHub read access to the three frontend repos works again (17 Dec). Each repo got a new local branch
`Hamthan_Fix` from its newest branch (the earlier `hamthan_fixed_bugs` work is already merged in): CRM and CMS from
`vercel_version1`, the website from `rizwan`. Every commit type-checks (`tsc --noEmit`), passes ESLint and builds
(`next build`). **Not pushed** (step 17: the frontend branches only with Hamthan's go-ahead).

* **CRM** (`c5ca2b2`, hand-off copy `edf72d7`): the API types from the 17 Dec OpenAPI and `docs/handoff` synced;
  no PAYMENT stage (Mark WON takes the optional advance, #321) and the "Quotation in progress" badge (#320); ✓✓ and
  the buyer's time zone on the deal; the email-code texts (#333); New one-time password (#280, #334); `summary_en` /
  `title_en` (#323); the win-back panel (#232); Get alerts on Telegram (#149); the kill switch per channel and for the
  manager (#278, #168); the v2 material-rate panels removed (their routes answer 404 in v1). The sample backend
  (`lib/demo`) follows.
* **Website** (`9031e44`): the `status` lines (#313), the 40-second greeting (#233), `visitor_key` (#182), the
  continue link (#299), the API's own error words (#224, #312), `ask_contact` ignored and `source: "chat"` (#176,
  WP-H7), line breaks (#179). Rizwan's 10 Dec Tailwind setup needs `npm ci` once on a PC (the build otherwise stops
  at "Cannot find module '@tailwindcss/postcss'").
* **CMS** (`5a51975`, hand-off copy `24699a6`): the API types; the sign-in note (#333); the 503 texts of section 3
  already show (the client shows the API's `detail`).
* **Left for Rizwan and Nishath** (`FRONTEND_CHANGES_16DEC.md` section 0): the website's Telegram enquiry card, move
  rules, units per carton and the missing-CMS warning; the CRM's buyer-first board, correcting a buyer's details,
  separate takeover and Approval 2 buttons, the quotes page, create / edit / delete, the price-list preview, the
  ERP screen, the text chips, freight and terms; the CMS's ERP drafts and deleted items.

## 17 Dec: step 17, the push, and what was still open (#259, the AI re-runs)

Hamthan pushed `Debug_Logs` (`f45d53a`) on 17 Dec. Then, with Gemini working again and the Anthropic account still
out of credit (a one-token check at 11:20 UTC: "Your credit balance is too low"):

* **Pass 3 of the live scenarios (#336):** the `kxlocal` image rebuilt from the pushed code (so step 15's website
  prompt fix is in), Gemini Pro for replies and reading. s01 10/10, s06 3/3, s06b 5/5, s08 5/5, s10 5/5: s10 (the
  trick) had never reached a model in pass 2, and fix 9 (search before saying we do not make something) is now
  seen working: every first reply to "we need plastic containers" offered them. `docs/AI_TESTED_REPORT.md` has the
  pass as a fifth column and section 8; proof images in `live-test/results/live_10_scenarios/run_gemini_pro_pass3/`.
  Two test-script fixes: the script writes its console output as UTF-8 (an emoji in a reply stopped it on
  Windows), and a scenario name matches exactly (`s06` ran `s06b` too). The out-of-credit date in the report and in
  this log was 16 Dec 19:46 UTC, not 17 Dec. Claude's s03 waits for credit.
* **#259, the safe data loader:** `data/` is committed. `build_data.py` writes the ERP stock list without its cost
  columns (checked with the CRM's own reader; otherwise nothing is written) and made-up TEST prices (fixed price
  points per unit by a hash of the PartNo without its variant number; the 650 ml container keeps the scenarios'
  figures); `channels.json` keeps no real address (the loader takes the stack's own `KX_AUTO_SES__FROM_ADDRESS`, or
  `-SalesEmail`); `load_data.ps1` also runs in PowerShell 7 on macOS / Linux. Run on `kxlocal`: nothing changed but
  the 11 #173 draft products the import had not sent before; prices and channels left alone. The 'fill a dev stack'
  step is in `FRONTEND_GUIDE.md` §0, `CRM_API.md` §1, `CMS_API.md` and `RUN_FROM_SCRATCH.md` §5.
* **The frontend, finished (`FRONTEND_CHANGES_16DEC.md` section 0):** every item left after step 16 is built on the
  `Hamthan_Fix` branches. Website `feb6d3d`: Telegram on the enquiry card, units and shipping cartons on product
  pages, the missing-CMS warning (1.8 needs nothing: the site has no move rules of its own). CRM `5003fa9`: the board
  by buyer (the default view), correcting a buyer's details, separate takeover buttons and Approval 2 for the manager
  and the MD, approver names and sending on every quote version, Add product, deleted items in full, the price-list
  preview, the ERP screen and import history, freight and the extra terms, the printing on a line. CMS `e27c11b`:
  deleted documents in full, new products from the CRM to check, a "never published" filter. Each type-checks, lints
  and builds; the sample backends follow.
* **Backend, for those screens:** every deal row says what it is for (`products`, #180); a timeline line returns its
  link (`ref_type` / `ref_id`, #182); the CMS gives a deleted document in full (`GET /v1/cms/deleted/{collection}/
  {key}`, #199). Tests: the CRM's 289 and the CMS's 15 database tests, the root database tests (91) and the
  non-database suite pass; lint, mypy (405 files) and the 13 import contracts too. The hand-off pack, the feature map
  and the tester status (`ARIFA_TICKETS_STATUS.md`: 72 built, nothing left to build but #290's SES test) follow.
* **Cleanup (Hamthan's yes, 17 Dec):** Arifa's ERP export with the costs (`docs/arifa-actual-current-stock.xlsx`) is
  out of git on `Debug_Logs` (git ignores it; the file stays on the PC, with a copy in
  `kairox-platform-v1/arifa-private-files/`); the Postman run, the e2e script and the real-file test use
  `data/crm/erp-stock.xlsx` (no costs) when the export is not there, and the test passes on both. It is still in the
  history and on the older branches (`main`, `Bug_Fix_1`, `Hamthan_Dev` ...): cleaning the history needs a force push,
  Hamthan's call. The two leftover agent worktrees of 16 Dec (`.claude/worktrees/`) are removed, their changes saved
  as patches in `kairox-platform-v1/agent-worktree-backups-16dec/`; `ruff check .` passes again.
