# Kairox on the Arifa cPanel server: the production set-up, every command in order

**#361 (23 Dec, Hamthan):** this server is the production server. It replaces the Coolify plan of
`infra/server/README.md` and `docs/DEPLOYMENT.md` for Arifa. The plan was first written as
`DEDICATED SERVER SETUP.docx` (repo root, 16-21 Dec); this page is that plan brought up to date with what changed
since:
- the files and backups go to MinIO on the server (#360), not Cloudflare R2;
- the screens have their own stack, which adds the CMS (22 Dec);
- mail goes out through cPanel's Exim, not Amazon SES;
- releases deploy over SSH from GitHub.

Appendix A lists every difference. The server-side files are in the repo under [`infra/cpanel/`](../infra/cpanel/), not
written by hand on the server, so the server and the repo cannot drift apart.

**Labels:** 🔍 read-only · 📦 installs something · ⚙️ changes a setting or creates a file · 🔄 starts or restarts something

**Where we are (23 Dec):**
- The user `kx` exists. SSH login as `kx` works and `podman.socket` is active (session of 21 Dec).
- Nothing else in this guide has run on the server yet.
- On the repo side, every stack plus its override passes `docker compose config`, and the scripts pass shellcheck. CI checks both.
- Steps R1-R6 and K1 may already be done: run their 🔍 lines first and skip what is already in place.

## Part 1. The architecture and why

```
Internet
   │  HTTPS 443 (certificates: cPanel AutoSSL)          │  SMTP 25 (MX of arifa.parts)
   ▼                                                     ▼
Apache (cPanel) ── the client's sites keep working      Exim (cPanel) ── the client's mail keeps working
   ├─ api.arifa.parts   ─► 127.0.0.1:8000 ─► api          ├─ sales@arifa.parts ─► 127.0.0.1:2525 ─► Stalwart
   ├─ crm.arifa.parts   ─► 127.0.0.1:3001 ─► crm-web      └─ every other address: cPanel mailboxes as today
   ├─ cms.arifa.parts   ─► 127.0.0.1:3002 ─► cms-web     Stalwart sends out through mail.arifa.parts:465
   ├─ files.arifa.parts ─► 127.0.0.1:9000 ─► MinIO,       (a cPanel mailbox login); Exim signs DKIM
   │                       /arifapack/cms/media/ only
   ├─ arifa.parts, www  ─► 127.0.0.1:3000 ─► web          (later, when Arifa approves)
   └─ voice.arifa.parts ─► 127.0.0.1:7880 ─► LiveKit      (later, with calls)

Linux user "kx" (no root, no sudo, not a cPanel account): rootless Podman + docker-compose,
the stacks of infra/server/stacks, each with its override from infra/cpanel/overrides:
   storage : minio (the app's files and every backup, #360)
   data    : postgres 18 + pgvector + WAL-G (backups to MinIO), pgbouncer
   ai      : embeddings (speech later, with calls)
   mail    : stalwart (SMTP from Exim on 127.0.0.1:2525; admin / JMAP on 127.0.0.1:18080, set-up through a tunnel)
   app     : migrate, api, worker, worker-ai, beat, redis (voice later)
   web     : crm-web, cms-web (web later)
   obs     : phoenix, AI traces (optional, 127.0.0.1:6006 through a tunnel)
   networks: kx-data, kx-files, kx-ai, kx-mail, kx-obs (internal, no internet), kx-proxy
Firewall: CSF / lfd · Boot: systemd user unit · Deploys: GitHub Actions → SSH → one allowed command
Monitoring: UptimeRobot (pages) + Healthchecks.io (backups)
```

| Decision | Why |
|---|---|
| Apache stays the front door | It already owns 80 / 443 and the certificates, and has the proxy modules loaded. The client's sites and cPanel keep working. |
| DNS stays in cPanel, no Cloudflare | The domain's DNS is on this server (ns1 / ns2.arifagroup.com). Moving the nameservers is a big step that gains little here. Cloudflare can be put in front later. Turnstile (the website's bot check) works without it. |
| Exim keeps port 25 | It is the client's mail server. One Exim route hands `sales@arifa.parts` to Stalwart on `127.0.0.1:2525`. Stalwart sends out through Exim with a cPanel mailbox login, so no SES is needed. |
| Rootless Podman, not Docker | Podman 5.8 comes with cPanel. Docker would clash with those packages and go around the CSF firewall. Containers never run as root. |
| `docker-compose` talking to Podman | It reads the repo's compose files unchanged, and supports far more of them than `podman-compose`. |
| A separate user `kx` | A broken container cannot touch cPanel or the client's accounts. `arifaparts` stays on Jailed Shell. |
| Overrides in the repo (`infra/cpanel/overrides`) | The compose files stay the same as for any server. The overrides only do this: put ports on `127.0.0.1`, send logs to journald, remove what a non-root user cannot do, use the images built on the server, and move Stalwart behind Exim. CI checks them. |
| MinIO on the server (#360) | The app's files and the backups stay on the server in v1. Cloudflare R2 comes back before v2. |
| Deploys over SSH with a forced command | GitHub's key can run exactly one script. That script accepts only "deploy this image of ours by its digest" or "status". It can't open a shell or change files. |
| No Coolify, SafeLine or CrowdSec | They need root Docker and ports 80 / 443. Apache and CSF / lfd do that job here. |
| Postgres and Redis in containers | cPanel's PostgreSQL is old and has no pgvector. Our image is Postgres 18 + pgvector + WAL-G. |

## Part 2. Prepare before starting

| # | What | Who |
|---|---|---|
| P1 | Your SSH key: `ssh-keygen -t ed25519 -f "%USERPROFILE%\.ssh\kairox_kx" -C "kairox-admin"` (in cmd) | you |
| P2 | The images in GitHub's registry (GHCR). The backend's release (a `v*` tag) gives `ghcr.io/arifaa-pack/app`. Each frontend repo's image workflow gives `ghcr.io/arifaa-pack/website`, `/crm` and `/cms`. Also a GitHub token (classic) with only `read:packages`, so the server can pull them. | you |
| P3 | The frontend repos' **repository variables**, which are fixed into the images at build time. Website: `NEXT_PUBLIC_ARIFA_API_URL=https://api.arifa.parts`, `NEXT_PUBLIC_MEDIA_URL=https://files.arifa.parts/arifapack`, `NEXT_PUBLIC_TURNSTILE_SITE_KEY`, `NEXT_PUBLIC_WHATSAPP_NUMBER`. CRM and CMS: nothing (`API_URL` defaults to `http://api:8000`). Then build once (a push to `main`). | you / frontend developer |
| P4 | Four deploy keys for GitHub Actions, one per repo, made on your PC. In cmd: `for %r in (backend website crm cms) do ssh-keygen -t ed25519 -N "" -f "%USERPROFILE%\.ssh\kx_deploy_%r" -C "github-%r"` (in a `.bat` file, write `%%r` instead of `%r`). | you |
| P5 | In cPanel → Email Accounts: the mailbox `sales@arifa.parts` with a strong password. Stalwart logs in with it to send; mail **to** it goes to Stalwart (R10). | you |
| P6 | The app's own secrets: the Claude key, WhatsApp, the Telegram bot, the Turnstile keys (Cloudflare dashboard → Turnstile; a free account, no DNS change; hostname `arifa.parts`), Telnyx when calls start. List: [`GO_LIVE_CHECKLIST.md`](GO_LIVE_CHECKLIST.md) part A. | you / Arifa |

No Cloudflare R2 and no Amazon SES are needed on this server (#360, #361).

## Part 3. The meeting: the client runs these as root (WHM → Terminal)

**R1 🔍 Checks**
```bash
getenforce
git --version
grep -iE '^\s*(Port|PermitRootLogin|PasswordAuthentication|AllowUsers|AllowGroups)\b' /etc/ssh/sshd_config
grep -E '^(TCP_IN|TCP_OUT|SMTP_BLOCK|SMTP_ALLOWUSER)\s*=' /etc/csf/csf.conf
ss -lntp | grep -E ':(3000|3001|3002|6006|7880|8000|9000|9001|2525|18080)\b' || echo "ports free"
```
*Purpose:*
- SELinux is `Disabled` and git exists. If git is missing: 📦 `dnf install -y git`.
- SSH has no user allow-list. If it has one, add `kx` to it.
- Outbound 443 is open.
- The ports the containers will use are free. Expect `ports free`. If one is taken, choose another port in that stack's override, and in R8.

**R2 📦 Install the Compose tool** (version 2.24 or later reads the overrides' `!reset` / `!override`)
```bash
cd /tmp
curl -fsSLO https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64
curl -fsSLO https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64.sha256
sha256sum -c docker-compose-linux-x86_64.sha256
install -m 0755 docker-compose-linux-x86_64 /usr/local/bin/docker-compose
docker-compose version
```
*Purpose:* the one missing program. It reads the compose files and asks Podman to run the containers. `OK` means the download is genuine.

**R3 ⚙️ Allow CPU and memory limits for normal users**
```bash
mkdir -p /etc/systemd/system/user@.service.d
printf '[Service]\nDelegate=cpu cpuset io memory pids\n' > /etc/systemd/system/user@.service.d/delegate.conf
systemctl daemon-reload
```
*Purpose:* without this, the memory and CPU ceilings in the compose files can't apply to `kx`'s containers.

**R4 ⚙️ Create the user `kx` and give you SSH access** (skip if `id kx` already answers)
```bash
useradd -m -s /bin/bash -c "Kairox app containers" kx
grep '^kx:' /etc/subuid /etc/subgid
loginctl enable-linger kx
mkdir -p /home/kx/.ssh
echo 'PASTE-YOUR-ssh-ed25519-LINE (P1, kairox_kx.pub)' > /home/kx/.ssh/authorized_keys
chmod 700 /home/kx/.ssh && chmod 600 /home/kx/.ssh/authorized_keys && chown -R kx:kx /home/kx/.ssh
id kx
```
*Purpose:*
- `useradd` creates a normal user with no password, no sudo and no admin group. With no password, a password login is impossible: keys only.
- `subuid` / `subgid` are the user ids for containers only, so root inside a container is not root on the server.
- `linger` keeps `kx`'s containers running without a login, and starts them at boot.

**R5 ⚙️ CSF firewall**
```bash
cp /etc/csf/csf.conf /etc/csf/csf.conf.bak-kairox
grep -qx 'user:kx' /etc/csf/csf.pignore || echo 'user:kx' >> /etc/csf/csf.pignore
```
- If `SMTP_BLOCK = "1"`: in **WHM → Plugins → ConfigServer Security & Firewall → Firewall Configuration**, add `kx` to `SMTP_ALLOWUSER`, then **Change** → **Restart csf+lfd**.
- Otherwise run 🔄 `csf -r`.

*Purpose:*
- lfd stops flagging Postgres and the workers as "excessive process" alerts.
- Stalwart may connect to `mail.arifa.parts:465` to send. `SMTP_BLOCK` blocks that for every user not listed.

GitHub's deploy runners come from changing addresses. So SSH (port 22) must stay open to the internet for key logins, which is the cPanel default. lfd blocks address ranges that try passwords.

**R6 🔍 You test your login** from your PC:
```
ssh -i "%USERPROFILE%\.ssh\kairox_kx" kx@162.0.220.29
```
If it's blocked, the client runs `csf -a <your IP> "kairox admin"`.

**R7 ⚙️ Subdomains and HTTPS certificates**
```bash
for d in api crm cms files; do
  uapi --user=arifaparts SubDomain addsubdomain domain=$d rootdomain=arifa.parts dir=$d.arifa.parts
done
/usr/local/cpanel/bin/autossl_check --user=arifaparts
```
*Purpose:* creates the DNS records (DNS is on this server) and free certificates. Wait until **WHM → SSL/TLS → Manage AutoSSL → Manage Users → arifaparts** shows the four certificates.

**R8 ⚙️🔄 Apache routing** (only after the certificates exist)
```bash
A=/etc/apache2/conf.d/userdata
https_redirect() {   # plain HTTP -> HTTPS, except the certificate checks
  mkdir -p $A/std/2_4/arifaparts/$1
  cat > $A/std/2_4/arifaparts/$1/kairox.conf <<'EOF'
RewriteEngine On
RewriteCond %{REQUEST_URI} !^/\.well-known/
RewriteRule ^ https://%{HTTP_HOST}%{REQUEST_URI} [R=301,L]
EOF
}
proxy() {            # proxy <host> <port> [extra ProxyPass options]
  mkdir -p $A/ssl/2_4/arifaparts/$1
  cat > $A/ssl/2_4/arifaparts/$1/kairox.conf <<EOF
ProxyPreserveHost On
ProxyPass        /.well-known !
ProxyPass        /  http://127.0.0.1:$2/ timeout=300 $3
ProxyPassReverse /  http://127.0.0.1:$2/
RequestHeader set X-Forwarded-Proto "https"
EOF
  https_redirect $1
}
proxy api.arifa.parts 8000 flushpackets=on
echo 'SetEnv no-gzip 1' >> $A/ssl/2_4/arifaparts/api.arifa.parts/kairox.conf
proxy crm.arifa.parts 3001
proxy cms.arifa.parts 3002

# files: only the website's media (public read) and the CMS's signed uploads, never the rest of the file store
mkdir -p $A/ssl/2_4/arifaparts/files.arifa.parts
cat > $A/ssl/2_4/arifaparts/files.arifa.parts/kairox.conf <<'EOF'
ProxyPreserveHost On
ProxyPass        /arifapack/cms/media/  http://127.0.0.1:9000/arifapack/cms/media/ timeout=300
ProxyPassReverse /arifapack/cms/media/  http://127.0.0.1:9000/arifapack/cms/media/
RequestHeader set X-Forwarded-Proto "https"
RedirectMatch 404 ^/(?!\.well-known/|arifapack/cms/media/)
EOF
https_redirect files.arifa.parts

/scripts/rebuildhttpdconf && httpd -t
```
Only if it says `Syntax OK`: 🔄 `/scripts/restartsrv_httpd`

*Purpose:*
- HTTPS traffic for each subdomain goes to the container's port on `127.0.0.1`. Plain HTTP is redirected to HTTPS. `/.well-known` stays out of the proxy, so AutoSSL can renew the certificates.
- **api:** `flushpackets=on` and `no-gzip` let the website chat's streamed answer (Server-Sent Events) reach the visitor word by word, instead of all at the end.
- **files:** `ProxyPreserveHost` matters here. A CMS upload is signed for the host `files.arifa.parts`, and MinIO checks that signature. Every path except the website's media answers 404.
- Apache adds the visitor's address to `X-Forwarded-For`. The app takes the last entry, which is the one Apache added, so a visitor can't fake it.
- The `include` files survive cPanel rebuilds and updates. Never edit `httpd.conf` directly.

To undo if `httpd -t` fails: `rm -rf /etc/apache2/conf.d/userdata/*/2_4/arifaparts/{api,crm,cms,files}.arifa.parts && /scripts/rebuildhttpdconf`

**R9 🔍 Check** from your PC: `curl -I https://api.arifa.parts` should give **503** with a valid certificate. That's correct for now: Apache works, and the app isn't started yet.

**R10 ⚙️🔄 Exim: mail for `sales@arifa.parts` goes to Stalwart**

First save the current settings: **WHM → Service Configuration → Exim Configuration Manager → Backup**. Then open **Advanced Editor**.
- In the box **PREROUTERS**, paste:
  ```
  kx_sales_to_stalwart:
    driver = manualroute
    domains = arifa.parts
    local_parts = sales
    route_list = * 127.0.0.1
    self = send
    transport = kx_smtp_2525
    no_more
  ```
- In the box **TRANSPORTSTART**, paste:
  ```
  kx_smtp_2525:
    driver = smtp
    port = 2525
    allow_localhost
    hosts_avoid_tls = 127.0.0.1
  ```
- **Save**. Exim checks the file and restarts.

Check with 🔍 `exim -bt sales@arifa.parts`. It must name the router `kx_sales_to_stalwart` and the transport `kx_smtp_2525`.

*Purpose:* a buyer's reply to `sales@arifa.parts` reaches Stalwart, where the app reads it. Every other address of the domain is delivered as today. Until Stalwart runs (step C4), Exim keeps that mail in its queue and retries for days, so nothing is lost if C4 follows within a day or two.

## Part 4. As `kx`: one-time set-up (you, over SSH)

**K1 🔄 Podman's API socket, the shell settings and short image names**
```bash
systemctl --user enable --now podman.socket
cat >> ~/.bashrc <<'EOF'
export DOCKER_HOST=unix:///run/user/$(id -u)/podman/podman.sock
export PATH="$HOME/bin:$PATH"
alias kxs='bash ~/kairox/infra/cpanel/kx-stack.sh'
EOF
source ~/.bashrc
mkdir -p ~/.config/containers
cat > ~/.config/containers/registries.conf <<'EOF'
unqualified-search-registries = ["docker.io"]
short-name-mode = "permissive"
EOF
podman info --format '{{.Host.CgroupsVersion}} {{.Host.NetworkBackend}}'     # 🔍 expect: v2 netavark
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers  # 🔍 cpu memory pids
```
*Purpose:*
- docker-compose talks to Podman through the socket.
- `registries.conf` lets a short name such as `alpine:3.22` (used by the backup scripts) mean Docker Hub without a question. Without it, a script run from cron stops at "cannot prompt".

**K2 ⚙️ Private networks** (the same design as [`infra/server/README.md`](../infra/server/README.md) §1)
```bash
podman network create --internal --subnet 10.201.0.0/24 kx-data   # database; pg_hba.conf trusts only this subnet
podman network create --internal kx-files   # MinIO's S3 API: the app and WAL-G only
podman network create --internal kx-ai      # embeddings / speech (no auth, so no internet and not public)
podman network create --internal kx-mail    # Stalwart's JMAP
podman network create --internal kx-obs     # Phoenix (AI traces)
podman network create --subnet 10.200.0.0/24 kx-proxy   # api, MinIO, the screens (the CRM / CMS reach api:8000 here)
```

**K3 ⚙️ Get the repo** with a read-only deploy key
```bash
ssh-keygen -t ed25519 -f ~/.ssh/github_deploy -N "" -C "arifa-server"
cat ~/.ssh/github_deploy.pub      # GitHub → Arifaa-Pack/Backend → Settings → Deploy keys → Add (read-only)
printf 'Host github.com\n  IdentityFile ~/.ssh/github_deploy\n' >> ~/.ssh/config && chmod 600 ~/.ssh/config
git clone git@github.com:Arifaa-Pack/Backend.git ~/kairox
cd ~/kairox && git checkout main        # or the release tag you deploy
install -D -m 0755 ~/kairox/infra/cpanel/bin/docker ~/bin/docker   # `docker` = podman for the backup scripts
```
*Purpose:*
- The server needs the compose files, the overrides, the scripts, the Postgres image source and `pgbouncer.ini`.
- A deploy key can read only this one repo.

**K4 ⚙️ Folders**: secrets outside Git, logs, and MinIO's data
```bash
install -d -m 0700 ~/secrets ~/logs ~/kx-storage
(umask 077; openssl rand -hex 32 > ~/secrets/postgres_password)
```

**K5 ⚙️ `~/secrets/compose.env`**: the values the compose files fill in
```bash
(umask 077; cp ~/kairox/infra/cpanel/env/compose.env.example ~/secrets/compose.env)
nano ~/secrets/compose.env
```
- Every `CHANGE` gets `openssl rand -hex 32`. The exceptions are the four image lines (K10) and `KX_APP_WEBSITE_REVALIDATE_SECRET`, which takes the same value as in `pack.env`.
- ⚠️ Save `WALG_LIBSODIUM_KEY`, `MINIO_ROOT_PASSWORD` and later `KX_BACKUP_PASSPHRASE` (K12) offline, in a password manager and on paper. Without them, no backup can ever be restored.

**K6 ⚙️ `~/secrets/pack.env`**: the app's settings
```bash
(umask 077; cp ~/kairox/infra/server/stacks/env/pack.env.example ~/secrets/pack.env)
nano ~/secrets/pack.env
```
Change these for this server:
- **Every `CHANGE`.** Each value is described in the file.
- **Redis:** the `CHANGE` inside `KX_REDIS_URL` and `KX_APP_CELERY_BROKER_URL` is the same value as `REDIS_PASSWORD` in K5.
- **Database passwords:** make one random password per role (`openssl rand -hex 24`). Put them in the 4 `KX_*_DSN` and the 4 `KX_MIGRATE_*_DSN` lines, and use the same values in C2.
- **Domains:** `arifapack.com` becomes **`arifa.parts`** everywhere:

  | Setting | Value |
  |---|---|
  | `KX_JWT_ISSUER`, `KX_AUTO_PUBLIC_BASE_URL` | `https://api.arifa.parts` |
  | `KX_APP_CORS_ORIGINS` | `["https://crm.arifa.parts","https://cms.arifa.parts"]` (staff sign-in checks the page's origin against this list) |
  | `KX_APP_CORS_PUBLIC_ORIGINS` | `["https://arifa.parts","https://www.arifa.parts"]` |
  | `KX_APP_WEBSITE_URL` | `https://arifa.parts` |
  | `KX_STORAGE__PUBLIC_ENDPOINT_URL` | `https://files.arifa.parts` |
  | `KX_APP_MEDIA_PUBLIC_URL` | `https://files.arifa.parts/arifapack` |
  | `KX_AUTO_SES__FROM_ADDRESS` | `sales@arifa.parts` (the From address of every email; the name of the setting is historical) |
  | `KX_AUTO_STALWART__USERNAME`, `__PASSWORD` | the Stalwart account the app logs in with: `sales` and a new password (`openssl rand -hex 24`); the same two values go to `stalwart_setup.py` in C4 |
  | `KX_AUTO_STALWART__AUTHSERV_ID` | `mail.arifa.parts` |
  | `KX_APP_OPS_ALERT_EMAILS` | the staff addresses for system alerts |
  | `LIVEKIT_URL`, `KX_APP_LIVEKIT_URL` | `wss://voice.arifa.parts` (used once calls start) |

- **Delete these lines.** Each one is for a part this server does not run:

  | Line | Why |
  |---|---|
  | `KX_TRUSTED_CLIENT_IP_HEADER=CF-Connecting-IP` | No Cloudflare in front. The app then takes the visitor's address from what Apache adds. |
  | `KX_APP_OTLP_ENDPOINT` | No SigNoz on this server. The app logs to journald (`kxs logs app api`). |
  | `KX_APP_AI_TRACE_ENDPOINT`, `KX_APP_AI_TRACE_HEADERS` | Until the obs stack (Phoenix) runs (Part 9). |

- **Leave empty:** `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`. With the free plan the email field is Stalwart only. SES is not used here.
- **`KX_STORAGE__SECRET_ACCESS_KEY`:** the app key's secret from K12 (the same value as in `storage.env`).
- **`KX_APP_FORWARDED_ALLOW_IPS`:** leave it for now. It is set in C7.

**K7 ⚙️ `~/secrets/stacks.conf`**: which stacks and services run
```bash
cp ~/kairox/infra/cpanel/env/stacks.conf.example ~/secrets/stacks.conf
```
- Start: `KX_STACKS="storage data ai mail app web"`, app `api worker worker-ai beat`, web `crm-web cms-web`.
- Add `web`, `voice` and `obs` as Part 9 says.
- `KX_IMAGE_PREFIX` limits deploys to `ghcr.io/arifaa-pack/{app,website,crm,cms}`.

**K8 ⚙️ `~/secrets/mail.env`**: Stalwart's first-start admin
```bash
(umask 077; cp ~/kairox/infra/cpanel/env/mail.env.example ~/secrets/mail.env)
sed -i "s/admin:CHANGE/admin:$(openssl rand -hex 24)/" ~/secrets/mail.env && cat ~/secrets/mail.env
```

**K9 🔍 The overrides and the control script** are already in the checkout. There is nothing to write.
- [`infra/cpanel/overrides/compose.<stack>.cpanel.yml`](../infra/cpanel/overrides/) change only this:
  - logs go to journald;
  - `oom_score_adj` is removed, because a non-root user can't lower it;
  - ports are published only on `127.0.0.1`;
  - Postgres and speech use the images built on this server (`localhost/kairox/...`, never pulled);
  - Stalwart moves to `127.0.0.1:2525` (SMTP from Exim) and `127.0.0.1:18080` (admin);
  - LiveKit uses the host network.
- [`infra/cpanel/kx-stack.sh`](../infra/cpanel/kx-stack.sh) (alias `kxs`):
  - `kxs up` starts the stacks of `KX_STACKS` in order, and waits for each to be healthy before the next.
  - Inside the app stack, compose runs `migrate` first. The script then waits until `127.0.0.1:8000/healthz` answers.
  - `kxs stop` stops them in reverse order.
  - `kxs deploy` is in Part 7.
  - Run `kxs` alone for the list of commands.

**K10 📦 Images**
```bash
podman build -t localhost/kairox/postgres:18 ~/kairox/infra/server/postgres     # Postgres 18 + pgvector + WAL-G
podman login ghcr.io -u <github-user> --authfile ~/.config/containers/auth.json # paste the read:packages token (P2)
```
The login is kept in `~/.config`, because `/run/user` is emptied at every reboot. Then pin the first images: put each one's digest into `compose.env`.
```bash
for i in app website crm cms; do
  podman pull --authfile ~/.config/containers/auth.json ghcr.io/arifaa-pack/$i:<tag> >/dev/null
  echo "$i: ghcr.io/arifaa-pack/$i@$(podman image inspect --format '{{.Digest}}' ghcr.io/arifaa-pack/$i:<tag>)"
done
```
Copy the four lines into `KX_APP_IMAGE`, `KX_WEB_IMAGE`, `KX_CRM_WEB_IMAGE` and `KX_CMS_WEB_IMAGE` in `~/secrets/compose.env`. `<tag>` is the release tag, or `sha-<12 chars>` of a `main` build.

`KX_WEB_IMAGE` needs a value even while the website is not live: the web stack's file is read whole.

If GHCR is not ready, build the app here instead:
```bash
cd ~/kairox && podman build -t localhost/kairox/app:$(git rev-parse --short HEAD) .
```
Then set `KX_APP_IMAGE=localhost/kairox/app:<that id>`. `kxs deploy` accepts only GHCR images, so later releases go through GitHub.

**K11 ⚙️ GitHub's deploy keys**: one line per repo, each forced to the gate script
```bash
for r in backend website crm cms; do
  printf 'restrict,command="/bin/bash /home/kx/kairox/infra/cpanel/kx-deploy-gate.sh" %s\n' \
    "PASTE the kx_deploy_$r.pub line (P4)" >> ~/.ssh/authorized_keys
done
nano ~/.ssh/authorized_keys          # replace each PASTE ... with the real public key line
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub   # 🔍 the server's fingerprint, to compare below
```
Then, on your PC:
- `ssh-keyscan -t ed25519 162.0.220.29`. Check the fingerprint matches the one above (`ssh-keyscan -t ed25519 162.0.220.29 | ssh-keygen -lf -`).
- In each of the four GitHub repos, under **Settings → Environments → `production`**:

  | Kind | Name | Value |
  |---|---|---|
  | secret | `KX_DEPLOY_SSH_KEY` | that repo's private key file (`kx_deploy_<repo>`) |
  | secret | `KX_DEPLOY_KNOWN_HOSTS` | the `ssh-keyscan` line |
  | variable | `KX_DEPLOY_HOST` | `162.0.220.29` |
  | variable | `KX_DEPLOY_USER` | `kx` |
  | variable | `KX_DEPLOY_PORT` | `22` |
  | variable (backend) | `KX_HEALTH_URL` | `https://api.arifa.parts/healthz` |
  | variable (frontends) | `HEALTH_URL` | `https://crm.arifa.parts/`, `https://cms.arifa.parts/` (the website: only once it is live) |

  Also set required reviewers and the deployment tag rule `v*` on that environment.

Test from your PC: `ssh -i "%USERPROFILE%\.ssh\kx_deploy_backend" kx@162.0.220.29 status` prints the containers. `... kx@162.0.220.29 ls` must be refused. Every call is logged in `~/logs/deploy.log`.

*Purpose:*
- `restrict` takes away the shell, port forwarding and the terminal.
- The gate accepts only `deploy app <ref@digest>`, `deploy web <service> <ref@digest>` and `status`.
- `kx-stack.sh` also accepts only Arifa's four image names.
- A leaked key can, at worst, redeploy an older Arifa image. One key per repo can be removed alone.

**K12 ⚙️ The backup and file-store settings** (all `0600` in `~/secrets`)
```bash
(umask 077; cat > ~/secrets/storage.env <<'EOF'
MINIO_ROOT_USER=kx-root
MINIO_ROOT_PASSWORD=<the same value as in compose.env>
KX_STORAGE_BUCKET=arifapack
KX_BACKUP_BUCKET=kx-backups
KX_STORAGE__ACCESS_KEY_ID=kx-app
KX_STORAGE__SECRET_ACCESS_KEY=<openssl rand -hex 32; the same value goes to pack.env>
KX_BACKUP_PUSH_KEY_ID=kx-backup-push
KX_BACKUP_PUSH_SECRET=<the same value as in compose.env>
KX_BACKUP_PRUNE_KEY_ID=kx-backup-prune
KX_BACKUP_PRUNE_SECRET=<openssl rand -hex 32>
EOF
)
(umask 077; cat > ~/secrets/backup.env <<'EOF'
KX_BACKUP_PASSPHRASE=<openssl rand -hex 32; keep a copy offline>
KX_BACKUP_BUCKET=kx-backups
KX_BACKUP_PUSH_KEY_ID=kx-backup-push
KX_BACKUP_PUSH_SECRET=<as in storage.env>
KX_BACKUP_PRUNE_KEY_ID=kx-backup-prune
KX_BACKUP_PRUNE_SECRET=<as in storage.env>
KX_BACKUP_HEARTBEAT_URL=<a Healthchecks.io check, daily>
KX_RESTORE_HEARTBEAT_URL=<a Healthchecks.io check, monthly>
EOF
)
(umask 077; cat > ~/secrets/walg-prune.env <<'EOF'
WALG_S3_PREFIX=s3://kx-backups/backups/postgres
AWS_ENDPOINT=http://minio:9000
AWS_REGION=us-east-1
AWS_S3_FORCE_PATH_STYLE=true
AWS_ACCESS_KEY_ID=kx-backup-prune
AWS_SECRET_ACCESS_KEY=<as in storage.env>
WALG_LIBSODIUM_KEY=<as in compose.env>
WALG_LIBSODIUM_KEY_TRANSFORM=hex
EOF
)
(umask 077; cat > ~/secrets/pg-health.env <<'EOF'
KX_PG_HEALTH_URL=<a Healthchecks.io check, period 10 min, grace 10 min>
KX_DISK_PATH=/home/kx/.local/share/containers /home/kx/kx-storage
EOF
)
```
Install rclone for `kx` (used by the volume backup), without root:
```bash
cd /tmp && curl -fsSLO https://downloads.rclone.org/rclone-current-linux-amd64.zip \
  && python3 -m zipfile -e rclone-current-linux-amd64.zip . && install -m 0755 rclone-*-linux-amd64/rclone ~/bin/rclone \
  && rclone version | head -1
```

## Part 5. First start

**C1 🔄 The file store** (WAL-G needs it before Postgres starts)
```bash
kxs dc storage up -d --wait
set -a; . ~/secrets/storage.env; set +a; bash ~/kairox/infra/server/storage/setup.sh
```
*Purpose:* makes the two buckets (`arifapack`, `kx-backups`, the second one versioned), the three keys and the public read of `cms/media/` only. It is safe to run again.

**C2 🔄 Database**
```bash
kxs dc data up -d --wait
kxs dc data exec -e KX_BOOTSTRAP_PREFIXES=pack_ \
  -e KX_PW_PACK_CRM_APP=<pw> -e KX_PW_PACK_AUTOMATION_APP=<pw> -e KX_PW_PACK_AGENTS_APP=<pw> \
  -e KX_PW_PACK_CMS_APP=<pw> -e KX_PW_PACK_REPORTING_RO=<pw> \
  postgres /kx/db_bootstrap.sh
kxs dc data exec -T postgres psql -Atc "SELECT '\"'||rolname||'\" \"'||rolpassword||'\"' FROM pg_authid WHERE rolname LIKE 'pack\_%'" > ~/secrets/userlist.txt
chmod 644 ~/secrets/userlist.txt     # pgbouncer runs as a non-root user inside; the 0700 folder keeps others out
kxs dc data restart pgbouncer
kxs dc data exec postgres sh -c 'wal-g backup-push "$PGDATA"'   # first full backup to MinIO
kxs dc data exec postgres wal-g backup-list                      # 🔍 must list one backup
```
*Purpose:* creates the 4 databases, their roles and extensions (the passwords are the ones in `pack.env`'s DSNs), then PgBouncer's login list and the first backup.

**C3 🔄 AI stack.** The first start downloads the embedding model, about 3 GB:
```bash
kxs dc ai up -d --wait embeddings
```

**C4 🔄 Mail: Stalwart**
```bash
kxs dc mail up -d --wait
```
Then set it up from your PC through a tunnel. Stalwart's admin port is only on the server's `127.0.0.1:18080`.
```
ssh -i "%USERPROFILE%\.ssh\kairox_kx" -N -L 48090:127.0.0.1:18080 kx@162.0.220.29
```
In a second PowerShell window, in the repo:
```powershell
$env:STALWART_URL = "http://localhost:48090/jmap"   # not 38090: that is the local test stack's Stalwart
$env:KX_MAIL_USER = "sales@arifa.parts"           # the cPanel mailbox (P5): Stalwart sends as it
$env:KX_MAIL_PASSWORD = "<its cPanel password>"
$env:KX_MAIL_RELAY_HOST = "mail.arifa.parts"; $env:KX_MAIL_RELAY_PORT = "465"
$env:KX_AUTO_STALWART__USERNAME = "sales"; $env:KX_AUTO_STALWART__PASSWORD = "<as in pack.env>"
uv run python live-test/scripts/stalwart_setup.py "admin:<the password in ~/secrets/mail.env>"
```
- When the script asks for a restart, run 🔄 `kxs dc mail restart stalwart` on the server, then run the script again.
- After the second run, set `KX_STALWART_RECOVERY_ADMIN=` (empty) in `~/secrets/mail.env` and run 🔄 `kxs dc mail up -d`. The recovery login is then gone. Stalwart's own new admin login is in `live-test/.local/stalwart_admin.txt` on your PC (git-ignored).
- 🔍 Test: send a mail from any outside address to `sales@arifa.parts`. `kxs logs mail` shows it arriving from Exim.

*What the script sets up:*
- the domain `arifa.parts`;
- the account `sales`, the app's login;
- the one route out: `mail.arifa.parts:465`, logged in as the cPanel mailbox. Exim signs it with the domain's DKIM key, and the SPF record already names this server.

**C5 🔄 App stack**
```bash
kxs dc app up -d api worker worker-ai beat
kxs ps                                         # 🔍 migrate "Exited (0)", the rest "Up/healthy"
curl -s http://127.0.0.1:8000/healthz          # 🔍 inside the server
curl -s https://api.arifa.parts/healthz        # 🔍 through Apache and HTTPS: 200 now instead of 503
curl -s https://api.arifa.parts/healthz/beat   # 🔍 the scheduler is alive
```

**C6 ⚙️ First users, platform matrix, Telegram**
```bash
kxs dc app exec api kx first-run --md-email … --md-name … --admin-email … --admin-name …
kxs dc app exec api kx platform show
kxs dc app exec api kx telegram set-webhook && kxs dc app exec api kx telegram info
```
*Purpose:*
- `first-run` creates the MD and the admin. Their one-time passwords are printed once.
- `platform show` shows the paid / free matrix.
- `set-webhook` points the Telegram bot at `https://api.arifa.parts/webhooks/telegram`.

The break-glass admin and the rest of the launch list: [`DEPLOYMENT.md`](DEPLOYMENT.md) step 9, [`GO_LIVE_CHECKLIST.md`](GO_LIVE_CHECKLIST.md).

**C7 ⚙️ Trust Apache's forwarded headers.** This makes the api see `https` and the real visitor address. Run it before C8, so that only Apache is talking to the api:
```bash
curl -s https://api.arifa.parts/v1/does-not-exist >/dev/null; kxs peers   # 🔍 the addresses connected to the api
```
- `kxs peers` lists who is connected to the api's port. One address is `127.0.0.1`: the container's own health check. The other is the address the api sees for Apache. With rootless Podman, that is the gateway Podman forwards the published port through.
- Put that address into `pack.env` as `KX_APP_FORWARDED_ALLOW_IPS=<address>`, then run 🔄 `kxs dc app up -d api`.
- If `kxs peers` shows only `127.0.0.1`, run the two commands again within 5 seconds of each other.
- **Never use `*`.**

**C8 🔄 The screens**
```bash
kxs dc web up -d --wait crm-web cms-web
curl -sI https://crm.arifa.parts/ | head -1; curl -sI https://cms.arifa.parts/ | head -1   # 🔍 200 or a redirect to /login
```
🔍 Sign in on `https://crm.arifa.parts` and `https://cms.arifa.parts`. In the CMS, upload one photo: it must show from `https://files.arifa.parts/arifapack/cms/media/...`.

**C9 🔍 Everything together:** `kxs stop && kxs up && kxs ps`. Then Part 6.

## Part 6. Start by itself after a reboot

```bash
mkdir -p ~/.config/systemd/user
cp ~/kairox/infra/cpanel/systemd/kx-stack.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable kx-stack.service
```
*Purpose:*
- **At boot:** `linger` (R4) starts `kx`'s systemd, which runs `kxs up` in the right order.
- **At shutdown:** it stops the containers gently. Postgres gets 120 s, and the workers finish their jobs.
- **Crash restarts:** Podman handles them itself (`restart: unless-stopped`).
- **Test:** ask the client for one reboot in a quiet hour. Then check `curl https://api.arifa.parts/healthz`.

## Part 7. Releases and updates

| Change | What happens |
|---|---|
| A `v*` tag on the backend | CI runs in full. Then the images are built and pushed to GHCR. The `production` environment's reviewers approve. Then `deploy app ghcr.io/arifaa-pack/app:<tag>@sha256:…` is sent over SSH ([`release.yml`](../.github/workflows/release.yml)). |
| A push to `main` of a frontend repo | The image is built and pushed (`:sha-<12>`). It is not deployed: there is no staging server. |
| A `v*` tag on a frontend repo | The image is built and pushed. After approval, `deploy web <crm-web / cms-web / web> <ref@digest>` is sent (`.github/workflows/image.yml` in each frontend repo). |

On the server, `kxs deploy` does this:
1. It pulls the image first, so a wrong reference changes nothing.
2. It writes the image into `~/secrets/compose.env` and keeps the old value in `~/secrets/deploy-history.log`.
3. It recreates the services:
   - app: `migrate` first, then api, the workers and beat;
   - a screen: that one container only.
4. It fails unless the service answers on `127.0.0.1` within 5 minutes.

A screen that is not in `KX_WEB_SERVICES` (the website before it goes live) is only recorded, not started.

By hand, as `kx`:
```bash
kxs deploy app ghcr.io/arifaa-pack/app:<tag>@sha256:<digest>
kxs deploy web crm-web ghcr.io/arifaa-pack/crm:<tag>@sha256:<digest>
tail ~/secrets/deploy-history.log          # every deploy, old -> new
```
- **Rollback:** `kxs deploy app <the previous reference from deploy-history.log>`. Migrations are expand / contract, so the old code still runs on the new schema.
- **Downtime:** the api is down for a few seconds, so deploy outside sales hours.
- **Changes to `infra/`** (compose files, overrides, scripts) are never pulled by a deploy, on purpose: GitHub's key cannot change what runs. Before deploying a release that changed them, run `cd ~/kairox && git pull`, then `kxs up`.

## Part 8. Backups and monitoring

Install the cron table once:
```bash
cp ~/kairox/infra/cpanel/cron/kx.crontab.example ~/secrets/kx.crontab
sed -i "s|/run/user/UID|/run/user/$(id -u)|" ~/secrets/kx.crontab && crontab ~/secrets/kx.crontab && crontab -l
```

| What | How |
|---|---|
| Database | WAL-G sends every change to MinIO, continuously and encrypted. Each night at 02:00 it takes a full backup. At 02:45, the prune key keeps 7 full backups. Restores and the monthly restore test: [`infra/server/runbooks/restore.md`](../infra/server/runbooks/restore.md). |
| Mail (Stalwart's volumes) | At 03:30, an encrypted copy goes to MinIO ([`volumes-backup.sh`](../infra/server/backup/volumes-backup.sh)). Stalwart stops for the seconds it takes. A restore test runs on the first Monday of each month. |
| Backup watch | Every 10 minutes, [`pg-health-check.sh`](../infra/server/backup/pg-health-check.sh) checks three things: WAL archiving works, the newest full backup is under 26 h old, and the disk is under 80 %. It pings Healthchecks.io, and a missed ping alerts. |
| Secrets | Copy `~/secrets` to an offline password manager. `WALG_LIBSODIUM_KEY`, `KX_BACKUP_PASSPHRASE` and `MINIO_ROOT_PASSWORD` are also kept on paper. |
| Pages | UptimeRobot (free) checks `https://api.arifa.parts/healthz` and `/healthz/beat`, `https://crm.arifa.parts/` and `https://cms.arifa.parts/`, every 5 min. |
| Logs | `kxs logs app api` and `kxs logs app worker`, or `journalctl --user -f`. Deploys are in `~/logs/deploy.log`, cron jobs in `~/logs/*.log`. |
| Note | WHM's own backup does **not** include `/home/kx`, because `kx` is not a cPanel account. The backups sit on the same disks as the data (#360). They cover a deleted row, a bad migration or a broken mailbox. They do not cover the loss of the server. The RAID 1 is not a backup. |

## Part 9. Later steps (each a short session)

1. **Website on `arifa.parts`** (Arifa approves first; it replaces the current site).
   - First import the current site into the CMS: `kxs dc app exec api kx content import-site`.
   - The client adds the R8 `proxy` include for `arifa.parts` → `127.0.0.1:3000`. The same include serves `www`.
   - You add `web` to `KX_WEB_SERVICES` and run `kxs dc web up -d --wait web`. From then on, set the Website repo's `HEALTH_URL`.
2. **Voice.**
   - The client opens TCP 7881, UDP 3478 and UDP 50000:50100 in CSF.
   - The client adds `voice.arifa.parts` (R7) and an R8 `proxy` include → `127.0.0.1:7880`, with `upgrade=websocket` added to the `ProxyPass` line.
   - You build the speech image (`podman build -t localhost/kairox/speech:latest ~/kairox/services/speech`).
   - You add `voice` to `KX_STACKS` and `KX_APP_SERVICES`, and `speech` to `KX_AI_SERVICES`, then run `kxs up`.
3. **AI traces (Phoenix).**
   - Add `obs` to `KX_STACKS` and run `kxs dc obs up -d --wait`.
   - Open `http://localhost:6006` through `ssh -L 6006:127.0.0.1:6006 …`, and create a system API key.
   - Put `KX_APP_AI_TRACE_ENDPOINT=http://phoenix:6006/v1/traces` and the key in `pack.env`, then run `kxs dc app up -d`.
4. **A web application firewall.** cPanel's ModSecurity is loaded with no rules. To add the OWASP rule set (WHM → ModSecurity Vendors), turn it on first in detection-only mode: rules can block the API's JSON.
5. **Before v2: Cloudflare R2** (#360). Files and backups move off the server ([`infra/server/README.md`](../infra/server/README.md) §7). Cloudflare can also go in front of the site then, if Arifa wants it.

## Part 10. Everyday commands (as `kx`)

| Command | Does |
|---|---|
| `kxs ps` | shows every container and its health |
| `kxs logs app api` | follows the api log (also `worker`, `beat`; `kxs logs mail`, `kxs logs data postgres`) |
| `kxs up` / `kxs stop` | starts / stops everything in order |
| `kxs deploy app <ref@digest>` | updates the app (Part 7) |
| `kxs dc app exec api kx platform show` | runs any `kx` command inside the app |
| `kxs images` | the image each running container uses |
| `kxs peers` | the addresses connected to the api right now (C7) |
| `podman stats --no-stream` | memory and CPU per container |
| `tail ~/logs/deploy.log` | who deployed what, and what was refused |

## Part 11. Security: what protects what, and the honest limits

**What protects the system:**
- Only Apache (443) and Exim (25) face the internet. Every container port is on `127.0.0.1`.
- CSF / lfd guard the rest.
- The containers run as `kx`, with no capabilities beyond those each compose file lists. Root inside a container is a sub-id of `kx`, never root on the server.
- The databases, the file store's S3 API, the AI models and Stalwart's JMAP sit on internal networks with no internet.
- `files.arifa.parts` serves only the website's media and the CMS's signed uploads.
- GitHub can only run the deploy gate, with Arifa's own images, pinned by digest, after a reviewer approves.

**Limits:**
1. **Other accounts on this server can reach the `127.0.0.1` ports**: the client's other cPanel sites, their PHP and their cron. Each port still needs its login: MinIO's keys, Stalwart's admin, Phoenix's key, staff sign-in on the api. Two exceptions:
   - A local program could send the api a made-up `X-Forwarded-For`, and so dodge the per-address limits.
   - A local program could hand Stalwart a mail on 2525 directly. Stalwart's own SPF / DKIM checks then mark it unverified (M8).

   This is acceptable while every account on the server is Arifa's own. Ask before a third party gets an account.
2. **No web firewall and no DDoS shield:** the server's address is public, and nothing filters requests before Apache. The app's own limits apply (Turnstile, per-address and per-minute limits, the AI budget). See Part 9 for ModSecurity and Cloudflare.
3. **Shared mail reputation:** the app's emails leave through the same Exim as every site on the server. One site that sends spam can get the server's address blocklisted, and the quotes with it. cPanel's per-domain hourly send limit also applies to `arifa.parts`.
4. **Backups on the same server** (#360). Part 8 says what they cover and what they don't.
5. **cPanel does not support this set-up.** The Apache includes and the Exim Advanced Editor are the supported ways to change those services, and they survive updates. The containers are outside cPanel's view. After cPanel's nightly updates, the UptimeRobot alert is the safety net.
6. **Not run on the server yet.** The most likely surprises at the first start are listed below. Fix them as they appear, and record the fix here:
   - C2: PgBouncer reading `userlist.txt`;
   - C7: the forwarded address;
   - C4: Stalwart behind Exim;
   - R8: the SSE stream through Apache (if the chat's answer arrives all at once, check `flushpackets`).

## Appendix A. What changed from `DEDICATED SERVER SETUP.docx`

| docx (16-21 Dec) | Now (23 Dec) | Why |
|---|---|---|
| WAL-G backups to Cloudflare R2; `R2_*` in `compose.env` (P2) | MinIO on the server (storage stack, C1); R2 before v2 | #360 |
| `web` / `crm-web` in the app stack | their own web stack (`compose.web.yml`) with `cms-web`; port 3002 and `cms.arifa.parts` | 22 Dec: the screens deploy without touching the api |
| no CMS subdomain, no files subdomain | `cms.` and `files.` in R7 / R8 | the CMS screens and the media they upload |
| Stalwart sends through Amazon SES (`mail.env`: SES password) | sends through Exim (`mail.arifa.parts:465`, a cPanel mailbox); `mail.env` has only the first-start admin; the base compose file no longer requires the SES password | Exim owns port 25 and signs DKIM; no AWS account needed |
| "I'll write the router text when you reach this step" | R10: the router and transport | the 21 Dec session |
| overrides and `kx-stack.sh` written by hand in `~/kx-cpanel` | in the repo, `infra/cpanel/`, checked by CI | no drift; reviewed changes |
| `kxs deploy <image>` with a tag, `docker-compose pull` | `kxs deploy app …` or `kxs deploy web …`, always `<ref@digest>`: pull first, digest only, Arifa's images only, history log, health wait | M1: one exact image; rollback from the log |
| "Later, GitHub Actions can run this over SSH" | K11 + Part 7: forced-command deploy keys, the `production` environment | the release pipeline (replaces the Coolify API) |
| `kairox/postgres:18` | `localhost/kairox/postgres:18`, `pull_policy: never` | Podman would look a short name up on Docker Hub |
| — | `registries.conf`, the `docker` → `podman` shim, rclone in `~/bin`, the GHCR login in `~/.config` | the backup scripts, cron, reboots |
| Stalwart admin through `ssh -L 8080:<container ip>:8080` | `127.0.0.1:18080` published, tunnel to it (C4) | rootless containers' addresses can't be reached from the host |
| delete `KX_TRUSTED_CLIENT_IP_HEADER` | also delete `KX_APP_OTLP_ENDPOINT` and the AI trace lines; leave the AWS keys empty; the full domain table (K6) | no SigNoz, no Phoenix yet, no SES |
| nightly `backup-push` cron only | the full kx cron (backup, prune, volume copy, health, restore test) | the repo's backup design (#360) |
| UptimeRobot only | plus Healthchecks.io for the backups | a silent backup failure fills the disk |

## Appendix B. The files of this set-up

| In the repo | On the server |
|---|---|
| `infra/server/stacks/compose.*.yml` | used in place (`~/kairox`) |
| `infra/cpanel/overrides/compose.*.cpanel.yml` | used in place |
| `infra/cpanel/kx-stack.sh`, `kx-deploy-gate.sh` | used in place (alias `kxs`; `authorized_keys`) |
| `infra/cpanel/systemd/kx-stack.service` | `~/.config/systemd/user/` |
| `infra/cpanel/bin/docker` | `~/bin/docker` |
| `infra/cpanel/env/*.example` | `~/secrets/compose.env`, `stacks.conf`, `mail.env` |
| `infra/cpanel/cron/kx.crontab.example` | `crontab` of `kx` |
| `infra/server/stacks/env/pack.env.example` | `~/secrets/pack.env` |
| `infra/server/storage/setup.sh`, `infra/server/backup/*.sh` | used in place, env from `~/secrets/*.env` |
| — (never in Git) | `~/secrets/postgres_password`, `userlist.txt`, `storage.env`, `backup.env`, `walg-prune.env`, `pg-health.env`, `deploy-history.log` |
