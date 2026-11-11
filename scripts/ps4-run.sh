#!/bin/bash
# Runs on the PS4 under systemd: Xvfb, MT5 terminal, then the mt5linux rpyc server bound to 127.0.0.1 only. Software rendering.
export WINEPREFIX=$HOME/.mt5/prefix WINEARCH=win64 WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=" DISPLAY=:99
export LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe
Xvfb :99 -screen 0 1024x768x16 -nolisten tcp & XV=$!
trap 'kill $XV $TERM_PID 2>/dev/null' EXIT
sleep 2
wine "$WINEPREFIX/drive_c/Program Files/MetaTrader 5/terminal64.exe" /portable & TERM_PID=$!
sleep 45
exec wine "$HOME/.mt5/py/python.exe" -c "import sys; sys.argv=['rpyc_classic','--host','127.0.0.1','-p','18812']; from rpyc.cli.rpyc_classic import ClassicServer; ClassicServer.run()"   # classic rpyc server (what mt5linux generates), localhost only
