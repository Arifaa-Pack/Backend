#!/usr/bin/env bash
# Kairox on the Arifa cPanel server (#361, docs/DEDICATED_SERVER_SETUP.md): the stacks of infra/server/stacks run by
# the Linux user kx with rootless Podman and docker-compose, each with its override from infra/cpanel/overrides.
# One command for starting, stopping, logs and deploys, so nobody has to type the long compose lines.
#
#   kxs up                                   start every stack of KX_STACKS in order, each ready before the next
#   kxs stop                                 stop them in reverse order (Postgres gets its 120 s)
#   kxs ps                                   every container of every stack, with its health
#   kxs logs <stack> [service]               follow a stack's log (the last 200 lines first)
#   kxs dc <stack> <compose arguments>       any docker-compose command on one stack, e.g.
#                                            kxs dc app exec api kx platform show
#   kxs deploy app <image[:tag]@sha256:…>    new app image: pull it, run migrate, recreate api / workers / beat
#   kxs deploy web <web|crm-web|cms-web> <image[:tag]@sha256:…>   new image for one screen
#   kxs images                               the image each running container uses
#   kxs peers                                the addresses connected to the api's port now (step C7)
#
# Settings, all in ~/secrets (mode 0700, never in Git; examples in infra/cpanel/env/):
#   stacks.conf    which stacks and services run (KX_STACKS, KX_APP_SERVICES, KX_WEB_SERVICES, KX_AI_SERVICES)
#   compose.env    the values the compose files fill in (passwords, image references, paths)
#   mail.env       the mail stack only (KX_STALWART_RECOVERY_ADMIN, first set-up only)
# Every deploy is written to ~/secrets/deploy-history.log (old -> new image). The way back is
# `kxs deploy app <the previous reference>`, but not after every update: when it brought database changes, first
# read "The way back" in docs/DEDICATED_SERVER_SETUP.md Part 7 (a copy of the databases made BEFORE the update).
set -euo pipefail

REPO="${KX_REPO:-$HOME/kairox}"
STACKS_DIR="$REPO/infra/server/stacks"
OVR="$REPO/infra/cpanel/overrides"
SEC="${KX_SECRETS:-$HOME/secrets}"
SIGNOZ_DIR="${KX_SIGNOZ_DIR:-$HOME/signoz}"   # the clone of SigNoz v0.129.0 (stack "signoz", Part 9)
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DOCKER_HOST="${DOCKER_HOST:-unix://${XDG_RUNTIME_DIR}/podman/podman.sock}"
# the GHCR login (podman login ghcr.io --authfile …): in ~/.config, because /run/user is emptied at every reboot
AUTHFILE="${REGISTRY_AUTH_FILE:-$HOME/.config/containers/auth.json}"

die() { echo "kxs: $*" >&2; exit 1; }

[[ -f "$SEC/stacks.conf" ]] || die "missing $SEC/stacks.conf (example: infra/cpanel/env/stacks.conf.example)"
# shellcheck source=/dev/null
source "$SEC/stacks.conf"
: "${KX_STACKS:?set KX_STACKS in $SEC/stacks.conf}"
KX_APP_SERVICES="${KX_APP_SERVICES:-api worker worker-ai beat}"
KX_WEB_SERVICES="${KX_WEB_SERVICES:-crm-web cms-web}"
KX_AI_SERVICES="${KX_AI_SERVICES:-embeddings}"
# only these images can be deployed: <prefix>/app, /website, /crm, /cms (a leaked deploy key runs nothing else)
KX_IMAGE_PREFIX="${KX_IMAGE_PREFIX:-ghcr.io/arifaa-pack}"

# A deployable image: ghcr.io/<owner>/<name>, an optional tag, and the digest (the server runs one exact image).
REF_RE='^(ghcr\.io/[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._/-]*)(:[A-Za-z0-9._-]{1,128})?@(sha256:[a-f0-9]{64})$'

dc() {
  local s=$1; shift
  if [[ "$s" == signoz ]]; then
    # SigNoz's own compose of v0.129.0 (a clone at KX_SIGNOZ_DIR) with our cPanel changes (infra/cpanel/signoz/)
    local up="$SIGNOZ_DIR/deploy/docker/docker-compose.yaml"
    [[ -f "$up" ]] || die "missing $up (git clone --depth 1 --branch v0.129.0 https://github.com/SigNoz/signoz.git $SIGNOZ_DIR)"
    docker-compose -p signoz --env-file "$SEC/compose.env" -f "$up" -f "$REPO/infra/cpanel/signoz/compose.signoz.cpanel.yml" "$@"
    return
  fi
  [[ -f "$STACKS_DIR/compose.$s.yml" && -f "$OVR/compose.$s.cpanel.yml" ]] \
    || die "no stack '$s' for this server (needs compose.$s.yml and overrides/compose.$s.cpanel.yml)"
  local envs=(--env-file "$SEC/compose.env")
  if [[ "$s" == mail ]]; then envs+=(--env-file "$SEC/mail.env"); fi
  docker-compose "${envs[@]}" -f "$STACKS_DIR/compose.$s.yml" -f "$OVR/compose.$s.cpanel.yml" "$@"
}

# the services of a stack that run on this server; empty = every service of the stack
services_of() {
  case "$1" in
    app) echo "$KX_APP_SERVICES" ;;
    web) echo "$KX_WEB_SERVICES" ;;
    ai) echo "$KX_AI_SERVICES" ;;
    *) echo "" ;;
  esac
}

wait_http() {  # wait_http <url> <seconds>: true once the url answers without an error
  local url=$1 tries=$(( $2 / 5 )) i
  for (( i = 0; i < tries; i++ )); do
    if curl -fsS -m 5 -o /dev/null "$url"; then return 0; fi
    sleep 5
  done
  return 1
}

up() {
  local s svcs
  for s in $KX_STACKS; do
    read -r -a svcs <<< "$(services_of "$s")"
    echo "== $s ${svcs[*]:-}"
    if [[ "$s" == app ]]; then
      # migrate is a one-off that exits 0: compose starts it first (depends_on) and the services after it
      dc app up -d "${svcs[@]}"
      wait_http "http://127.0.0.1:8000/healthz" 600 || die "the api did not answer /healthz within 10 minutes"
    elif [[ "$s" == signoz ]]; then
      # two one-off containers (init-clickhouse, the schema migrator) exit 0 by design, so no --wait here
      dc signoz up -d
      wait_http "http://127.0.0.1:3301/api/v1/health" 900 || die "SigNoz did not answer within 15 minutes"
    else
      dc "$s" up -d --wait --wait-timeout 900 "${svcs[@]}"
    fi
  done
}

stop() {
  local s order=()
  for s in $KX_STACKS; do order=("$s" "${order[@]}"); done
  for s in "${order[@]}"; do echo "== $s"; dc "$s" stop; done
}

ps_all() { local s; for s in $KX_STACKS; do echo "== $s"; dc "$s" ps; done; }

# The addresses connected to (or just finished with) the api's port 8000, read from the api container's own TCP
# table: after a request through Apache, the one that is not 127.0.0.1 (the container's health check) is the peer
# uvicorn sees for Apache, i.e. KX_APP_FORWARDED_ALLOW_IPS (step C7). The app's request log has no address.
peers() {
  dc app exec -T api python -c '
import socket, struct
for line in open("/proc/net/tcp").readlines()[1:]:
    f = line.split()
    if f[1].endswith(":1F40") and f[3] in ("01", "06"):
        print(socket.inet_ntoa(struct.pack("<I", int(f[2].split(":")[0], 16))))
' | sort | uniq -c
}

# set_image VAR REF: write VAR=REF in compose.env (keeps the previous file as compose.env.bak) and log old -> new
set_image() {
  local var=$1 ref=$2 tag=$3 file="$SEC/compose.env" old
  old="$(grep -E "^${var}=" "$file" | tail -1 | cut -d= -f2- || true)"
  cp -p "$file" "$file.bak"
  if grep -qE "^${var}=" "$file"; then
    sed -i "s|^${var}=.*|${var}=${ref}|" "$file"
  else
    printf '%s=%s\n' "$var" "$ref" >> "$file"
  fi
  printf '%s %s %s -> %s (%s)\n' "$(date -u +%FT%TZ)" "$var" "${old:-none}" "$ref" "${tag:-no tag}" \
    >> "$SEC/deploy-history.log"
}

# pull <REF>: before anything is stopped, so a wrong reference or a refused login changes nothing
pull() {
  local auth=()
  [[ -f "$AUTHFILE" ]] && auth=(--authfile "$AUTHFILE")
  podman pull "${auth[@]}" "$1" >/dev/null || die "could not pull $1 (GHCR login: podman login ghcr.io --authfile $AUTHFILE)"
}

deploy() {
  local what=${1:-} svc ref var image port url
  case "$what" in
    app) ref=${2:-}; var=KX_APP_IMAGE; image=app; url="http://127.0.0.1:8000/healthz" ;;
    web)
      svc=${2:-}; ref=${3:-}
      case "$svc" in
        web) var=KX_WEB_IMAGE; image=website; port=3000 ;;
        crm-web) var=KX_CRM_WEB_IMAGE; image=crm; port=3001 ;;
        cms-web) var=KX_CMS_WEB_IMAGE; image=cms; port=3002 ;;
        *) die "usage: kxs deploy web <web|crm-web|cms-web> <image@digest>" ;;
      esac
      url="http://127.0.0.1:${port}/" ;;
    *) die "usage: kxs deploy app <image@digest> | kxs deploy web <service> <image@digest>" ;;
  esac
  [[ "$ref" =~ $REF_RE ]] || die "not an image reference with a digest: '${ref}'"
  # Podman refuses <name>:<tag>@<digest>: run <name>@<digest>, keep the tag in the history
  local name="${BASH_REMATCH[1]}" tag="${BASH_REMATCH[2]#:}" digest="${BASH_REMATCH[3]}"
  local pinned="${name}@${digest}"
  [[ "$name" == "${KX_IMAGE_PREFIX}/${image}" ]] || die "'${name}' is not ${KX_IMAGE_PREFIX}/${image}"

  exec 9>"$HOME/.kx-deploy.lock"
  flock -n 9 || die "another deploy is running"

  pull "$pinned"
  set_image "$var" "$pinned" "$tag"
  if [[ "$what" == web && " ${KX_WEB_SERVICES} " != *" ${svc} "* ]]; then
    # e.g. the website before Arifa approves the move of arifa.parts: keep the image ready, start nothing
    echo "recorded ${pinned} for ${svc}; not started (${svc} is not in KX_WEB_SERVICES, $SEC/stacks.conf)"
    return 0
  fi
  if [[ "$what" == app ]]; then
    local svcs
    read -r -a svcs <<< "$KX_APP_SERVICES"
    dc app up -d "${svcs[@]}"   # migrate first (depends_on), then api, workers and beat on the new image
  else
    dc web up -d --no-deps "$svc"
  fi
  if wait_http "$url" 300; then
    echo "deployed ${pinned} (${tag:-no tag}): ${url} answers"
  else
    die "deployed ${pinned}, but ${url} does not answer after 5 minutes; the way back: docs/DEDICATED_SERVER_SETUP.md Part 7 (the previous reference is in $SEC/deploy-history.log)"
  fi
}

case "${1:-}" in
  up) up ;;
  stop) stop ;;
  ps) ps_all ;;
  logs) shift; [[ $# -ge 1 ]] || die "usage: kxs logs <stack> [service]"; s=$1; shift; dc "$s" logs --tail 200 -f "$@" ;;
  dc) shift; [[ $# -ge 2 ]] || die "usage: kxs dc <stack> <compose arguments>"; dc "$@" ;;
  deploy) shift; deploy "$@" ;;
  images) podman ps --format '{{.Names}}  {{.Image}}  {{.Status}}' ;;
  peers) peers ;;
  *) sed -n '6,15p' "$0"; exit 2 ;;
esac
