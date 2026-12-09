#!/bin/bash
# Refreshes the Dukascopy BID bar cache the mechanical baseline replays against (executor/baseline.py -> intraday.load_5m).
# WHY THIS EXISTS: nothing refreshed that cache. baseline.advantage() was wired into the 17:30 report on 2026-12-02 and
# answered "uncomputable" every single day, so 9 days of per-day opus-vs-baseline comparisons sat undownloadable while the
# report told the user a score could not be anchored. One missing cron, not a missing measurement.
# LAG: Dukascopy 404s the CURRENT day (verified 2026-12-04 23:05 UTC); a day lands the following day. So this walks back
# TE_BARS_DAYS days and re-tries every gap, and the report must score D-1, never D (see te-learncheck.sh base_line).
# Cron: 09:00 local weekdays, after te-close/te-shadow, before the next session.
. "$(dirname "$0")/lib.sh"
expired && exit 0
exec 8>"$CRON_DIR/bars.lock"; flock -n 8 || exit 0
L="$CRON_DIR/bars-$TODAY.log"
{
log "== te-bars: refreshing Dukascopy cache (last ${TE_BARS_DAYS:-10} days)"
timeout "${TE_BARS_SECS:-900}" "$PY" -c '
import sys, datetime as dt
sys.path.insert(0, sys.argv[1])
import dukas, intraday
# the pair the baseline actually replays: one source of truth, not a second hardcoded "USDJPY"
sys.path.insert(0, sys.argv[2])
import importlib.util
spec = importlib.util.spec_from_file_location("lh", sys.argv[2] + "/scripts/label-history.py")
lh = importlib.util.module_from_spec(spec); spec.loader.exec_module(lh)
pair = lh.STRATEGY["pair"]
back = int(sys.argv[3])
today = dt.date.today()
days = [today - dt.timedelta(days=i) for i in range(1, back + 1)]
jobs = [(pair, d, "BID") for d in days if d.weekday() < 5]
missing = [j for j in jobs if not dukas._path(*j).exists()]
print("pair %s: %d weekday(s) in window, %d missing" % (pair, len(jobs), len(missing)), flush=True)
if missing:
    dukas.download(missing)
still = [j for j in jobs if not dukas._path(*j).exists()]
bars, src = intraday.load_5m(pair)
print("cache now ends %s (source %s); %d day(s) still unpublished: %s"
      % (bars.index[-1], src, len(still), ", ".join(str(d) for _, d, _ in still) or "none"), flush=True)
' "$HOME/trading-researcher" "$PLUG" "${TE_BARS_DAYS:-10}"
log "exit $?"
} >> "$L" 2>&1
exit 0
