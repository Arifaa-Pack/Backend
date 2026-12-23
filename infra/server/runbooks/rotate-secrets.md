# Runbook: rotate secrets

All secrets are Coolify encrypted environment variables or root-only files in `/opt/kx/secrets/` on the host (`pack.env`, `userlist.txt`, `postgres_password`, `backup.env`, `walg-prune.env`, `pg-health.env`, `crowdsec-cloudflare-bouncer.yaml`); no secret is in Git or in the Coolify checkout. Rotate yearly, when a person with access leaves, and at once after a suspected leak.

| Secret | How | Downtime |
| --- | --- | --- |
| Vendor API keys (Anthropic, Gemini, Deepgram, ElevenLabs, Telnyx, Meta, AWS SES, Turnstile; R2 before v2) | create the new key at the vendor, update it where it lives (app keys: `/opt/kx/secrets/pack.env`; `KX_SES_SMTP_PASSWORD`: the mail resource in Coolify; the backup R2 tokens when R2 is back: `infra/server/README.md` §7), redeploy that stack, then revoke the old key | seconds (the redeploy restarts the api, `infra/server/README.md` §10) |
| File store keys (#360: MinIO root, app key, backup push / prune keys) | new secrets in `/opt/kx/secrets/storage.env`, run `storage/setup.sh` (it sets each key's secret again), then put the same values where each key lives: the app key in `pack.env` (redeploy the app), the push key in the data resource's variables (redeploy postgres) and `backup.env`, the prune key in `backup.env` and `walg-prune.env`; the root password: the storage resource's variables, redeploy it | seconds (each redeploy) |
| Database role password | set `KX_PW_PACK_<DB>_APP`, run `db_bootstrap.sh` **with `KX_BOOTSTRAP_ROTATE=1`** (without it existing passwords are left alone, M6: each `ALTER … PASSWORD` stores a new SCRAM salt, and PgBouncer only passes logins through with a byte-identical verifier), regenerate the PgBouncer `userlist.txt` line in `/opt/kx/secrets/userlist.txt` (`SELECT rolname, rolpassword FROM pg_authid WHERE rolname = 'pack_crm_app'`), update the DSNs (`KX_<DB>_DSN` and `KX_MIGRATE_<DB>_DSN` in `pack.env`), redeploy | seconds |
| `KX_JWT_PRIVATE_KEY` | new RSA key with a new `KX_JWT_KEY_ID`; staff sign in again | staff re-login |
| `KX_AUTH__ENCRYPTION_KEY` | **do not rotate casually**: every TOTP seed is encrypted with it; rotation means every staff member enrols again | staff re-enrol |
| `KX_SERVICE_TOKEN_SECRET` | update and redeploy; open website sessions and unsubscribe links in sent emails stop working | visitors restart chat |
| `KX_AUTO_TELNYX__CALLBACK_SECRET` | update and redeploy; calls in progress lose their callbacks | wait for no calls |
| `LIVEKIT_API_KEY/SECRET` | update both the `livekit` stack and the app stack (`LIVEKIT_API_*` and `KX_APP_LIVEKIT_API_*` in `pack.env`) | voice calls in progress drop |
| `KX_APP_WEBSITE_REVALIDATE_SECRET` | change it in the website's environment and in `pack.env` together, redeploy the app stack; a refresh refused in between is retried by the job store, and the site's 60-second fallback covers it | none |
| `REDIS_PASSWORD` | update it in Coolify and in the two redis URLs of `pack.env` together, redeploy the app stack | seconds (queued jobs stay in the AOF) |
| `PHOENIX_SECRET`, Phoenix API key | new secret: everyone signs in again; new system key in Phoenix → `KX_APP_AI_TRACE_HEADERS`, then delete the old key | none |
| `WALG_LIBSODIUM_KEY`, `KX_BACKUP_PASSPHRASE` | **only with a fresh full backup**: old backups stay readable with the old key only, so keep the old key offline until they age out (7 / 14 days) | none |
| SSH keys, Coolify admin | per person; remove leavers at once | none |
