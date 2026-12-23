"""Excel 記帳檔:去重寫入、國泰帳單校正、自訂分類、設定檔。"""
from pathlib import Path

import pytest

from autobook import categories, config
from autobook.run import reconcile_cathay, write_rows
from autobook.store import ExcelStore

NOTIFY = ["2026-10-05", 300, "", "食物", "國泰", "12:30 TW 餐飲", "cathay:1:300"]
TAISHIN = ["2026-10-06", 120, "測試早餐店", "食物", "台新", "", "taishin:2:120:abc"]


def test_excel_dedupes_across_runs(tmp_path):
    path = tmp_path / "記帳.xlsx"
    store = ExcelStore(path)
    write_rows(store, [NOTIFY, TAISHIN, TAISHIN], dry_run=False)  # 同一次執行重複的也只寫一次
    store.save()

    store = ExcelStore(path)  # 重開檔案再跑一次:沒有新的
    assert store.read("2026") == [NOTIFY, TAISHIN]
    write_rows(store, [NOTIFY, TAISHIN], dry_run=False)
    assert len(store.read("2026")) == 2
    assert store.book["2026"]["A1"].value == "日期"


def test_dry_run_writes_nothing(tmp_path):
    store = ExcelStore(tmp_path / "記帳.xlsx")
    write_rows(store, [NOTIFY], dry_run=True)
    assert store.read("2026") == []


def test_reconcile_cathay_replaces_notification(tmp_path):
    store = ExcelStore(tmp_path / "記帳.xlsx")
    write_rows(store, [NOTIFY], dry_run=False)
    bill_row = ["2026-10-06", 300, "測試餐廳", "未分類", "國泰", "", "cathaybill:3:300:def"]
    new_row = ["2026-10-20", 842, "測試超市", "消費", "國泰", "", "cathaybill:4:842:ghi"]
    unmatched = reconcile_cathay(store, [(bill_row, 300, False), (new_row, 842, False)], dry_run=False)

    assert unmatched == [new_row]  # 沒有通知信的交給 write_rows 新增
    [row] = store.read("2026")
    assert row[1:4] == [300, "測試餐廳", "食物"]  # 商店換成帳單的,類別保留通知信列的
    assert row[6] == "cathay:1:300 cathaybill:3:300:def"
    assert reconcile_cathay(store, [(bill_row, 300, False)], dry_run=False) == []  # 重跑不再配對


def test_custom_categories_take_priority():
    assert categories.classify("某某健身房", custom={"健身": "運動"}) == "運動"
    assert categories.classify("全聯", custom={"全聯": "食物"}) == "食物"  # 蓋過內建規則


def test_config_rejects_unknown_bank(tmp_path):
    file = tmp_path / "config.toml"
    file.write_text('[gmail]\nuser = "a"\napp_password = "b"\n[output]\ntype = "excel"\npath = "x.xlsx"\n'
                    '[banks.unknown_bank]\npdf_password = ""\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="不認得的銀行"):
        config.load(file)


def test_config_relative_path(tmp_path):
    file = tmp_path / "config.toml"
    file.write_text('[gmail]\nuser = "a"\napp_password = "b"\n[output]\ntype = "excel"\npath = "x.xlsx"\n', encoding="utf-8")
    cfg = config.load(file)
    assert config.path(cfg, "x.xlsx") == tmp_path.resolve() / "x.xlsx"
    assert config.path(cfg, "~/x.xlsx") == Path.home() / "x.xlsx"


def test_excel_stores_formula_like_text_as_text(tmp_path):
    path = tmp_path / "記帳.xlsx"
    texts = ['=HYPERLINK("http://example.com","x")', "+1", "-折扣", "@SUM(A1)"]
    rows = [["2026-10-05", -5, t, "食物", "台新", t, f"taishin:{i}"] for i, t in enumerate(texts)]
    store = ExcelStore(path)
    write_rows(store, rows, dry_run=False)
    store.save()

    store = ExcelStore(path)
    store.save()  # 重開再存一次,標記還在
    store = ExcelStore(path)
    assert store.read("2026") == rows  # 讀回來是原文,金額負數仍是數字
    sheet = store.book["2026"]
    for i in range(2, 6):
        assert all(sheet.cell(i, c).data_type == "s" and sheet.cell(i, c).quotePrefix for c in (3, 6))
    assert sheet["B2"].data_type == "n"
    assert sheet["A2"].number_format == "yyyy-mm-dd"

    store.update([("2026", 2, rows[0][:2] + ["一般店", "食物", "台新", "=1+1", "taishin:0"])])
    assert not sheet["C2"].quotePrefix
    assert sheet["F2"].data_type == "s" and sheet["F2"].quotePrefix
