# Runbook: restore the database (and the monthly restore test)

WAL-G keeps 7 nightly base backups plus every WAL segment in the backup bucket (`backups/postgres/`), encrypted with `WALG_LIBSODIUM_KEY`. Any second inside that window can be restored. RAID 1 protects against one disk dying, not against deletes or corruption.

**#360 (23 Dec): in v1 the backup bucket is the server's own MinIO** (`kx-backups`, `infra/server/stacks/compose.storage.yml`), reached at `http://minio:9000` on the `kx-files` network (from the host: `http://127.0.0.1:9000`). It covers deletes, corruption and bad migrations; **if the server itself is lost, its backups are lost with it** until Cloudflare R2 comes back before v2 (`infra/server/README.md` §7, which also says how to switch these commands back to R2).

**Keys you need for any restore (kept offline, `infra/server/README.md` §7):** `WALG_LIBSODIUM_KEY` (database) and `KX_BACKUP_PASSPHRASE` (volumes). Without them the backups are unreadable.

## Nightly base backup (Coolify scheduled task on the `postgres` service, 02:00 UTC)

```bash
wal-g backup-push "$PGDATA"
```

## Retention (host cron, 02:45 UTC, the prune key)

The postgres container only holds the push key, which cannot delete (H4). Old backups are deleted from the host with the separate prune key, kept in a root-only file `/opt/kx/secrets/walg-prune.env` (`WALG_S3_PREFIX=s3://kx-backups/backups/postgres`, `AWS_ENDPOINT=http://minio:9000`, `AWS_REGION=us-east-1`, `AWS_S3_FORCE_PATH_STYLE=true`, `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` = the prune key `kx-backup-prune`, `WALG_LIBSODIUM_KEY`, `WALG_LIBSODIUM_KEY_TRANSFORM=hex`). With the push key `wal-g delete` deletes nothing **and still exits 0** (tested 22 Dec): check `wal-g backup-list` shows at most 7 full backups after the first week.

```bash
45 2 * * *  docker run --rm --network kx-files --env-file /opt/kx/secrets/walg-prune.env kairox/postgres:18 wal-g delete retain FULL 7 --confirm
```

The backup bucket is versioned (`storage/setup.sh`): a deleted or overwritten object stays as an older version for 7 more days, then MinIO removes it. (With R2, before v2: the R2 bucket lock, 7 days on `backups/postgres/`, refuses deletes of anything newer, whatever the token.)

## Monthly restore test (first Monday, 30 minutes)

PG18 layout (M9): the volume is mounted at `/var/lib/postgresql` and the cluster lives in the image's `PGDATA`, `/var/lib/postgresql/18/docker`. Never mount at `/var/lib/postgresql/data`: PG18 images refuse to start with it.

1. On the server: `docker run --rm -it --env-file <walg env, incl. WALG_LIBSODIUM_KEY + _TRANSFORM> -v /tmp/restore:/var/lib/postgresql kairox/postgres:18 bash` (`--network kx-files`: it needs the file store, nothing else on `kx-*`; the env file: `walg-prune.env` or the push key with the same settings, since reading needs no delete right)
2. Inside: `wal-g backup-fetch "$PGDATA" LATEST && touch "$PGDATA/recovery.signal" && chown -R postgres:postgres /var/lib/postgresql`.
3. Start it **without archiving** (a test copy must never push WAL into the production prefix): `gosu postgres postgres -c config_file=/etc/postgresql/postgresql.conf -c archive_mode=off -c "restore_command=wal-g wal-fetch %f %p" &`. When recovery ends, check: the four databases are there (`gosu postgres psql -l`: `pack_crm`, `pack_automation`, `pack_agents`, `pack_cms`), `gosu postgres psql -d pack_crm -c 'select count(*) from crm.deals'` (Postgres reads one database per connection), latest `crm.audit_events.at`, `kx migrate --revision head` would be a no-op. Note the minutes it took: that is the restore part of the RTO (`infra/server/README.md` §5).
4. Write the result (date, backup name, minutes, row counts) in `docs/V1_PROGRESS.md` under "restore tests".

## Real restore (server lost or data corrupted)

1. Stop writers: Coolify → stop `api`, `worker`, `worker-ai`, `beat`, `voice`, and the Payload `cms` while it remains (it writes `pack_cms` directly) (the website shows its "contact us on WhatsApp" page).
2. New or wiped server: deploy `compose.storage.yml` first (v1: the backups are in its data directory `/srv/kx-storage`, so this works only if that directory survived; a lost server means no backup until R2 is back, #360), then `compose.data.yml` with an **empty** volume, but do not start the app.
3. `wal-g backup-fetch "$PGDATA" LATEST` (or a named backup; `PGDATA` = `/var/lib/postgresql/18/docker`), `recovery.signal`, `restore_command = 'wal-g wal-fetch %f %p'`, and for point-in-time `recovery_target_time = '2026-11-20 10:42:00+00'`.
4. Start postgres, wait for recovery to finish, run `db_bootstrap.sh` (per-role settings, missing roles / databases). The roles keep the passwords they had in the backup; if `pack.env` now holds different ones, run it with `KX_BOOTSTRAP_ROTATE=1`.
5. **Regenerate PgBouncer's `userlist.txt`** from the restored server, then restart `pgbouncer` (M6: PgBouncer passes SCRAM through only when its verifier is byte-identical to the server's, salt included; a stale line means "password authentication failed" for the app):
   ```bash
   docker compose -f infra/server/stacks/compose.data.yml exec -T postgres psql -At -c \
     "SELECT format('\"%s\" \"%s\"', rolname, rolpassword) FROM pg_authid WHERE rolname LIKE 'pack\_%' AND rolpassword IS NOT NULL" \
     > /opt/kx/secrets/userlist.txt && chmod 600 /opt/kx/secrets/userlist.txt
   ```
6. Start the app stack (`migrate` first). Check `/healthz`, `/healthz/beat`, `kx platform show`.
7. Restore Stalwart volumes from `backups/volumes/` if the mail store was lost (below).

## Volume restore (Stalwart, Coolify config), the monthly test and the quarterly drill

The nightly copies (`backup/volumes-backup.sh`) are encrypted with rclone crypt; file names in the bucket are encrypted too.

1. As root, with `/opt/kx/secrets/backup.env` loaded (`set -a; . /opt/kx/secrets/backup.env; set +a`), define the decrypting remote the way the script does (`remotes.sh` sets `REMOTE` and `BUCKET`: MinIO in v1, R2 with `KX_BACKUP_REMOTE=r2`):
   ```bash
   . /opt/kx/infra/server/backup/remotes.sh
   export RCLONE_CONFIG_KXVOL_TYPE=crypt RCLONE_CONFIG_KXVOL_REMOTE="${REMOTE}:${BUCKET}/backups/volumes"
   export RCLONE_CONFIG_KXVOL_PASSWORD="$(printf '%s' "$KX_BACKUP_PASSPHRASE" | rclone obscure -)"
   rclone lsl kxvol: | sort -k2,3 | tail      # newest copies, real names
   rclone copy kxvol:stalwart-data-<STAMP>.tar.gz /tmp/restore/
   ```
2. Stop Stalwart (Coolify), find the volume by label (`docker volume ls -q --filter label=com.docker.compose.volume=stalwart-data`), and unpack into it:
   `docker run --rm -v <volume>:/dst -v /tmp/restore:/in:ro alpine:3.22 sh -c 'cd /dst && tar -xzf /in/stalwart-data-<STAMP>.tar.gz'`. Same for `stalwart-etc`. Start Stalwart; check the `sales@` mailbox over JMAP and the DKIM keys in the web admin.
3. Coolify config: unpack `coolify-<STAMP>.tar.gz` into `/data` on the new host before re-running the Coolify installer; `ssh/` is not in it (Coolify creates a new key pair; add its public key to `/root/.ssh/authorized_keys`).
4. **Monthly, automatic (M14):** `backup/volumes-restore-test.sh` (first Monday 04:00 from root's cron, header has the line) fetches the newest `stalwart-etc` / `stalwart-data` copies, unpacks them into scratch volumes, checks `config.json` and the RocksDB files, and starts Stalwart on them on an `--internal` network (no egress: nothing in its outbound queue can be sent), failing if it does not listen or logs a panic. It pings `KX_RESTORE_HEARTBEAT_URL` on success.
5. **Quarterly, by hand:** the same with `KX_RESTORE_KEEP=1`, then look inside the restored store: the DKIM keys (RSA + Ed25519) and the `sales@` account exist (through the web admin of the scratch container: a relay on the default bridge, published on loopback only, then joined to the internal network: `docker run -d --name kx-restore-relay -p 127.0.0.1:18080:8080 alpine/socat tcp-listen:8080,fork,reuseaddr tcp:kx-restore-stalwart:8080 && docker network connect kx-restore-test kx-restore-relay`, then `ssh -L 18080:127.0.0.1:18080`, log in with the production admin account; remove the relay afterwards. Verify on the server). Remove the scratch container, network and volumes afterwards (script header), and record the date, file, size and the checks in `docs/V1_PROGRESS.md` under "restore tests".
