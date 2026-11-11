"""OFFLINE CANDIDATE (option B), not imported by any live code. Same as opus_trader.retest_state except the arming bar itself may be the retest.

The arming bar counts when it tapped within tol of the level and closed back through it in the trade direction (rejection candle).
Enter on the very next closed bar, provided that bar neither makes a new extreme beyond `ext` nor closes back through the level.
If the arming bar did not qualify, behaviour is identical to v2 (scan bars strictly after it).
Replay: python3 -I docs/retest_state_v3.py  (self-check on synthetic bars)
"""
import pandas as pd

RETEST_BARS = 12


def retest_state_v3(armed: dict, bars: pd.DataFrame) -> tuple[str, str, float | None]:
    side, lvl, ext, tol, arm = armed["side"], armed["level"], armed["ext"], armed["tol"], pd.Timestamp(armed["bar"])
    after = bars[bars.index > arm]
    if arm in bars.index:
        r0 = bars.loc[arm]
        if side > 0:
            rej0 = r0.low <= lvl + tol and r0.close > lvl and r0.close > r0.open
        else:
            rej0 = r0.high >= lvl - tol and r0.close < lvl and r0.close < r0.open
        if rej0 and len(after):
            r, ts = after.iloc[0], after.index[0]
            if (side > 0 and r.low <= ext) or (side < 0 and r.high >= ext):
                return "cancel", f"{ts:%H:%M} made a new extreme beyond {ext:.3f} after the rejection bar", None
            if (side > 0 and r.close <= lvl) or (side < 0 and r.close >= lvl):
                return "cancel", f"{ts:%H:%M} closed back through {lvl:.3f} after the rejection bar", None
            if len(after) > 1:
                return "cancel", f"{ts:%H:%M} confirmed the rejection bar but it is stale", None
            return "enter", f"{arm:%H:%M} rejected {lvl:.3f}; {ts:%H:%M} held", float(r0.low if side > 0 else r0.high)
    from executor.opus_trader import retest_state          # v2 path for everything else
    return retest_state(armed, bars)


if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    ix = pd.date_range("2026-10-30 09:20", periods=4, freq="5min")
    def mk(rows): return pd.DataFrame(rows, index=ix[:len(rows)], columns=["open", "high", "low", "close"])
    a = dict(bar=ix[1], side=-1, level=157.437, ext=157.46, tol=0.01)
    base = [(157.40, 157.41, 157.38, 157.39), (157.40, 157.45, 157.39, 157.42)]       # arm bar: high 157.45 >= 157.427, close 157.42 < level, red
    assert retest_state_v3(a, mk(base))[0] == "wait"                                  # arm bar alone: nothing after it yet
    assert retest_state_v3(a, mk(base + [(157.42, 157.43, 157.30, 157.31)]))[0] == "enter"
    assert retest_state_v3(a, mk(base + [(157.42, 157.47, 157.30, 157.31)]))[0] == "cancel"        # new extreme
    assert retest_state_v3(a, mk(base + [(157.42, 157.44, 157.30, 157.44)]))[0] == "cancel"        # closed back through
    print("retest_state_v3 self-check OK")
