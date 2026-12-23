#!/usr/bin/env bash
# File store set-up (#360, 23 Dec): the buckets, keys and rules of the server's MinIO (the Silo build,
# stacks/compose.storage.yml), which holds the app's files and the backups in v1. Cloudflare R2 (D45) comes back
# before v2: then the app and the backups point at R2 again (infra/server/README.md §7) and this script is not run.
#
# Idempotent: run it after the first start of compose.storage.yml, and again after a change here or a key rotation
# (it re-applies every policy and sets each key's secret to the value in the environment).
# Run as root on the host, env from a root-only file outside the checkout:
#   set -a; . /opt/kx/secrets/storage.env; set +a; bash /opt/kx/infra/server/storage/setup.sh
#
# What it makes:
#   app bucket (KX_STORAGE_BUCKET, e.g. arifapack): quote PDFs, inbound mail, WhatsApp / Telegram media, archives
#     and the CMS library. Private, except anonymous read of cms/media/ (the website's photos, videos, 3D models).
#   backup bucket (KX_BACKUP_BUCKET, default kx-backups): WAL-G under backups/postgres/, the volume tarballs under
#     backups/volumes/ (the same prefixes as on R2). Versioned: a copy that is overwritten or deleted stays
#     KX_BACKUP_NONCURRENT_DAYS more days (default 7), so a leaked push key cannot destroy a backup by writing
#     over it (this stands in for R2's bucket lock).
#   three users, each limited to one bucket:
#     KX_STORAGE__ACCESS_KEY_ID  app bucket: list, read, write, delete                 -> pack.env
#     KX_BACKUP_PUSH_KEY_ID      backup bucket: list, read, write; never delete         -> the data resource
#                                (WAL-G in the postgres container) and backup.env (volume backup script)
#     KX_BACKUP_PRUNE_KEY_ID     backup bucket: list, read, delete (the retention jobs)  -> walg-prune.env and
#                                backup.env only (root-only files on the host, never a container's environment)
#
# Environment:
#   MINIO_ROOT_USER, MINIO_ROOT_PASSWORD   the storage resource's Coolify variables (compose.storage.yml)
#   KX_STORAGE_ADMIN_URL                   default http://127.0.0.1:9000 (the loopback port of compose.storage.yml)
#   KX_STORAGE_BUCKET                      the app bucket (= KX_STORAGE__BUCKET in pack.env)
#   KX_BACKUP_BUCKET                       default kx-backups
#   KX_STORAGE__ACCESS_KEY_ID, KX_STORAGE__SECRET_ACCESS_KEY   the app's key (the same values as pack.env)
#   KX_BACKUP_PUSH_KEY_ID, KX_BACKUP_PUSH_SECRET               the backup push key
#   KX_BACKUP_PRUNE_KEY_ID, KX_BACKUP_PRUNE_SECRET             the backup delete key
#   KX_BACKUP_NONCURRENT_DAYS              default 7
#   KX_IMG_MC                              default pgsty/mc:RELEASE.2026-12-16T00-00-00Z (the client of the Silo build)
#   KX_STORAGE_MC_NETWORK                  default host (the mc container reaches the loopback port)
# Secrets: openssl rand -hex 32 each (key ids: any 3-20 letters / digits, e.g. kx-app, kx-backup-push).
set -euo pipefail

: "${MINIO_ROOT_USER:?set MINIO_ROOT_USER}" "${MINIO_ROOT_PASSWORD:?set MINIO_ROOT_PASSWORD}"
ADMIN_URL="${KX_STORAGE_ADMIN_URL:-http://127.0.0.1:9000}"
APP_BUCKET="${KX_STORAGE_BUCKET:?set KX_STORAGE_BUCKET (the app bucket, = KX_STORAGE__BUCKET)}"
BACKUP_BUCKET="${KX_BACKUP_BUCKET:-kx-backups}"
APP_KEY="${KX_STORAGE__ACCESS_KEY_ID:?set KX_STORAGE__ACCESS_KEY_ID}"
APP_SECRET="${KX_STORAGE__SECRET_ACCESS_KEY:?set KX_STORAGE__SECRET_ACCESS_KEY}"
PUSH_KEY="${KX_BACKUP_PUSH_KEY_ID:?set KX_BACKUP_PUSH_KEY_ID}"
PUSH_SECRET="${KX_BACKUP_PUSH_SECRET:?set KX_BACKUP_PUSH_SECRET}"
PRUNE_KEY="${KX_BACKUP_PRUNE_KEY_ID:?set KX_BACKUP_PRUNE_KEY_ID}"
PRUNE_SECRET="${KX_BACKUP_PRUNE_SECRET:?set KX_BACKUP_PRUNE_SECRET}"
NONCURRENT_DAYS="${KX_BACKUP_NONCURRENT_DAYS:-7}"
IMAGE="${KX_IMG_MC:-pgsty/mc:RELEASE.2026-12-16T00-00-00Z}"
NETWORK="${KX_STORAGE_MC_NETWORK:-host}"

die() { echo "$(date -u +%FT%TZ) storage set-up FAILED: $*" >&2; exit 1; }
for s in "$APP_SECRET" "$PUSH_SECRET" "$PRUNE_SECRET" "$MINIO_ROOT_PASSWORD"; do
  (( ${#s} >= 16 )) || die "every secret needs 16+ characters (openssl rand -hex 32)"
done
[[ "$APP_BUCKET" != "$BACKUP_BUCKET" ]] || die "the app and the backups need two buckets"

WORK="$(mktemp -d)"   # 0700, root: the policy files (no secrets in them)
trap 'rm -rf "$WORK"' EXIT

# the root login reaches mc through the environment (MC_HOST_kx), never the command line (`ps` would show it)
scheme="${ADMIN_URL%%://*}"
hostport="${ADMIN_URL#*://}"
export MC_HOST_kx="${scheme}://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@${hostport}"
mc() { docker run --rm -i --network "$NETWORK" -e MC_HOST_kx -v "$WORK:/p:ro" "$IMAGE" "$@"; }

policy() {  # name, bucket, object actions (JSON list): bucket-level list + the given object actions, one bucket
  cat >"$WORK/$1.json" <<JSON
{"Version": "2012-10-17", "Statement": [
  {"Effect": "Allow", "Action": ["s3:GetBucketLocation", "s3:ListBucket", "s3:ListBucketMultipartUploads"],
   "Resource": ["arn:aws:s3:::$2"]},
  {"Effect": "Allow", "Action": $3, "Resource": ["arn:aws:s3:::$2/*"]}
]}
JSON
  mc admin policy create kx "$1" "/p/$1.json" >/dev/null || die "policy $1"
}

user() {  # key id, secret, policy
  # the secret is read from stdin (mc's prompt), so it never shows on a command line either
  printf '%s\n' "$2" | mc admin user add kx "$1" >/dev/null || die "user $1"
  # attaching an already attached policy is an error in mc: detach first (harmless when nothing is attached)
  mc admin policy detach kx "$3" --user "$1" >/dev/null 2>&1 || true
  mc admin policy attach kx "$3" --user "$1" >/dev/null || die "attach $3 to $1"
}

mc ready kx >/dev/null || die "MinIO does not answer at ${ADMIN_URL} (compose.storage.yml up? the loopback port?)"

# 1. buckets
mc mb --ignore-existing "kx/${APP_BUCKET}" >/dev/null || die "bucket ${APP_BUCKET}"
mc mb --ignore-existing "kx/${BACKUP_BUCKET}" >/dev/null || die "bucket ${BACKUP_BUCKET}"

# 2. the app bucket: private, the CMS library readable by anyone (the website shows it; keys are content hashes)
mc anonymous set none "kx/${APP_BUCKET}" >/dev/null
mc anonymous set download "kx/${APP_BUCKET}/cms/media/" >/dev/null || die "public read of cms/media/"

# 3. the backup bucket: versioned, old versions and delete markers expire after NONCURRENT_DAYS
mc version enable "kx/${BACKUP_BUCKET}" >/dev/null || die "versioning on ${BACKUP_BUCKET}"
mc ilm rule rm --all --force "kx/${BACKUP_BUCKET}" >/dev/null 2>&1 || true
mc ilm rule add --noncurrent-expire-days "$NONCURRENT_DAYS" "kx/${BACKUP_BUCKET}" >/dev/null \
  || die "expiry of old versions on ${BACKUP_BUCKET}"
mc ilm rule add --expire-delete-marker "kx/${BACKUP_BUCKET}" >/dev/null \
  || die "expiry of delete markers on ${BACKUP_BUCKET}"

# 4. keys
policy kx-app "$APP_BUCKET" \
  '["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]'
policy kx-backup-push "$BACKUP_BUCKET" \
  '["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]'
policy kx-backup-prune "$BACKUP_BUCKET" '["s3:GetObject", "s3:DeleteObject"]'
user "$APP_KEY" "$APP_SECRET" kx-app
user "$PUSH_KEY" "$PUSH_SECRET" kx-backup-push
user "$PRUNE_KEY" "$PRUNE_SECRET" kx-backup-prune

echo "$(date -u +%FT%TZ) storage set up: ${APP_BUCKET} (cms/media/ public), ${BACKUP_BUCKET} (versioned," \
  "${NONCURRENT_DAYS} days), keys ${APP_KEY}, ${PUSH_KEY}, ${PRUNE_KEY}"
