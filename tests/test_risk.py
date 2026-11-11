"""G3: demo-only lock."""
import _util
from _util import check, done
from executor.risk import check_account, Refused

LOGIN = {"allowed_servers": "Broker-Demo, Other-Demo", "login": "123"}
ok_info = {"trade_mode": 0, "server": "Broker-Demo", "login": 123}

def refused(info, login=LOGIN):
    try:
        check_account(info, login); return False
    except Refused:
        return True

check("demo account on allowed server passes", not refused(ok_info))
check("server match is case-insensitive", not refused({**ok_info, "server": "broker-demo"}))
check("REAL account (trade_mode 2) refused", refused({**ok_info, "trade_mode": 2}))
check("contest account (trade_mode 1) refused", refused({**ok_info, "trade_mode": 1}))
check("unknown trade_mode refused", refused({**ok_info, "trade_mode": None}))
check("server not in allowlist refused", refused({**ok_info, "server": "Broker-Live"}))
check("missing allowlist refused", refused(ok_info, {"login": "123"}))
check("empty allowlist refused", refused(ok_info, {"allowed_servers": " , ", "login": "123"}))
check("account number mismatch refused", refused({**ok_info, "login": 999}))
check("no account info refused", refused(None))
done()
