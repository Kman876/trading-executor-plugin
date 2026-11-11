import os, sys, tempfile
os.environ["TE_HOME"] = tempfile.mkdtemp(prefix="te-test-")      # always a throwaway dir: an inherited real TE_HOME (cron exports it) must never be written by tests
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
FAILS = 0
def check(name, ok, detail=""):
    global FAILS
    print(("PASS  " if ok else "FAIL  ") + name + (f"  {detail}" if detail else ""))
    FAILS += (not ok)
def done():
    print("PASS ALL" if not FAILS else f"{FAILS} FAILED")
    sys.exit(1 if FAILS else 0)
