"""總覽快照跨年:新年度分頁還沒建立時,股票資料退回前一年,收益與記帳回空;其他錯誤照樣回報。"""
import networth
import overview

DAILY = ["日期", *overview.DAILY.values()]
HOLDING = ["日期", "帳戶", *overview.HOLDING.values()]


def daily(date, total):
    return [DAILY, [date, 1, 1, 0, total, 0, 0, 0]]


def holdings(date, stock):
    return [HOLDING, [date, "元富", stock, 1000, 10, 11, 11000, 1000, 0.1]]


TABS = {
    "每日總覽-元富 2026": daily("2026-12-31", 100), "每日總覽-玉山 2026": daily("2026-12-31", 200),
    "每日總覽-元富 2027": daily("2027-01-04", 101), "每日總覽-玉山 2027": daily("2027-01-04", 201),
    "每日持股 2026": holdings("2026-12-31", "舊股"), "每日持股 2027": holdings("2027-01-04", "新股"),
    "總收益 2026": [["日期", "收益"], ["2026-12-31", 999]], "總收益 2027": [["日期", "收益"], ["2027-01-04", 5]],
    "2026": [["2026-12-31", 999, "舊店", "食物", "", ""]], "2027": [["2027-01-02", 50, "新店", "食物", "", ""]],
    "統計": [],
}


class Response:
    def __init__(self, status, body):
        self.status_code, self.ok, self.body = status, status == 200, body

    def json(self):
        return self.body


class Session:
    """只能讀。without:不存在的分頁;broken:{分頁: (狀態碼, 訊息)}。"""
    def __init__(self, without=(), broken=None):
        self.tabs = {k: v for k, v in TABS.items() if k not in without}
        self.broken = broken or {}

    def get(self, url, params=None):
        assert url.startswith((networth.API, networth.BOOKKEEPING_API))
        rng = url.split("/values/")[1]
        tab = rng.split("!")[0].strip("'")
        if tab in self.broken:
            status, message = self.broken[tab]
            return Response(status, {"error": {"message": message}})
        if tab not in self.tabs:
            return Response(400, {"error": {"message": f"Unable to parse range: {rng}"}})
        return Response(200, {"values": self.tabs[tab]})


def stocks(session):
    errors = []
    totals = {r["account"]: r["total"] for r in overview.stocks_daily(session, 2027, errors)}
    return totals, [r["stock"] for r in overview.holdings_latest(session, 2027, errors)], errors


def test_current_year_tabs_are_used():
    errors = []
    assert stocks(Session()) == ({"元富": 101, "玉山": 201}, ["新股"], [])
    assert overview.pnl_daily(Session(), 2027, errors) == ([{"date": "2027-01-04", "pnl": 5}], 5)
    assert [r["note"] for r in overview.bookkeeping(Session(), 2027, errors)["recent"]] == ["新店"]
    assert errors == []


def test_stocks_fall_back_to_last_year():
    session = Session(without=["每日總覽-元富 2027", "每日總覽-玉山 2027", "每日持股 2027"])
    assert stocks(session) == ({"元富": 100, "玉山": 200}, ["舊股"], [])


def test_accounts_fall_back_separately():
    assert stocks(Session(without=["每日總覽-元富 2027"])) == ({"元富": 100, "玉山": 201}, ["新股"], [])


def test_pnl_and_bookkeeping_are_empty_not_last_year():
    session, errors = Session(without=["總收益 2027", "2027"]), []
    assert overview.pnl_daily(session, 2027, errors) == ([], 0)
    assert overview.bookkeeping(session, 2027, errors)["recent"] == []
    assert errors == []


def test_other_errors_are_reported_without_fallback():
    """權限錯誤,以及不是「分頁不存在」的 400,都要留在 errors,也不能退回前一年。"""
    for status, message in [(403, "The caller does not have permission"), (400, "API key not valid"), (500, "Internal error")]:
        broken = {t: (status, message) for t in TABS if t.endswith("2027")}
        totals, held, errors = stocks(Session(broken=broken))
        assert (totals, held) == ({}, [])
        assert overview.pnl_daily(Session(broken=broken), 2027, errors) == ([], 0)
        assert overview.bookkeeping(Session(broken=broken), 2027, errors)["recent"] == []
        assert len(errors) == 5 and all(f"({status}):{message}" in e for e in errors)


def test_error_on_last_year_tab_is_reported():
    session = Session(without=["每日持股 2027"], broken={"每日持股 2026": (403, "The caller does not have permission")})
    _, held, errors = stocks(session)
    assert held == [] and len(errors) == 1 and "每日持股 2026" in errors[0]


def test_missing_in_both_years_is_reported():
    session = Session(without=[t for t in TABS if t.startswith("每日")])
    totals, held, errors = stocks(session)
    assert (totals, held) == ({}, []) and len(errors) == 3
    assert all("2027" in e and "2026" in e for e in errors)
