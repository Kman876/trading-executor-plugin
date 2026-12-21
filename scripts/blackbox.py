#!/usr/bin/env python3
"""Black box for one trading morning. Read-only: records, flags, writes a diagnosis; never restarts or edits anything.

  blackbox.py watch   sample every TICK s until END (local HHMM), append JSONL to $TE_HOME/blackbox/<day>.jsonl,
                      append a line to FLAGS-<day>.txt when something looks wrong (one per key per 15 min)
  blackbox.py report  write REPORT-<day>.md from the day's JSONL (also runs at the end of watch)

Started by cron/te-session.sh before MT5 comes up, so a bridge that never starts is on record.
"""
import datetime as dt, json, os, re, shutil, socket, subprocess, sys, time
from pathlib import Path

HOME = Path(os.environ.get("TE_HOME", Path.home() / ".trading-executor"))
BB = HOME / "blackbox"
CRON = HOME / "cron"
WOLF = os.environ.get("WOLF_PLUGIN", str(Path.home() / "wolf-plugin/scripts"))
PLUG = Path(os.environ.get("TE_PLUGIN", Path.home() / "trading-executor-plugin"))
PY = os.environ.get("PY", str(Path.home() / "trading-researcher/.venv/bin/python"))
TICK = int(os.environ.get("TE_BB_TICK", 10))
PS4_EVERY = int(os.environ.get("TE_BB_PS4_EVERY", 30))
END = os.environ.get("TE_BB_END", "0830")
BRIDGE = ("127.0.0.1", int(os.environ.get("TE_BB_PORT", 18812)))
RUN_PAT = r"bin/python[0-9.]* [^ ]*scripts/te\.py run"
LATE_FLAG_S = 45          # runner steps fire :03 past each 5-min bar; later than this = something is slow
FLAG_REPEAT_S = 900

REMOTE = r"""
printf 'load=%s memavail_mb=%s mt5=%s wine=%s mt5err=%s\n' "$(cut -d' ' -f1 /proc/loadavg)" \
 "$(awk '/MemAvailable/{printf "%d",$2/1024}' /proc/meminfo)" "$(systemctl --user is-active te-mt5 2>/dev/null | head -1)" \
 "$(pgrep -fc 'terminal64|wineserver')" "$(journalctl --user -u te-mt5 --since '1 min ago' -p err -q 2>/dev/null | wc -l)"
echo TOP; ps -eo pcpu,rss,comm --sort=-pcpu | sed -n 2,4p
"""


def now():
    return dt.datetime.now()


def hhmm():
    return int(now().strftime("%H%M"))


def sh(cmd, timeout=30, stdin=None):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, input=stdin)
        return r.returncode, r.stdout.strip()
    except subprocess.TimeoutExpired:
        return 124, ""


def ps4_probe():
    t0 = time.time()
    rc, out = sh(f'bash -c \'DRY_RUN=0; . "{WOLF}/lib.sh"; P\'', timeout=40, stdin=REMOTE)
    ms = int((time.time() - t0) * 1000)
    if rc != 0 or "load=" not in out:
        return {"ssh": "FAIL", "ssh_ms": ms}
    head, _, top = out.partition("TOP")
    d = {"ssh": "ok", "ssh_ms": ms, "top": " | ".join(top.split("\n")[1:4])}
    for kv in head.split():
        k, _, v = kv.partition("=")
        d["ps4_" + k] = v
    return d


def bridge_probe():
    t0 = time.time()
    try:
        c = socket.create_connection(BRIDGE, timeout=3)
        c.settimeout(0.5)
        try:
            if c.recv(1) == b"":      # the tunnel accepts, then drops at once when nothing listens on the PS4 end
                return {"bridge": "FAIL"}
        except socket.timeout:
            pass
        finally:
            c.close()
        return {"bridge": "ok", "bridge_ms": int((time.time() - t0) * 1000)}
    except OSError:
        return {"bridge": "FAIL"}


def te_status():
    t0 = time.time()
    rc, out = sh(f"{PY} {PLUG}/scripts/te.py status 2>&1", timeout=120)
    bad = [l for l in out.splitlines() if l.startswith(("FAIL", "WARN"))]
    return {"status_rc": rc, "status_s": round(time.time() - t0, 1), "status_bad": bad[:4]}


def laptop():
    l1 = os.getloadavg()[0]
    mem = next((int(l.split()[1]) // 1024 for l in open("/proc/meminfo") if l.startswith("MemAvailable")), -1)
    _, top = sh("ps -eo pcpu,rss,comm --sort=-pcpu | sed -n 2,4p | tr '\\n' '|'")
    return {"load": round(l1, 2), "mem_mb": mem, "disk_gb": shutil.disk_usage(Path.home()).free // 2**30, "top": top}


class Tail:
    """New bytes of a file since the last call (offset kept in memory; a truncated file restarts at 0)."""
    def __init__(self, path):
        self.path, self.off = Path(path), None

    def new(self):
        try:
            sz = self.path.stat().st_size
        except OSError:
            return ""
        if self.off is None or sz < self.off:
            self.off = 0 if self.off is not None else sz   # first look: skip history
        with open(self.path, "rb") as f:
            f.seek(self.off)
            data = f.read().decode(errors="replace")
        self.off = sz
        return data


class Box:
    def __init__(self, day):
        BB.mkdir(parents=True, exist_ok=True)
        self.log = BB / f"{day}.jsonl"
        self.flags = BB / f"FLAGS-{day}.txt"
        self.last_flag = {}
        self.events, self.runlog = Tail(HOME / "events.jsonl"), Tail(CRON / f"run-{day}.log")
        self.opus = Tail(HOME / "opus_decisions.jsonl")
        try:
            self.ev_ts = (HOME / "events.jsonl").stat().st_mtime    # a restart mid-session must not forget when the runner last stepped
        except OSError:
            self.ev_ts = None
        self.fails = {}

    def write(self, **d):
        d["t"] = now().strftime("%F %T")
        with open(self.log, "a") as f:
            f.write(json.dumps(d, default=str) + "\n")

    def flag(self, key, msg, **extra):
        t = time.time()
        self.write(kind="flag", key=key, msg=msg, **extra)
        if t - self.last_flag.get(key, 0) < FLAG_REPEAT_S:
            return
        self.last_flag[key] = t
        with open(self.flags, "a") as f:     # one line per flag: the live wake-up stream
            f.write(f"{now():%T} {key}: {msg}\n")

    def consec(self, key, bad, n=2):
        self.fails[key] = self.fails.get(key, 0) + 1 if bad else 0
        return self.fails[key] >= n

    def tick(self, ps4=None, status=None):
        h = hhmm()
        in_session = 215 <= h <= 825
        in_london = 300 <= h <= 755
        s = {"kind": "tick", **laptop(), **bridge_probe()}
        rc, pids = sh(f"pgrep -f '{RUN_PAT}'")
        s["runner"] = len(pids.split()) if pids else 0
        if ps4:
            s.update(ps4)
        if status:
            s.update(status)
        # new events: steps (lateness), errors, entries
        for line in self.events.new().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            ts = dt.datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%SZ")
            if e.get("kind") in ("step", "spread"):      # the 'start' event lands ~1 h before London; only bar events prove the runner is stepping
                self.ev_ts = time.time()
            late = (ts.minute % 5) * 60 + ts.second
            if e.get("kind") == "step" and late > LATE_FLAG_S and late < 270:
                self.flag("slowstep", f"step {e.get('status')} fired {late}s after its 5-min bar (normal ~3s): runner or bridge is slow", late_s=late)
            if e.get("kind") in ("error", "flatten", "entered", "exited", "start", "opus_armed", "skipped_cap") or e.get("status") in ("entered", "in_position"):
                self.write(kind="event", ev=e)
            if e.get("kind") == "error":
                self.flag("runner_error", str(e.get("error"))[:200])
        for line in self.opus.new().splitlines():
            try:
                o = json.loads(line)
            except ValueError:
                continue
            self.write(kind="opus", bar=o.get("bar"), what=o.get("kind"), action=o.get("action"), reason=str(o.get("reason", ""))[:160])
            if o.get("error"):        # 2026-11-16: 15 of 48 Opus calls died on "5-hour limit" and were logged as plain WAIT; nothing flagged it
                self.flag("opus_error", f"Opus call failed on bar {o.get('bar')} (decision defaulted to {o.get('action')}): {str(o['error'])[:160]}")
        chunk = self.runlog.new()
        if chunk.count("Traceback") > chunk.count("KeyboardInterrupt"):
            self.flag("traceback", "run log: " + chunk.strip().splitlines()[-1][:200])
        self.write(**s)

        # ---- flags
        if self.consec("bridge", s["bridge"] != "ok") and in_session:
            self.flag("bridge", "bridge port 127.0.0.1:18812 not answering (tunnel down or MT5 not up)")
        if ps4 and self.consec("ssh", ps4["ssh"] != "ok", 2):
            self.flag("ps4_ssh", f"PS4 ssh failing (last attempt {ps4['ssh_ms']} ms)")
        if ps4 and ps4["ssh"] == "ok":
            if in_session and ps4.get("ps4_mt5") != "active" and h >= 230:
                self.flag("mt5_unit", f"te-mt5 is {ps4.get('ps4_mt5')} on the PS4", top=ps4.get("top"))
            if int(ps4.get("ps4_memavail_mb", 9999)) < 700:
                self.flag("ps4_mem", f"PS4 memory low: {ps4['ps4_memavail_mb']} MB available", top=ps4.get("top"))
            if float(ps4.get("ps4_load", 0)) > 8:
                self.flag("ps4_load", f"PS4 load {ps4['ps4_load']}", top=ps4.get("top"))
            if ps4["ssh_ms"] > 8000:
                self.flag("ps4_slow", f"PS4 ssh round trip {ps4['ssh_ms']} ms")
        if s["mem_mb"] != -1 and s["mem_mb"] < 500:
            self.flag("lap_mem", f"laptop memory low: {s['mem_mb']} MB", top=s["top"])
        if s["load"] > 2 * (os.cpu_count() or 4):
            self.flag("lap_load", f"laptop load {s['load']}", top=s["top"])
        if s["disk_gb"] < 1:
            self.flag("disk", "less than 1 GB free")
        if in_session and 230 <= h <= 800 and self.consec("norunner", s["runner"] == 0, 6):
            self.flag("no_runner", "no runner process (session not started, or it died)")
        london_open = now().replace(hour=3, minute=0, second=0).timestamp()
        quiet = time.time() - max(self.ev_ts or 0, london_open)      # bar events begin at the 03:00 open, so never count the hours before it
        if s["runner"] and in_london and quiet > 420:
            self.flag("silent", f"runner up but no bar event for {int(quiet)} s")
        if status and status["status_rc"] != 0 and in_session:
            self.flag("status", f"te.py status exit {status['status_rc']}: " + "; ".join(status["status_bad"])[:200])

    def watch(self):
        self.write(kind="start", end=END)
        last_ps4 = last_status = 0
        while hhmm() < int(END):
            t = time.time()
            ps4 = status = None
            if t - last_ps4 >= PS4_EVERY:
                ps4, last_ps4 = ps4_probe(), t
            if now().minute % 5 == 2 and t - last_status > 240 and hhmm() >= 200:   # mid-gap: never beside the :03 order step
                status, last_status = te_status(), t
            self.tick(ps4, status)
            time.sleep(max(1, TICK - (time.time() - t)))
        self.write(kind="end")
        report(now().strftime("%F"))


def report(day):
    rows = [json.loads(l) for l in open(BB / f"{day}.jsonl") if l.strip()]
    ticks = [r for r in rows if r["kind"] == "tick"]
    flags = [r for r in rows if r["kind"] == "flag"]
    out = [f"# Black box {day}", f"{len(ticks)} samples, {len(flags)} flags, {len({f['key'] for f in flags})} distinct problems", ""]
    out.append("## First thing that went wrong")
    out.append(f"{flags[0]['t']}  {flags[0]['key']}: {flags[0]['msg']}" if flags else "nothing flagged")
    out.append("")
    out.append("## Flags (first of each kind)")
    seen = set()
    for f in flags:
        if f["key"] not in seen:
            seen.add(f["key"])
            out.append(f"- {f['t']}  {f['key']}: {f['msg']}")
    out.append("")

    def peak(k, fn=max):
        v = [(r[k], r["t"]) for r in ticks if isinstance(r.get(k), (int, float))]
        return fn(v) if v else None
    out.append("## Bottleneck candidates (peak value, time)")
    for k in ("load", "ps4_load", "ssh_ms", "bridge_ms", "status_s"):
        p = peak(k)
        if p:
            out.append(f"- {k}: {p[0]} at {p[1]}")
    for k in ("mem_mb", "ps4_memavail_mb"):
        v = [(float(r[k]), r["t"]) for r in ticks if r.get(k) not in (None, "")]
        if v:
            out.append(f"- lowest {k}: {min(v)[0]:.0f} at {min(v)[1]}")
    late = sorted(((f.get("late_s", 0), f["t"]) for f in flags if f["key"] == "slowstep"), reverse=True)[:3]
    out += [f"- slow step: {s}s late at {t}" for s, t in late]
    out.append("")
    out.append("## Trading timeline")
    for r in rows:
        if r["kind"] == "event":
            e = r["ev"]
            out.append(f"- {r['t']}  {e.get('kind')}/{e.get('status', '')} " + " ".join(f"{k}={e[k]}" for k in ("side", "entry", "stop", "price", "why", "error") if k in e))
        elif r["kind"] == "opus" and r.get("action"):
            out.append(f"- {r['t']}  opus {r['what']} bar {r['bar']}: {r['action']} {r.get('reason', '')}")
    out.append("")
    out.append("## Component timeline (transitions only)")
    prev = {}
    for r in ticks:
        for k in ("bridge", "ssh", "ps4_mt5", "runner"):
            if k in r and prev.get(k) != r[k]:
                out.append(f"- {r['t']}  {k}: {prev.get(k, '-')} -> {r[k]}")
                prev[k] = r[k]
    (BB / f"REPORT-{day}.md").write_text("\n".join(out) + "\n")
    print(BB / f"REPORT-{day}.md")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "watch"
    day = now().strftime("%F")
    if cmd == "watch":
        Box(day).watch()
    elif cmd == "report":
        report(sys.argv[2] if len(sys.argv) > 2 else day)
    else:
        sys.exit(f"usage: {sys.argv[0]} watch|report [day]")
