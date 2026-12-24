# infra/cpanel: Kairox on the Arifa cPanel server (#361)

The production server is Arifa's own cPanel server (AlmaLinux 9, cPanel / WHM, Apache, Exim, CSF). The Linux user
`kx` runs the stacks of [`infra/server/stacks`](../server/stacks/) with rootless Podman and `docker-compose`;
Apache proxies the subdomains to ports on `127.0.0.1`; Exim stays the mail server on port 25. No Coolify, no
Cloudflare, no SafeLine / CrowdSec on this server (they need root Docker and ports 80 / 443, which cPanel owns).

**The full guide, every command in order: [`docs/DEDICATED_SERVER_SETUP.md`](../../docs/DEDICATED_SERVER_SETUP.md).**
It replaces `DEDICATED SERVER SETUP.docx` (repo root, 16-21 Dec), which still names Cloudflare R2, SES and one app
stack for the screens.

| File | What it is | Where it goes on the server |
|---|---|---|
| `overrides/compose.<stack>.cpanel.yml` | one per stack: ports on `127.0.0.1` only, logs to a file per container (`kxs logs`; kx cannot read the journal), no `oom_score_adj` (rootless), locally built images (`localhost/kairox/...`), Stalwart on `127.0.0.1:2525` behind Exim, LiveKit on the host network | used in place from the checkout `~/kairox` |
| `signoz/compose.signoz.cpanel.yml`, `signoz/otel-collector-config.yaml` | our changes to SigNoz v0.129.0's own compose for rootless Podman: UI on `127.0.0.1:3301`, collector on `kx-obs` only, logs to files, no Docker socket (guide Part 9 step 4) | in place, with SigNoz's own files cloned to `~/signoz` |
| `kx-stack.sh` | the control script (`kxs up / stop / ps / logs / dc / deploy / images`) | in place; alias `kxs` |
| `kx-deploy-gate.sh` | the forced command of the GitHub deploy keys: only `deploy app <ref@digest>`, `deploy web <service> <ref@digest>`, `status` | in place; named in `~/.ssh/authorized_keys` |
| `systemd/kx-stack.service` | starts the stacks at boot, stops them gently at shutdown (user unit) | copied to `~/.config/systemd/user/` |
| `bin/docker` | `docker` = `podman` for the backup and storage scripts | `install -m 0755` to `~/bin/docker` |
| `env/compose.env.example` | the values the compose files fill in | `~/secrets/compose.env` (0600) |
| `env/stacks.conf.example` | which stacks and services run, and the image names a deploy may use | `~/secrets/stacks.conf` |
| `env/mail.env.example` | Stalwart's first-start recovery admin | `~/secrets/mail.env` (0600) |
| `env/storage.env.example` | MinIO's buckets and three keys, for `storage/setup.sh` (K12, C1) | `~/secrets/storage.env` (0600) |
| `env/backup.env.example` | the volume backup and restore test (cron) | `~/secrets/backup.env` (0600) |
| `env/walg-prune.env.example` | the prune key for `wal-g delete` (cron) | `~/secrets/walg-prune.env` (0600) |
| `env/pg-health.env.example` | the Postgres and disk health check (cron) | `~/secrets/pg-health.env` (0600) |
| `cron/kx.crontab.example` | backups, retention, health checks, restore test | `crontab` of `kx` |

The app's own settings come from [`infra/server/stacks/env/pack.env.example`](../server/stacks/env/pack.env.example)
(copied to `~/secrets/pack.env`, the lines to change are listed in the guide, step K6).

Checked in CI (`.github/workflows/ci.yml`, job `stacks`): `docker compose config` of every stack with its override,
and shellcheck of the scripts. Not yet run on the server itself: the guide says what to watch at the first start.
