#!/bin/bash
# PS4 reachability heartbeat. Read-only. Cron every 5 min: Sun-Thu 22:00-23:55 and Mon-Fri 00:00-07:55 local, i.e. from the evening before
# a trading day through the London window, so an outage is seen hours before the 02:00 session and its layer is recorded.
# Every run appends ONE timestamped line to $CRON_DIR/heartbeat.log:
#   tsping=<ms|FAIL>   tailscale ping to the PS4 (is the overlay network up?)
#   tcp22=<ms|FAIL>    raw TCP connect to port 22 (is sshd listening and reachable?)
#   ssh=<s|FAIL>       a full ssh login + one remote command (the thing every cron job needs)
#   up= load= memavail_mb= mt5= wolf=   remote state when ssh works (uptime, load, free RAM, te-mt5 unit, Wolf containers running)
# After 3 failed checks in a row (15 min) ONE alert goes out (and so a push), naming the layer that is down; when ssh answers again ONE
# "reachable again" alert follows. 2026-10-27 showed the cause of the 02:50-03:15 timeouts is unknown (the PS4 had not rebooted and logged no SSD/kernel errors),
# so this file is the evidence for that question. TE_HB_PROBE=<executable> replaces the real probe (tests only).
. "$(dirname "$0")/lib.sh"
[ -f "${TE_CONFIG:-$HOME/.trading-executor/config.env}" ] && . "${TE_CONFIG:-$HOME/.trading-executor/config.env}"
expired && exit 0
sleep "${TE_HB_DELAY:-20}"            # cron fires on the 5-minute boundary where the runner steps/orders (:03): probe the PS4 20 s later, never beside an order
HB="$CRON_DIR/heartbeat.log"; FAILS="$CRON_DIR/heartbeat.fails"; FLAG="$CRON_DIR/heartbeat.down-since"
HOST="${PS4_HOST:-${TE_TAILNET_IP:?set TE_TAILNET_IP in ~/.trading-executor/config.env}}"

remote_info() (
  DRY_RUN=0; . "$WOLF/lib.sh"
  P <<'REMOTE'
printf 'up=%s load=%s memavail_mb=%s mt5=%s wolf=%s\n' "$(uptime -p | sed 's/^up //; s/ //g')" "$(cut -d' ' -f1 /proc/loadavg)" "$(awk '/MemAvailable/{printf "%d",$2/1024}' /proc/meminfo)" "$(s=$(systemctl --user is-active te-mt5 2>/dev/null); echo "${s:-unknown}")" "$(docker ps --format '{{.Names}}' 2>/dev/null | grep -cE '^(wolf|tvbox|Wolf|sysbox)')"
REMOTE
)

ms_since() { awk -v a="$1" -v b="$(date +%s.%N)" 'BEGIN{printf "%dms", (b-a)*1000}'; }

# probe: prints the log fragment; exit 0 when the full ssh round trip worked, 1 when it did not
probe() {
  local ts tc t0 info rc layer
  ts="$(timeout 8 tailscale ping --c 1 --timeout 5s "$HOST" 2>&1 | sed -n 's/^pong from .* in \([0-9.]*[a-z]*\)$/\1/p' | head -1)"; : "${ts:=FAIL}"
  t0=$(date +%s.%N)
  if timeout 6 bash -c "exec 3<>/dev/tcp/$HOST/${TE_HB_PORT:-22}" 2>/dev/null; then tc="$(ms_since "$t0")"; else tc=FAIL; fi
  t0=$(date +%s.%N)
  info="$(timeout 40 bash -c "$(declare -f remote_info); WOLF='$WOLF'; remote_info" 2>/dev/null)"; rc=$?
  if [ $rc -eq 0 ] && [ -n "$info" ]; then
    echo "tsping=$ts tcp22=$tc ssh=$(ms_since "$t0") $info"; return 0
  fi
  if [ "$ts" = FAIL ] && [ "$tc" = FAIL ]; then layer="tailscale-or-network"
  elif [ "$tc" = FAIL ]; then layer="port22-unreachable"
  else layer="sshd-or-PS4-overloaded"; fi
  echo "tsping=$ts tcp22=$tc ssh=FAIL layer=$layer"; return 1
}

if [ -n "${TE_HB_PROBE:-}" ]; then frag="$("$TE_HB_PROBE")"; rc=$?; else frag="$(probe)"; rc=$?; fi
printf '%s hb %s\n' "$(date '+%F %T')" "$frag" >> "$HB"
n=$(cat "$FAILS" 2>/dev/null || echo 0)
# "consecutive" means consecutive runs: after the overnight/weekend gap in the schedule a stale count must not turn the first failure into "3 in a row"
[ -e "$FAILS" ] && [ -n "$(find "$FAILS" -mmin +12 2>/dev/null)" ] && n=0
if [ $rc -eq 0 ]; then
  if [ -e "$FLAG" ]; then
    alert "PS4 is reachable over ssh again (down since $(cat "$FLAG"), $n checks failed; see heartbeat.log)"
    rm -f "$FLAG"
  fi
  echo 0 > "$FAILS"
else
  n=$((n+1)); echo "$n" > "$FAILS"
  if [ "$n" -ge 3 ] && [ ! -e "$FLAG" ]; then
    date '+%F %T' > "$FLAG"
    alert "PS4 has not answered ssh for $n checks in a row (${n}x5 min): $(printf '%s' "$frag" | sed -n 's/.*\(layer=[^ ]*\).*/\1/p'). The 2026-10-27 outage was not an SSD drop (no reboot, no kernel errors), so check the network path and the PS4 power/load first; heartbeat.log has the detail"
  fi
fi
exit 0
