#!/bin/bash
# WAN failover for the PS4. The PS4 reaches the broker through the home router; when the home ISP is down (2026-11-27 lost the whole
# session) the laptop still has internet over the phone tether, so this script NATs the PS4 out through the laptop instead.
# Run by te-prep.sh (01:30) before MT5 is started, and safe to run any time: it decides which way round things should be and makes
# that true. Prints exactly one line: WAN_ROUTER (the router has internet, any override removed), WAN_TETHER (failed over to the
# laptop and verified), or WAN_FAIL <why> (neither path works; prep then fails with its own alert).
# The PS4 route is deliberately NOT persisted: a reboot returns it to the router's DHCP default, which is right once the ISP is back.
# TE_WAN_ROUTER_OK=0|1 forces the router probe result (tests only). TE_WAN_APPLY=0 decides but changes nothing (tests only).
. "$(dirname "$0")/lib.sh"
[ -f "${TE_CONFIG:-$HOME/.trading-executor/config.env}" ] && . "${TE_CONFIG:-$HOME/.trading-executor/config.env}"
LAN_IP="${TE_WAN_LAN_IP:-${TE_LAN_IP_1:?set TE_LAN_IP_1 in ~/.trading-executor/config.env}}"      # this laptop on the home LAN
ROUTER="${TE_WAN_ROUTER:-${TE_LAN_GW:?set TE_LAN_GW in ~/.trading-executor/config.env}}"
PROBE="${TE_WAN_PROBE_IP:-1.1.1.1}"
APPLY="${TE_WAN_APPLY:-1}"
ps4() { (DRY_RUN=0; . "$WOLF/lib.sh"; P); }
ps4_sudo() { (DRY_RUN=0; . "$WOLF/lib.sh"; SUDO "$1"); }

# Does the home router still have internet? Probe through it explicitly with a temporary host route, so the answer does not depend on
# which default route is installed right now.
router_ok() {
  [ -n "$TE_WAN_ROUTER_OK" ] && return "$((1 - TE_WAN_ROUTER_OK))"
  ps4 <<EOF | grep -q '^ROUTER_OK$'
sudo -n ip route replace $PROBE/32 via $ROUTER dev mlan0 metric 50 2>/dev/null
ping -c2 -W3 $PROBE >/dev/null 2>&1 && echo ROUTER_OK
sudo -n ip route del $PROBE/32 via $ROUTER dev mlan0 metric 50 2>/dev/null
EOF
}

# Laptop side of the failover: forward and masquerade the home LAN out of whichever interface currently has the default route.
nat_up() {
  local up; up="$(ip route get 1.1.1.1 2>/dev/null | awk '{print $5; exit}')"
  [ -n "$up" ] && [ "$up" != "wlp0s20f3" ] || { echo "no uplink other than the home LAN"; return 1; }
  sudo -n sysctl -qw net.ipv4.ip_forward=1 || return 1
  sudo -n iptables -t nat -C POSTROUTING -s $TE_LAN_NET/24 -o "$up" -j MASQUERADE 2>/dev/null \
    || sudo -n iptables -t nat -A POSTROUTING -s $TE_LAN_NET/24 -o "$up" -j MASQUERADE || return 1
  sudo -n iptables -C FORWARD -i wlp0s20f3 -o "$up" -s $TE_LAN_NET/24 -j ACCEPT 2>/dev/null \
    || sudo -n iptables -I FORWARD 1 -i wlp0s20f3 -o "$up" -s $TE_LAN_NET/24 -j ACCEPT || return 1
  sudo -n iptables -C FORWARD -i "$up" -o wlp0s20f3 -m state --state RELATED,ESTABLISHED -j ACCEPT 2>/dev/null \
    || sudo -n iptables -I FORWARD 2 -i "$up" -o wlp0s20f3 -m state --state RELATED,ESTABLISHED -j ACCEPT || return 1
}

if router_ok; then
  [ "$APPLY" = 1 ] && ps4_sudo "ip route del default via $LAN_IP dev mlan0 metric 100" >/dev/null 2>&1
  echo WAN_ROUTER; exit 0
fi
[ "$APPLY" = 1 ] || { echo WAN_TETHER; exit 0; }
err="$(nat_up 2>&1)" || { echo "WAN_FAIL laptop has no second uplink to share: $err"; exit 1; }
ps4_sudo "ip route replace default via $LAN_IP dev mlan0 metric 100" >/dev/null 2>&1
# the clock drifts while there is no NTP, and the 01:30 preflight fails on an unsynced PS4 clock (2026-11-27)
ps4_sudo "systemctl restart systemd-timesyncd" >/dev/null 2>&1
ps4 <<'EOF' | grep -q '^TETHER_OK$' || { echo "WAN_FAIL route via the laptop installed but the PS4 still cannot reach the internet"; exit 1; }
ping -c2 -W4 8.8.8.8 >/dev/null 2>&1 && getent hosts www.deriv.com >/dev/null 2>&1 && echo TETHER_OK
EOF
alert "home ISP is down; the PS4 is now routed to the internet through the laptop tether (WAN_TETHER). Mobile data is in use until the ISP is back."
echo WAN_TETHER
