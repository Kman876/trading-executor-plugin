#!/bin/bash
# Bring the MT5 service on the PS4 up (or restart it with `force`). Refuses while Wolf is up or while a runner is trading.
# Prints MT5_UP | MT5_WOLF_UP | MT5_NOBRIDGE | REFUSED <why> | UNREACHABLE.
. "$(dirname "$0")/lib.sh"
[ -n "$(runner_pids)" ] && [ "${1:-}" = force ] && { echo "REFUSED a runner is active; stop it first (te.py stop) so no position is orphaned"; exit 1; }
(
  DRY_RUN=0; . "$WOLF/lib.sh"
  reachable || { echo UNREACHABLE; exit 2; }
  if [ "${1:-}" = force ]; then
    # never start MT5 while Wolf holds the PS4's RAM
    P <<'REMOTE' | grep -q WOLF_UP && { echo MT5_WOLF_UP; exit 0; }
docker ps --format '{{.Names}}' | grep -qx wolf && echo WOLF_UP
REMOTE
    P <<REMOTE >/dev/null
systemctl --user restart $MT5_UNIT 2>&1
REMOTE
  fi
  mt5_start
)
