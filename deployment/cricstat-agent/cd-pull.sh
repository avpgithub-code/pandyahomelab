#!/bin/sh
# cricstat-agent pull-based deployment (PHL-48), apart from the site's own cd-pull.sh so that nothing
# here can break it. Run by hand as root (or later by a DSM task: a non-zero exit sends the email).
#   sh cd-pull.sh             deploy the newest published image, if it changed
#   sh cd-pull.sh rollback    put back the image that was live before the last deploy
# A new image must pass `selftest` ON THE NAS before it is tagged cricstat-agent:latest, the tag
# docker-compose.yml runs. The image it replaces is kept as cricstat-agent:previous. If the started
# service isn't healthy, the previous image is put back.
# Env: AGENT_IMAGE_TAG (default: main); AGENT_IMAGE (deploy this local image, no pull: for trying the
#      rollback); AGENT_ENV_FILE; DOCKER (default: /usr/local/bin/docker).
set -eu

DOCKER=${DOCKER:-/usr/local/bin/docker}
SVC=cricstat-agent
REMOTE=${AGENT_IMAGE:-ghcr.io/avpgithub-code/$SVC:${AGENT_IMAGE_TAG:-main}}
export AGENT_ENV_FILE="${AGENT_ENV_FILE:-/volume1/llm/agent/agent.env}"
HERE=$(cd "$(dirname "$0")" && pwd)
COMPOSE="$DOCKER compose -f $HERE/docker-compose.yml"
NETWORK=cricstat_cricstat-network
DATA_DB=/volume1/pandya-homelab/cricstat/data/db
HEALTH_URL=http://127.0.0.1:8041/v1/health
TRIES=${AGENT_HEALTH_TRIES:-90}           # 2 s apart: the NAS is slow to start Python's packages
LOG_DIR=${AGENT_LOG_DIR:-/volume1/pandya-homelab/cricstat/logs}
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/agent-cd-$(date -u +%Y%m%d).log"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }
image_id() { $DOCKER image inspect -f '{{.Id}}' "$1" 2>/dev/null; }
short() { echo "$1" | sed 's/^sha256://' | cut -c1-12; }
healthy_now() { curl -fsS --max-time 10 "$HEALTH_URL" 2>/dev/null | grep -q '"status":"ok"'; }

wait_healthy() {
  i=0
  while [ $i -lt "$TRIES" ]; do
    if healthy_now; then return 0; fi
    i=$((i + 1)); sleep 2
  done
  return 1
}

smoke() {  # $1 = image: in a container of its own, with the live data and settings. Asks no question.
  out=$($DOCKER run --rm -u 1026:100 --read-only --tmpfs /tmp --tmpfs /data:mode=1777,uid=1026,gid=100 \
      --cap-drop ALL --security-opt no-new-privileges --memory 768m --network "$NETWORK" \
      --env-file "$AGENT_ENV_FILE" -v "$DATA_DB:/cricstat/data/db:ro" "$1" selftest 2>&1) && return 0
  echo "$out" | tail -8 | sed 's/^/  selftest: /' | tee -a "$LOG"
  return 1
}

restart() {  # recreate the container from cricstat-agent:latest and check it live
  # If compose fails, the old container may still be answering: its health proves nothing then.
  if ! out=$($COMPOSE up -d --no-deps --force-recreate "$SVC" 2>&1); then
    echo "$out" | tail -5 | sed 's/^/  compose: /' | tee -a "$LOG"
    return 1
  fi
  if wait_healthy; then return 0; fi
  $DOCKER logs --tail 20 "$SVC" 2>&1 | sed 's/^/  service: /' | tee -a "$LOG"
  return 1
}

deploy() {
  if [ -z "${AGENT_IMAGE:-}" ] && ! $DOCKER pull -q "$REMOTE" >/dev/null 2>&1; then
    log "FAIL $SVC: cannot pull $REMOTE"; return 1
  fi
  new=$(image_id "$REMOTE") || { log "FAIL $SVC: no image $REMOTE"; return 1; }
  old=$(image_id "$SVC:latest") || old=none
  [ -n "$old" ] || old=none
  if [ "$new" = "$old" ]; then
    if healthy_now; then log "ok $SVC up to date ($(short "$new"))"; return 0; fi
    if restart; then log "ok $SVC up to date ($(short "$new")); was down, restarted"; return 0; fi
    log "FAIL $SVC: up to date but unhealthy after restart"; return 1
  fi
  if ! smoke "$REMOTE"; then
    log "FAIL $SVC: selftest failed for $REMOTE ($(short "$new")); kept $(short "$old")"; return 1
  fi
  if [ "$old" != none ]; then $DOCKER tag "$SVC:latest" "$SVC:previous"; fi
  $DOCKER tag "$REMOTE" "$SVC:latest"
  if ! restart; then
    if [ "$old" != none ]; then
      $DOCKER tag "$SVC:previous" "$SVC:latest"
      if restart; then state="restored $(short "$old")"; else state="RESTORE ALSO FAILED"; fi
    else
      $COMPOSE stop "$SVC" >/dev/null 2>&1 || true
      state="no previous image; stopped"
    fi
    log "FAIL $SVC: $(short "$new") unhealthy after start; rolled back: $state"; return 1
  fi
  log "deployed $SVC $(short "$new") from $REMOTE (previous $(short "$old"))"
}

rollback() {
  previous=$(image_id "$SVC:previous") || { log "FAIL $SVC: no previous image"; return 1; }
  $DOCKER tag "$SVC:previous" "$SVC:latest"
  if ! restart; then log "FAIL $SVC: unhealthy after rollback"; return 1; fi
  log "rolled back $SVC to $(short "$previous")"
}

case "${1:-deploy}" in
  deploy|rollback)
    if [ ! -r "$AGENT_ENV_FILE" ]; then log "FAIL $SVC: cannot read $AGENT_ENV_FILE"; exit 1; fi
    "${1:-deploy}" || exit 1 ;;
  *) echo "usage: $0 [deploy|rollback]" >&2; exit 64 ;;
esac
