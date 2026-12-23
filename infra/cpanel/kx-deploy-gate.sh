#!/usr/bin/env bash
# The only thing GitHub Actions can run on the Arifa cPanel server (#361, docs/DEDICATED_SERVER_SETUP.md Part 7).
# The deploy key's line in /home/kx/.ssh/authorized_keys forces this script, whatever command the runner sends:
#   restrict,command="/bin/bash /home/kx/kairox/infra/cpanel/kx-deploy-gate.sh" ssh-ed25519 AAAA... github-deploy
# (restrict: no shell, no port forwarding, no agent, no terminal). The runner's command arrives in
# SSH_ORIGINAL_COMMAND and must be exactly one of:
#   deploy app <ghcr.io/...[:tag]@sha256:<64 hex>>                          (the backend release workflow)
#   deploy web <web|crm-web|cms-web> <ghcr.io/...[:tag]@sha256:<64 hex>>    (each frontend repo's image workflow)
#   status                                                                   (kxs ps)
# Anything else is refused and logged. Every call is logged to ~/logs/deploy.log with the caller's address.
set -euo pipefail

LOG_DIR="$HOME/logs"
LOG="$LOG_DIR/deploy.log"
STACK="$(dirname "$(readlink -f "$0")")/kx-stack.sh"
REF='ghcr\.io/[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._/-]*(:[A-Za-z0-9._-]{1,128})?@sha256:[a-f0-9]{64}'

mkdir -p "$LOG_DIR"
cmd="${SSH_ORIGINAL_COMMAND:-}"
from="${SSH_CLIENT%% *}"
stamp() { date -u +%FT%TZ; }

if [[ "$cmd" =~ ^deploy\ app\ ($REF)$ ]]; then
  args=(deploy app "${BASH_REMATCH[1]}")
elif [[ "$cmd" =~ ^deploy\ web\ (web|crm-web|cms-web)\ ($REF)$ ]]; then
  args=(deploy web "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}")
elif [[ "$cmd" == status ]]; then
  args=(ps)
else
  # %q: a refused command is logged quoted, so it cannot forge a log line
  printf '%s REFUSED from %s: %q\n' "$(stamp)" "${from:-?}" "${cmd:0:400}" >> "$LOG"
  echo "kx-deploy-gate: refused (allowed: deploy app <ref@digest> | deploy web <service> <ref@digest> | status)" >&2
  exit 1
fi

printf '%s START from %s: %s\n' "$(stamp)" "${from:-?}" "${args[*]}" >> "$LOG"
status=0
bash "$STACK" "${args[@]}" 2>&1 | tee -a "$LOG" || status=$?
printf '%s END (exit %s): %s\n' "$(stamp)" "$status" "${args[*]}" >> "$LOG"
exit "$status"
