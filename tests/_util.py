import os, sys, tempfile
os.environ["TE_HOME"] = tempfile.mkdtemp(prefix="te-test-")      # always a throwaway dir: an inherited real TE_HOME (cron exports it) must never be written by tests
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from executor import config as _cfg
_cfg.reinit()
FAILS = 0
def fresh_home():
    """Create a new throwaway TE_HOME and reinit config. Call at the top of any test file that needs its own isolated dir."""
    os.environ["TE_HOME"] = tempfile.mkdtemp(prefix="te-test-")
    _cfg.reinit()
    return _cfg.TE_HOME
def check(name, ok, detail=""):
    global FAILS
    if str(_cfg.TE_HOME) != os.environ.get("TE_HOME", ""):
        _cfg.reinit()
    print(("PASS  " if ok else "FAIL  ") + name + (f"  {detail}" if detail else ""))
    FAILS += (not ok)
def done():
    global FAILS
    n = FAILS
    FAILS = 0
    print("PASS ALL" if not n else f"{n} FAILED")
    sys.exit(1 if n else 0)
