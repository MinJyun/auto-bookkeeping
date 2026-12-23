"""電子發票:期別換算、去重、轉成記帳列、和刷卡紀錄合併。資料都是假的。"""
import datetime

from autobook import einvoice, sources
from autobook.run import invoice_onto, invoice_only, merge, no_invoice, onto_invoice, write_rows
from autobook.store import ExcelStore


def fake_invoice(number, when, price, name, items, parent="", category="unknown"):
    return {"invoice_number": number, "invoice_datetime": f"{when} 12:00:00 +0800", "price": str(price),
            "seller": {"name": name, "parent_name": parent, "category": category},
            "items": [{"name": i, "total_price": "10.0000"} if isinstance(i, str)
                      else {"name": i[0], "total_price": f"{i[1]}.0000"} for i in items]}


def test_periods():
    assert einvoice.periods(datetime.date(2026, 9, 15), datetime.date(2026, 12, 13)) == ["11510", "11512"]
    assert einvoice.periods(datetime.date(2026, 12, 1), datetime.date(2027, 1, 5)) == ["11512", "11602"]
    assert einvoice.periods(datetime.date(2026, 10, 1), datetime.date(2026, 10, 2)) == ["11510"]


def test_fetch_dedupes_and_filters(monkeypatch):
    a = fake_invoice("AA00000001", "2026-10-02", 100, "測試店", ["飯"])
    old = fake_invoice("AA00000002", "2026-09-20", 50, "測試店", ["湯"])

    class FakeClient:
        def __init__(self, key):
            pass

        def invoices(self, period):
            return [a, dict(a), old]  # 同一張回傳兩次

    monkeypatch.setattr(einvoice, "Client", FakeClient)
    got = einvoice.fetch("key", datetime.date(2026, 10, 1), today=datetime.date(2026, 10, 5))
    assert [i["invoice_number"] for i in got] == ["AA00000001"]


def test_einvoice_rows(monkeypatch):
    invoices = [
        fake_invoice("AA00000001", "2026-10-02", 255, "測試食品股份有限公司", [("牛肉堡", 215), ("紅茶", 40)], parent="測試漢堡",
                     category="restaurant"),
        fake_invoice("AA00000002", "2026-10-03", 60, "測試停車場", ["停車費"]),
        fake_invoice("AA00000003", "2026-10-04", 304, "某某有限公司", ["乾麵", "餛飩湯"]),
        fake_invoice("AA00000004", "2026-10-05", 90, "某某商行", ["東西"], category="restaurant"),
    ]
    monkeypatch.setattr(einvoice, "fetch", lambda key, since: invoices)
    ctx = sources.Context(None, datetime.date(2026, 10, 1), [])
    rows = sources.einvoice_rows(ctx, {"api_key": "k", "skip": ["停車"]})
    assert rows[0] == ["2026-10-02", 255, "測試漢堡", "食物", "發票", "牛肉堡、紅茶", "einvoice:AA00000001"]
    assert [r[6] for r in rows] == ["einvoice:AA00000001", "einvoice:AA00000003", "einvoice:AA00000004"]  # 停車費跳過
    # 第一筆:紅茶只占一小部分,其他品項看店家分類 restaurant,整筆是食物
    assert rows[1][3] == "食物"  # 店家分類 unknown,用品項(麵)
    assert rows[2][3] == "食物"  # 品項分不出來,用店家分類


def test_einvoice_rows_reports_errors(monkeypatch):
    def broken(key, since):
        raise RuntimeError("發票存摺金鑰無效或已過期")
    monkeypatch.setattr(einvoice, "fetch", broken)
    ctx = sources.Context(None, datetime.date(2026, 10, 1), [])
    assert sources.einvoice_rows(ctx, {"api_key": "k", "expires": "2000-01-01"}) == []
    assert len(ctx.errors) == 2  # 到期提醒 + 讀取失敗


CASH = ["2026-10-02", 255, "", "食物", "手記", "晚餐", ""]
INVOICE = ["2026-10-03", 255, "測試漢堡", "未分類", "發票", "牛肉堡、紅茶", "einvoice:AA00000001"]
CARD = ["2026-10-04", 304, "連支*某某", "未分類", "中信", "", "ctbccard:1:304:abc"]
INVOICE2 = ["2026-10-03", 304, "某某有限公司", "食物", "發票", "乾麵", "einvoice:AA00000003"]


def test_invoice_merges_into_existing_row(tmp_path):
    store = ExcelStore(tmp_path / "記帳.xlsx")
    write_rows(store, [CASH], dry_run=False)
    assert merge(store, [INVOICE], no_invoice, invoice_onto, dry_run=False) == []
    [row] = store.read("2026")
    assert row == ["2026-10-02", 255, "測試漢堡", "食物", "手記+發票", "晚餐; 發票 牛肉堡、紅茶", "einvoice:AA00000001"]
    # 重跑:ID 已存在,交給 write_rows 略過
    write_rows(store, merge(store, [INVOICE], no_invoice, invoice_onto, dry_run=False), dry_run=False)
    assert len(store.read("2026")) == 1


def test_card_merges_into_invoice_row(tmp_path):
    store = ExcelStore(tmp_path / "記帳.xlsx")
    write_rows(store, [INVOICE2], dry_run=False)
    assert merge(store, [CARD], invoice_only, onto_invoice, dry_run=False) == []
    [row] = store.read("2026")
    assert row == ["2026-10-03", 304, "某某有限公司", "食物", "發票+中信", "乾麵", "einvoice:AA00000003 ctbccard:1:304:abc"]
    # 已經併過的列不再當成「只有發票」
    other = ["2026-10-03", 304, "連支*別家", "未分類", "中信", "", "ctbccard:2:304:def"]
    assert merge(store, [other], invoice_only, onto_invoice, dry_run=False) == [other]


def test_merge_needs_same_amount_and_close_date(tmp_path):
    store = ExcelStore(tmp_path / "記帳.xlsx")
    income = ["2026-10-02", 255, "", "收入", "銀行", "利息", "bank:1:255"]
    write_rows(store, [CASH[:1] + [256] + CASH[2:], ["2026-10-05"] + CASH[1:], income], dry_run=False)
    assert merge(store, [INVOICE], no_invoice, invoice_onto, dry_run=False) == [INVOICE]


def test_dry_run_matches_pending_rows(tmp_path):
    store = ExcelStore(tmp_path / "記帳.xlsx")
    added = write_rows(store, [CARD], dry_run=True)
    assert added == [CARD]
    assert merge(store, [INVOICE2], no_invoice, invoice_onto, dry_run=True, pending=added) == []
    assert store.read("2026") == []


def test_classify_items():
    from autobook.categories import classify_items
    assert classify_items([("每朝健康綠茶", 39)], "食物") == "飲品"  # 便利商店只買飲料
    assert classify_items([("茶樹淨化深層卸粧棉", 120)], "食物") == "藥妝"  # 卸妝棉含「茶」字,但不是飲品
    assert classify_items([("茶葉蛋", 20)], "食物") == "食物"
    assert classify_items([("紅包袋", 15)], "食物", custom={"紅包": "禮物"}) == "禮物"
    assert classify_items([("電費", 1503)], "未分類") == "居家"
    assert classify_items([("某品項", 100), ("烏龍茶", 30)], "未分類") == "飲品"  # 分得出來的優先
    assert classify_items([("日式炒烏龍麵", 200), ("冰紅茶", 40)], "食物") == "食物"
    assert classify_items([("拿鐵", 120), ("折價券", -100)], "食物") == "飲品"


def test_every_request_has_timeout(monkeypatch):
    calls = []

    class Response:
        status_code, headers, text = 200, {}, '{"result": {}}'

        def raise_for_status(self):
            pass

    monkeypatch.setattr(einvoice.requests.Session, "post", lambda self, url, **kw: calls.append(kw) or Response())
    einvoice.Client("k").rpc("tools/call", {})
    assert len(calls) == 3 and all(c["timeout"] == einvoice.TIMEOUT for c in calls)
