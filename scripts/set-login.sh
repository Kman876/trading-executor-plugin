#!/bin/bash
# Prompts for the MT5 demo account and writes ~/.trading-executor-login (mode 0600). The password is read silently.
# Works over any plain SSH shell on the laptop:  bash ~/trading-executor-plugin/scripts/set-login.sh
set -eu
F="$HOME/.trading-executor-login"
read -rp "MT5 server name exactly as shown (e.g. MetaQuotes-Demo): " S
read -rp "Account number (login): " L
read -rsp "Password (typing is hidden): " P; echo
read -rp "USDJPY symbol at this broker [USDJPY]: " Y; Y=${Y:-USDJPY}
[ -n "$S" ] && [ -n "$L" ] && [ -n "$P" ] || { echo "server, login and password are all required"; exit 1; }
echo "password captured: ${#P} characters (first char '${P:0:1}', last char '${P: -1}')"
[ "$P" != "$L" ] || { echo "STOP: the password you typed is the same as the account number. Run again and type the MT5 password."; exit 1; }
umask 077
cat > "$F" <<EOT
# trading-executor demo login. Keep mode 0600.
server: $S
login: $L
password: $P
allowed_servers: $S
symbol: $Y
bridge_host: 127.0.0.1
bridge_port: 18812
EOT
chmod 600 "$F"
echo "written: $F ($(stat -c %a "$F")); password not shown. Next: te.py status"
