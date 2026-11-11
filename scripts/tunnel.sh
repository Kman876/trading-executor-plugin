#!/bin/bash
# SSH tunnel: laptop 127.0.0.1:18812 -> PS4 127.0.0.1:18812 (the bridge has no auth and is never exposed on the network).
# Keeper: ssh exits on any network blip, so it is restarted after a short pause (a runner mid-session reconnects over it).
# One keeper at a time (flock); `--check` just tests that the local end answers. TE_TUNNEL_MAX / TE_TUNNEL_PAUSE exist for tests.
HERE="$(cd "$(dirname "$0")" && pwd)"; . "$HERE/lib.sh"
if [ "${1:-}" = "--check" ]; then (exec 3<>/dev/tcp/127.0.0.1/18812) 2>/dev/null && ok "tunnel up" || { bad "tunnel down"; exit 2; }; exit 0; fi
LOCKDIR="${TE_HOME:-$HOME/.trading-executor}/cron"; mkdir -p "$LOCKDIR"
exec 7>"$LOCKDIR/tunnel.lock"; flock -n 7 || exit 0
n=0
while :; do
  ssh $K -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -L 127.0.0.1:18812:127.0.0.1:18812 "$PS4_USER@$PS4_HOST" \
    2> >(while IFS= read -r l; do printf '%s tunnel ssh: %s\n' "$(date '+%F %T')" "$l" >&2; done)
  rc=$?; n=$((n+1)); printf '%s tunnel: ssh exited rc=%s (restart #%s)\n' "$(date '+%F %T')" "$rc" "$n" >&2
  [ -n "${TE_TUNNEL_MAX:-}" ] && [ "$n" -ge "$TE_TUNNEL_MAX" ] && exit 1
  sleep "${TE_TUNNEL_PAUSE:-3}"
done
