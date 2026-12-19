#!/bin/bash
# Shared helpers (same conventions as ~/wolf-plugin/scripts/lib.sh). DRY_RUN=1 prints instead of running on the PS4.
[ -f "${TE_CONFIG:-$HOME/.trading-executor/config.env}" ] && . "${TE_CONFIG:-$HOME/.trading-executor/config.env}"
PS4_HOST=${PS4_HOST:-${TE_TAILNET_IP:?set TE_TAILNET_IP in ~/.trading-executor/config.env}}
PS4_USER=${PS4_USER:-user}
K="-i $HOME/.ssh/ps4_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=10"
PW=$(grep -i -m1 pass "$HOME/.ps4-linux-login" 2>/dev/null | sed 's/.*[: ]//')
FAILS=0
ok(){ printf 'PASS  %s\n' "$*"; }
bad(){ printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS+1)); }
warn(){ printf 'WARN  %s\n' "$*"; }
if [ "${DRY_RUN:-0}" = 1 ]; then
  P(){ echo "[dry-run] would run on PS4:"; sed 's/^/    | /'; }
  SUDO(){ echo "[dry-run] would run on PS4 as root: $1"; }
  reachable(){ return 0; }
else
  P(){ ssh $K "$PS4_USER@$PS4_HOST" 'bash -s'; }
  SUDO(){ printf '%s\n' "$PW" | ssh $K "$PS4_USER@$PS4_HOST" "bash -c \"read -r P; echo \\\$P | sudo -S -p '' $1\""; }
  reachable(){ ssh $K "$PS4_USER@$PS4_HOST" true 2>/dev/null; }
fi
