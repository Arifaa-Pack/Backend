# shellcheck shell=bash disable=SC2034  # BUCKET / PRUNE_REMOTE are read by the scripts that source this file
# Where the volume backups go (#360, 23 Dec), sourced by volumes-backup.sh and volumes-restore-test.sh (and by hand
# for a restore, runbooks/restore.md). Sets BUCKET, REMOTE and PRUNE_REMOTE.
#
# v1: the server's own MinIO (compose.storage.yml). The two rclone remotes are defined here from the environment
# (backup.env), so no key sits in rclone.conf:
#   kxs3       the push key: writes and reads, never deletes (storage/setup.sh)
#   kxs3prune  the delete key: only for removing copies older than KEEP_DAYS (set when KX_BACKUP_PRUNE_KEY_ID is)
# Cloudflare R2 (D45), back before v2: set KX_BACKUP_REMOTE=r2 (and KX_BACKUP_PRUNE_REMOTE=<the delete-token remote>)
# with those remotes in /root/.config/rclone/rclone.conf, and KX_BACKUP_BUCKET to the R2 backup bucket.

BUCKET="${KX_BACKUP_BUCKET:-${R2_BUCKET:-kx-backups}}"
REMOTE="${KX_BACKUP_REMOTE:-kxs3}"

if [[ "$REMOTE" == "kxs3" ]]; then
  export RCLONE_CONFIG_KXS3_TYPE=s3
  export RCLONE_CONFIG_KXS3_PROVIDER=Minio
  export RCLONE_CONFIG_KXS3_ENDPOINT="${KX_BACKUP_S3_ENDPOINT:-http://127.0.0.1:9000}"
  export RCLONE_CONFIG_KXS3_ACCESS_KEY_ID="${KX_BACKUP_PUSH_KEY_ID:?set KX_BACKUP_PUSH_KEY_ID (storage/setup.sh)}"
  export RCLONE_CONFIG_KXS3_SECRET_ACCESS_KEY="${KX_BACKUP_PUSH_SECRET:?set KX_BACKUP_PUSH_SECRET}"
  if [[ -n "${KX_BACKUP_PRUNE_KEY_ID:-}" ]]; then
    export RCLONE_CONFIG_KXS3PRUNE_TYPE=s3
    export RCLONE_CONFIG_KXS3PRUNE_PROVIDER=Minio
    export RCLONE_CONFIG_KXS3PRUNE_ENDPOINT="$RCLONE_CONFIG_KXS3_ENDPOINT"
    export RCLONE_CONFIG_KXS3PRUNE_ACCESS_KEY_ID="$KX_BACKUP_PRUNE_KEY_ID"
    export RCLONE_CONFIG_KXS3PRUNE_SECRET_ACCESS_KEY="${KX_BACKUP_PRUNE_SECRET:?set KX_BACKUP_PRUNE_SECRET}"
  fi
fi

# the push key cannot delete: without a delete key the nightly prune fails loudly instead of keeping copies for ever
if [[ "$REMOTE" == "kxs3" && -n "${KX_BACKUP_PRUNE_KEY_ID:-}" ]]; then
  PRUNE_REMOTE="${KX_BACKUP_PRUNE_REMOTE:-kxs3prune}"
else
  PRUNE_REMOTE="${KX_BACKUP_PRUNE_REMOTE:-$REMOTE}"
fi
