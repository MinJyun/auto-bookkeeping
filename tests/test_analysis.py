"""分析頁:類別欄位怎麼排、公式指向哪裡、Excel 建立一次就不重建。"""
from autobook import analysis, categories
from autobook.run import write_rows
from autobook.store import ExcelStore

ROWS = [
    ["2026-01-05", 100, "測試早餐店", "食物", "台新", "", "t:1"],
    ["2026-01-06", 900, "測試網購", "網購", "台新", "", "t:2"],
    ["2026-01-07", 50, "測試飲料店", "飲品", "台新", "", "t:3"],
    ["2026-01-25", 3000, "薪水", "收入", "存款", "", "d:1"],
]


def test_columns_order_and_merge():
    cols = analysis.columns({"categories": {"測試": "網購"}}, ROWS)
    names = [n for n, _ in cols]
    assert names[:3] == ["網購", "食物", "飲品"]  # 今年花最多的在前
    assert "收入" not in names and "其他" not in names
    assert names[-1] == categories.UNCLASSIFIED
    assert set(categories.ALL) <= set(names)  # 還沒出現的內建類別也先留欄位

    cols = analysis.columns({"analysis": {"merge": {"飲品": "食物"}}}, ROWS)
    assert ("食物", ["食物", "飲品"]) in cols
    assert "飲品" not in [n for n, _ in cols]

    cols = analysis.columns({"analysis": {"categories": ["食物", "交通"]}}, ROWS)
    assert cols == [("食物", ["食物"]), ("交通", ["交通"])]  # 照設定,不自動加未分類


def test_layout_formulas():
    lay = analysis.layout("2026", [("食物", ["食物", "飲品"]), ("交通", ["交通"])])
    cells = lay["cells"]
    assert [cells[(8, c)] for c in range(8)] == ["月份", "食物", "交通", "其他", "支出合計", "收入", "結餘", "儲蓄率"]
    assert cells[(9, 0)] == "=DATE(2026,1,1)" and cells[(20, 0)] == "=DATE(2026,12,1)"
    food = cells[(9, 1)]
    assert food.count("SUMIFS") == 6 and '"飲品"' in food  # 兩個類別各三段:金額 − 有自付的金額 + 自付
    assert "'2026'!$H:$H" in food and 'EDATE($A10,1)' in food
    assert cells[(9, 3)] == "=E10-SUM(B10:C10)"  # 其他 = 合計 − 有欄位的類別
    assert '"<>收入"' in cells[(9, 4)]
    assert cells[(21, 0)] == "合計" and cells[(21, 1)] == "=SUM(B10:B21)"
    assert cells[(3, 1)] == "=E22" and cells[(4, 4)] == "=G22"
    assert cells[(4, 1)] == "=IFERROR(B4/H6,0)" and cells[(3, 7)] == "=IFERROR(E4/H6,0)"
    assert cells[(5, 7)] == '=COUNTIF(E10:E21,"<>0")'  # 有支出的月份數
    assert [cells[(r, 0)] for r in (25, 26, 27)] == ["食物", "交通", "其他"]  # 各類別全年
    assert cells[(25, 1)] == "=B22" and cells[(27, 1)] == "=D22"
    assert cells[(25, 2)] == "=IFERROR(B26/SUM($B$26:$B$28),0)"
    assert analysis.col(0) == "A" and analysis.col(25) == "Z" and analysis.col(26) == "AA"


def test_quote_escapes():
    assert analysis.quote('a"b') == '"a""b"'


def test_excel_creates_analysis_once(tmp_path):
    path = tmp_path / "記帳.xlsx"
    store = ExcelStore(path)
    write_rows(store, ROWS, dry_run=False)
    assert store.book["2026"]["H1"].value == "自付"
    assert analysis.ensure(store, {}, {"2026", "2025"}) == ["2026分析"]  # 2025 沒有記帳表,不建
    store.save()

    store = ExcelStore(path)
    sheet = store.book["2026分析"]
    assert sheet["A1"].value == "2026 記帳分析"
    assert sheet["B9"].value == "網購"
    assert sheet["A10"].number_format == "yyyy-mm"
    assert len(sheet._charts) == 3
    assert analysis.ensure(store, {}, {"2026"}) == []  # 已經有了就不動
    sheet["A2"] = "使用者改過"
    assert analysis.ensure(store, {}, {"2026"}, rebuild=True) == ["2026分析"]
    assert store.book["2026分析"]["A2"].value != "使用者改過"
    assert analysis.ensure(store, {"analysis": {"enabled": False}}, {"2026"}) == []
