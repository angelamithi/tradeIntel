#!/bin/sh
# Prints the configuration of one Redis: config.sh state|cache | redis-server -
# Each user may touch only its own keys, and nobody without a password gets in. Passwords come from the
# environment, so they are not in the process list. Used by compose.yaml and scripts/local-services.sh.
set -eu
echo "user default off"
# For the metrics exporter and the health check. It sees counters and no key. CONFIG is left out on purpose.
echo "user ti_monitor on >${REDIS_MONITOR_PASSWORD:?} resetkeys resetchannels -@all +ping +info +auth +hello +client|setname"
base="resetchannels -@all +ping +auth +hello +select +client|setname +get +set +del"
case "$1" in
  state)
    # Sessions, limits on attempts, and the switch that rests the AI provider after failures
    echo "user ti_app on >${REDIS_STATE_PASSWORD:?} resetkeys ~session:* ~rate:* ~throttle:* ~mfa-challenge:* ~ai:* $base +incr +incrby +decr +decrby +expire +multi +exec"
    # The queue of the workers. The API does not know this password.
    echo "user ti_queue on >${REDIS_QUEUE_PASSWORD:?} resetkeys ~celery:* resetchannels +@all -@admin -@dangerous +info"
    # Full means: nobody can sign in. An alert warns before. Nothing is ever dropped silently.
    printf 'appendonly yes\nmaxmemory %s\nmaxmemory-policy noeviction\n' "${REDIS_STATE_MEMORY:-256mb}"
    ;;
  cache)
    echo "user ti_app on >${REDIS_CACHE_PASSWORD:?} resetkeys ~tenant:* $base"
    printf 'save ""\nmaxmemory 128mb\nmaxmemory-policy allkeys-lru\n'
    ;;
  *) echo "usage: $0 state|cache" >&2; exit 2 ;;
esac
# Only for tests, which empty their database. Never set on a server.
if [ -n "${REDIS_ADMIN_PASSWORD:-}" ]; then echo "user ti_admin on >$REDIS_ADMIN_PASSWORD ~* &* +@all"; fi
