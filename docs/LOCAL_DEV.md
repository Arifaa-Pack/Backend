# Local development and testing

The full free stack needs ≈ 28–32 GB RAM; a development laptop (here: Windows 11 Home, 7.3 GB RAM) runs **one group of services at a time** through compose profiles.

## 1. Docker Desktop on drive D: (Windows)

Docker Desktop needs WSL 2. Everything large (Docker's disk image, images, volumes, models) goes on **D:**, nothing on C: beyond the WSL kernel. Two scripts do the steps below (both **as Administrator**): `scripts/windows/1-enable-wsl.ps1`, restart Windows, then `scripts/windows/2-install-docker.ps1` (expects the installer in `D:\Docker\installer\`; checks its Docker Inc signature, writes `.wslconfig`, installs to D:).

1. Open PowerShell **as administrator**:
   ```powershell
   wsl --install --no-distribution
   ```
   Reboot when asked.
2. Download *Docker Desktop Installer.exe* from docker.com, then (admin PowerShell, in the download folder):
   ```powershell
   Start-Process -Wait ".\Docker Desktop Installer.exe" -ArgumentList 'install','--accept-license','--installation-dir=D:\Docker\DockerDesktop','--wsl-default-data-root=D:\Docker\wsl'
   ```
3. Limit WSL's memory so Windows stays usable. Create `%UserProfile%\.wslconfig`:
   ```ini
   [wsl2]
   memory=5GB
   swap=6GB
   swapFile=D:\\Docker\\wsl\\swap.vhdx
   ```
   then `wsl --shutdown` and start Docker Desktop.
4. Docker Desktop → Settings → Resources → *Disk image location*: confirm `D:\Docker\wsl`.
5. Model caches: create `D:\kx-models` (TEI, speech models) — the compose file mounts it (`KX_MODELS_DIR`, default `D:/kx-models`).

## 2. Python

```bash
uv sync --all-packages --all-extras
cp .env.example .env            # defaults work for local; KX_PLATFORM_PLAN=free needs no vendor keys
```

Since 3 Dec the `kx` command reads `.env` from the folder it runs in (a variable already set in the shell wins;
`KX_ENV_FILE` names another file, `KX_ENV_FILE=none` reads none), and on Windows every event loop it starts is a
SelectorEventLoop (psycopg cannot run on the default Proactor loop). So `uv run kx migrate | api | worker --pool
solo | beat` work from a Windows terminal; step by step in `live-test/RUN_FROM_SCRATCH.md` §9. A PC whose own
PostgreSQL holds 5432 sets `KX_DEV_PG_PORT=54321` (the host side of `docker-compose.yml`'s mapping; the container
side stays 5432) and uses `localhost:54321` in the four DSNs.

## 3. Profiles (one at a time on a small laptop)

| Command | Starts | RAM (approx.) | Use |
| --- | --- | --- | --- |
| `make up` | postgres, redis, pgAdmin (http://localhost:5050, `admin@example.com` / `admin`; server "Kairox local Postgres", password `postgres`) | 0.8 GB | unit + DB tests, run the app with `uv run kx api`, look at the data |
| `make up-all` | + migrate, api, worker (queue `kx`, concurrency 2), worker-ai (queue `kx.ai`, threads; since 16 Dec), beat | 2 GB (not re-measured with worker-ai) | the product's own processes, as on the server (§6) |
| `make up-voice` | livekit (dev mode), speech (faster-whisper Small + Piper), voice worker | 2.5 GB | website voice, free version |
| `make up-mail` | stalwart | 0.3 GB | email send + reply poll |
| `make up-obs` | phoenix | 0.7 GB | AI audit trail |
| `make up-embed` | TEI with Qwen3 (≈ 3.1 GB) — BGE-M3 needs ≈ 4.8 GB, run alone | 3–5 GB | knowledge search with vectors (otherwise full-text fallback) |
| `docker compose --profile storage up -d minio` (16 Dec) | MinIO (the Silo build, the server's own file store image, #360; `:9000`, console `:9001`; `minio-setup` makes the bucket) | ≤ 0.5 GB | files: CMS media, quote PDFs, inbound mail |
| `docker compose --profile tunnel up -d cloudflared` (16 Dec) | a Cloudflare quick tunnel to the api | ≤ 0.1 GB | Telegram calls the product's real webhook (`live-test/scripts/telegram_tunnel.ps1` points the bot at it) |

SafeLine is not run on the laptop (1.6 GB); test it on the staging server. SigNoz (4–8 GB) runs from its own
compose next to the stack, as on the server (`live-test/signoz/start.ps1`, #269); the app exports to it only while
`KX_APP_OTLP_ENDPOINT` is set (empty = no export), and the exporter's retries show once per 5 minutes (#154).

Stop a group with `docker compose --profile <name> stop`; drop all local data with `make down`.

## 4. Tests

```bash
make up
export KX_TEST_PG_DSN=postgresql://postgres:postgres@localhost:5432/postgres
uv run pytest packages/kx-core-db -q      # narrowest first
make lint && make test
```

DB tests talk to Postgres directly (port 5432). To run the suite through PgBouncer, start it (`docker compose --profile pgbouncer up -d pgbouncer`, port 6432), then `KX_DB_PGBOUNCER=true KX_TEST_PG_DSN=postgresql://postgres:postgres@localhost:6432/postgres make test`.

## 5. Free version locally

With `KX_PLATFORM_PLAN=free` (the `.env.example` default for local) no paid key is needed except an AI key for real AI replies: the Claude key, or since 16 Dec a paid Gemini key with `KX_PLATFORM__LLM_PRIMARY=gemini` (Gemini answers first, Claude is the standby when its key is set; #315). Without one the AI gives the safe reply and hands over. Voice: `make up-voice`, then open the website's voice page against `http://localhost:8000` (the host port is `KX_DEV_API_PORT`, default 8000).

## 6. The authentic local stack (16 Dec, #315)

Since 16 Dec (WP-H11) the product is tested exactly as it runs on the server: the root `docker-compose.yml`, the
server's image (`Dockerfile`, `kairox/app:local`) and processes (api, worker on queue `kx`, worker-ai on queue
`kx.ai` in threads, beat, the one-off migrate); only `.env` differs. Nothing sits between the product and the
outside world: the AI calls Gemini first with a paid key and Claude as the standby (`KX_PLATFORM__LLM_PRIMARY=gemini`,
the model per tier in `KX_APP_GEMINI_MODEL_FAST` / `_SMART` / `_JUDGE`; Claude capped by the daily AI limit), mail
goes through the product's own Stalwart, files to MinIO (`storage` profile), Telegram to the real webhook through a
Cloudflare quick tunnel (`tunnel` profile); WhatsApp and calls stay off until their accounts exist. Test scripts act
only from outside, like a buyer or a staff member. The old stack (`live-test/compose/live.yml` with the AI proxy, the
fakes and the mail bridge) and the dated scripts are in `live-test/archive/`.

1. Settings: append `live-test/local-stack.env.example` to `.env` and fill the lines marked "yours" (the API's host
   port is `KX_DEV_API_PORT=38000`, Postman's port).
2. Build and start as project `kxlocal` with the mail, storage and obs profiles:
   `docker compose -p kxlocal --profile mail --profile storage --profile obs build api`, then `... up -d`.
   `docker exec kxlocal-api-1 kx platform show` shows `llm` as `gemini -> claude`.
3. Data: `data\load_data.ps1 -Project kxlocal` (CMS content, the AI's site map and knowledge, the ERP list, test
   prices; the `data/` folder is local, not committed yet: #259).
4. Tests: `python live-test/scripts/website_live_api.py --project kxlocal`; the browser run
   `live-test/scripts/website_live_browser.mjs` (playwright-core outside the repo; `PW_DIR`, `CHROME`); Telegram
   through `live-test/scripts/telegram_tunnel.ps1`. The frontends (website :3000, CRM :3100, CMS :3300) against this
   stack: `live-test/FRONTEND_SETUP.md`. Root tests that need Redis use `KX_TEST_REDIS_URL` (the whole-app test
   `tests/integration/test_whole_app_flow.py`).

Every step for a Windows PC (logins, mail, data, Postman, Telegram): `live-test/RUN_FROM_SCRATCH.md`.
