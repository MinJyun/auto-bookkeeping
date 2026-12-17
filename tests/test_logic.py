"""分類、去重 ID、淨值計算。"""
import networth
import overview
from autobook import categories
from autobook.sources import bill_id, unix


def test_classify():
    assert categories.classify("ANTHROPIC", foreign=True) == "3C"  # 訂閱優先於國外
    assert categories.classify("某間國外餐廳", foreign=True) == "旅遊"
    assert categories.classify("Netflix.com Los Gatos", foreign=True) == "3C"
    assert categories.classify("CoupangSeoul", foreign=True) == "消費"  # 國外網購平台照關鍵字分,不算旅遊
    assert categories.classify("美食商店街大全聯") == "消費"  # 先比到全聯
    assert categories.classify("ＫＦＣ肯德基") == "食物"  # 全形也比得到
    assert categories.classify("某商店", bank_category="餐飲") == "食物"  # 國泰自帶類別
    assert categories.classify("某商店") == categories.UNCLASSIFIED


def test_bill_id_stable_and_duplicates():
    t = {"date": "2026-10-01", "post_date": "2026-10-03", "merchant": "測試店", "amount": 100}
    seen = {}
    first, second = bill_id("taishin", t, seen), bill_id("taishin", t, seen)
    assert first == f"taishin:{unix('2026-10-01')}:100:" + first.rsplit(":", 1)[1]
    assert second == first + "#2"  # 同一份帳單完全相同的第二筆
    assert bill_id("taishin", t, {}) == first  # 重跑(新的 seen)得到同一個 ID
    other = bill_id("taishin", {**t, "merchant": "別家店"}, {})
    assert other != first  # 同天同金額不同店不會撞


def test_unix_is_taipei_time():
    assert unix("2026-01-01") == 1767196800  # 2025-12-31T16:00:00Z


def test_ctbc_deposits():
    text = "   12345**6789*        1,234\n   12345**6789*       12.30\n其他列 999\n"
    assert networth.ctbc_deposits(text) == (1234, 12)  # 整數是台幣、帶小數是外幣


def test_card_debt_identity():
    """月底已占用 = 當月應繳 + 下月帳單裡消費日 ≤ 月底的明細;驗算:當月應繳 + 下月全部明細 = 下月應繳。"""
    this_due, next_due = 1000, 1300
    next_lines = [{"date": "2026-10-30", "amount": 500}, {"date": "2026-11-05", "amount": -1000},
                  {"date": "2026-11-10", "amount": 800}]
    assert this_due + sum(t["amount"] for t in next_lines) == next_due
    assert networth.card_debt(this_due, next_lines, "2026-10-31") == 1500


def test_cathay_payment_is_negative():
    """帳單上的繳款本來就帶負號,要維持負數,驗算式才會成立。"""
    text = ("國泰世華銀行 信用卡帳單 115年11月\n本期應繳總額        300\n正卡本期消費        300\n"
            "11/05  11/06  測試餐廳                         300  1234  TW\n"
            " 11/16     11/16   本行自動扣繳                 -1,000\n")
    due, lines = networth.cathay_bill_all(text)
    assert [t["amount"] for t in lines] == [300, -1000]
    assert 1000 + sum(t["amount"] for t in lines) == due


def test_overview_number_and_date():
    assert overview.number("NT$1,234") == 1234
    assert overview.number("-NT$483") == -483
    assert overview.number("") == 0
    assert overview.number(12.5) == 12.5
    assert overview.iso(44891) == "2022-11-26"  # Sheet 日期序號
    assert overview.iso("2022/11/26") == "2022-11-26"


class FakeSession:
    """假的 Sheets API:tabs 是 {分頁名: 列},不存在的分頁回 400。"""
    def __init__(self, tabs):
        self.tabs = tabs

    def get(self, url, params=None):
        tab = url.split("/values/")[1].split("!")[0].strip("'")
        ok = tab in self.tabs
        body = {"values": self.tabs[tab]} if ok else {"error": {"message": "Unable to parse range"}}
        return type("Resp", (), {"ok": ok, "status_code": 200 if ok else 400, "json": lambda self: body})()


def test_overview_stocks_daily():
    header = ["日期", "持股市值", "現金", "未交割淨額", "帳戶總值", "未實現損益", "入金出金", "累計淨注資", "真實累計損益"]
    session = FakeSession({"每日總覽-元富 2026": [header, [46216, 100, 20, "", 120, -5, "", 0, 3],
                                                   [46214, 90, 10, 0, 100, 1, "", 0, 0],
                                                   [46217, "", "", "", "", "", "", "", ""], []]})
    errors = []
    out = overview.stocks_daily(session, 2026, errors)
    assert [r["date"] for r in out] == ["2026-07-11", "2026-07-13"]  # 舊到新、跳過空白列
    assert out[1] == {"date": "2026-07-13", "account": "元富", "market_value": 100, "cash": 20, "unsettled": None,
                      "total": 120, "unrealized": -5, "net_deposit": 0, "real_pnl": 3}
    assert len(errors) == 1 and "每日總覽-玉山 2026" in errors[0]  # 分頁不存在不中斷


def test_overview_holdings_latest():
    header = ["日期", "帳戶", "股名", "股數", "平均成本", "市價", "市值", "未實現損益", "未實現損益率"]
    session = FakeSession({"每日持股 2026": [header, [46214, "元富", "1111 測試", 10, 100.5, 99, 990, -15, -0.0149],
                                             [46216, "元富", "1111 測試", 10, 100.5, 101, 1010, 5, 0.005],
                                             [46216, "玉山", "2222 假股", 5, 50, 50, 250, 0, 0]]})
    out = overview.holdings_latest(session, 2026, [])
    assert [(r["date"], r["account"]) for r in out] == [("2026-07-13", "元富"), ("2026-07-13", "玉山")]
    assert out[0]["stock"] == "1111 測試" and out[0]["unrealized_pct"] == 0.005


def test_overview_pnl_daily():
    session = FakeSession({"總收益 2026": [["日期", "收益"], [46216, "-NT$1,200"], ["2026/07/11", 500],
                                           ["", ""], [46217, ""], []]})
    errors = []
    out, ytd = overview.pnl_daily(session, 2026, errors)
    assert out == [{"date": "2026-07-11", "pnl": 500}, {"date": "2026-07-13", "pnl": -1200}]  # 舊到新、跳過空白列
    assert ytd == -700 and errors == []
    assert overview.pnl_daily(session, 2025, errors) == ([], 0)
    assert len(errors) == 1 and "總收益 2025" in errors[0]  # 分頁不存在不中斷
