#!/bin/bash
# Installs Wine + Xvfb + Windows Python (MetaTrader5 + mt5linux) + the MT5 terminal on the PS4 and a systemd user service
# that runs them headless with the rpyc bridge on 127.0.0.1:18812 (PS4 localhost only; reach it via scripts/tunnel.sh).
#   bash setup-ps4.sh                         install the stack, skip the MT5 terminal
#   MT5_INSTALLER=/path/mt5setup.exe bash setup-ps4.sh    also run the broker's installer (file on THIS machine)
#   DRY_RUN=1 bash setup-ps4.sh               print what would run
# Never passes /dev/dri (PS4 GPU hangs); Wine runs software-only on Xvfb. No credentials are written to the PS4.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; . "$HERE/lib.sh"
reachable || { bad "PS4 unreachable ($PS4_HOST)"; exit 2; }
PYV=3.11.9
if [ -n "${MT5_INSTALLER:-}" ] && [ "${DRY_RUN:-0}" != 1 ]; then
  [ -f "$MT5_INSTALLER" ] || { bad "MT5_INSTALLER not found: $MT5_INSTALLER"; exit 1; }
  scp $K "$MT5_INSTALLER" "$PS4_USER@$PS4_HOST:/tmp/mt5setup.exe" >/dev/null && ok "installer copied to PS4 /tmp"
fi
scp_run(){ [ "${DRY_RUN:-0}" = 1 ] && { echo "[dry-run] would copy $1 to PS4 $2"; return; }; scp $K "$1" "$PS4_USER@$PS4_HOST:$2" >/dev/null; }
scp_run "$HERE/ps4-run.sh" /tmp/te-ps4-run.sh

SUDO "true" >/dev/null 2>&1 || { bad "sudo on the PS4 failed (password in ~/.ps4-linux-login?)"; exit 11; }
if ! P <<'CHK' | grep -q NEED_PACMAN
command -v wine >/dev/null && command -v Xvfb >/dev/null && echo HAVE || echo NEED_PACMAN
CHK
then ok "wine and Xvfb already installed"; else
  echo "== pacman: wine xorg-server-xvfb (3 new packages, nothing upgraded)"
  SUDO "pacman -S --needed --noconfirm wine xorg-server-xvfb" || { bad "pacman failed"; exit 11; }
fi
SUDO "loginctl enable-linger $PS4_USER" >/dev/null 2>&1
P <<REMOTE
set -u
echo "== guards"
AVAIL=\$(awk '/MemAvailable/{print int(\$2/1024)}' /proc/meminfo); echo "mem_avail_mb=\$AVAIL"
[ "\$AVAIL" -ge 1200 ] || { echo "FAIL  only \${AVAIL} MB RAM available (need 1200); stop Wolf first (wolf-down)"; exit 10; }
docker ps --format '{{.Names}}' 2>/dev/null | grep -qx wolf && echo "WARN  Wolf is up; MT5 + Wine will compete for RAM/CPU with it"
FREE=\$(df -BG --output=avail / | tail -1 | tr -dc 0-9); [ "\$FREE" -ge 8 ] || { echo "FAIL  disk free \${FREE}G < 8G"; exit 10; }
echo "== packages"
command -v wine >/dev/null && command -v Xvfb >/dev/null && echo "wine and Xvfb already installed" || echo "NEED_PACMAN"
echo "== prefix"
export WINEPREFIX=\$HOME/.mt5/prefix WINEARCH=win64 WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml="
mkdir -p \$HOME/.mt5 && cd \$HOME/.mt5
[ -d \$WINEPREFIX ] || xvfb-run -a wineboot -i || exit 12
echo "== windows python $PYV"
PYDIR=\$HOME/.mt5/py; mkdir -p \$PYDIR
if [ ! -f \$PYDIR/python.exe ]; then
  curl -fsSL -o /tmp/pyembed.zip https://www.python.org/ftp/python/$PYV/python-$PYV-embed-amd64.zip || exit 13
  (cd \$PYDIR && python3 -c "import zipfile;zipfile.ZipFile('/tmp/pyembed.zip').extractall('.')")
  sed -i 's/^#import site/import site/' \$PYDIR/python*._pth
  curl -fsSL -o \$PYDIR/get-pip.py https://bootstrap.pypa.io/get-pip.py || exit 13
  xvfb-run -a wine \$PYDIR/python.exe \$PYDIR/get-pip.py || exit 13
fi
# mt5linux 0.1.9 pins ancient deps (cffi 1.15.0 has no py3.11 wheel and cannot build under Wine), so install it WITHOUT deps
xvfb-run -a wine \$PYDIR/python.exe -m pip install --no-warn-script-location "MetaTrader5" "rpyc<6" numpy || exit 13
xvfb-run -a wine \$PYDIR/python.exe -m pip install --no-warn-script-location --no-deps "mt5linux==0.1.9" || exit 13
echo "== terminal"
if [ -f /tmp/mt5setup.exe ] && [ ! -f "\$WINEPREFIX/drive_c/Program Files/MetaTrader 5/terminal64.exe" ]; then
  xvfb-run -a wine /tmp/mt5setup.exe /auto; sleep 60
fi
[ -f "\$WINEPREFIX/drive_c/Program Files/MetaTrader 5/terminal64.exe" ] && echo "terminal installed" || echo "WARN  MT5 terminal not installed yet (re-run with MT5_INSTALLER=...)"
echo "== service"
install -m755 /tmp/te-ps4-run.sh \$HOME/.mt5/run.sh
mkdir -p \$HOME/.config/systemd/user
cat > \$HOME/.config/systemd/user/te-mt5.service <<UNIT
[Unit]
Description=MT5 under Wine + mt5linux bridge (trading-executor, demo only)
[Service]
ExecStart=%h/.mt5/run.sh
Restart=on-failure
RestartSec=20
MemoryMax=1500M
Environment=WINEPREFIX=%h/.mt5/prefix
TimeoutStopSec=20
ExecStop=-/usr/bin/wineserver -k
KillSignal=SIGKILL
SuccessExitStatus=SIGKILL SIGTERM
[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
echo "installed; start with: systemctl --user start te-mt5   (after the terminal is installed)"
REMOTE
rc=$?
[ "$rc" = 0 ] && ok "PS4 stack step finished" || bad "PS4 step failed with exit $rc (10 guards, 11 pacman, 12 wineboot, 13 python)"
exit $rc
