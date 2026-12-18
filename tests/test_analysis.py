"""分析頁:類別欄位怎麼排、公式指向 B1 選的年份、Excel 建立一次就不重建。"""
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
    rows = ROWS + [["2026-01-08", 30, "某店", categories.UNCLASSIFIED, "台新", "", "t:4"],
                   ["2026-01-09", 5000, "某店", "其他", "台新", "", "t:5"]]
    cols = analysis.columns({}, rows)
    assert [n for n, _ in cols] == ["網購", "食物", "飲品", categories.UNCLASSIFIED]  # 只列出現過的,花最多的在前

    cols = analysis.columns({"analysis": {"merge": {"飲品": "食物"}}}, ROWS)
    assert cols == [("網購", ["網購"]), ("食物", ["食物", "飲品"])]

    cols = analysis.columns({"analysis": {"categories": ["食物", "交通"]}}, ROWS)
    assert cols == [("食物", ["食物"]), ("交通", ["交通"])]  # 照設定,不自動加未分類


def test_layout_formulas():
    lay = analysis.layout(["2025", "2026"], [("食物", ["食物", "飲品"]), ("交通", ["交通"])])
    cells = lay["cells"]
    assert [cells[(8, c)] for c in range(8)] == ["月份", "食物", "交通", "其他", "支出合計", "收入", "結餘", "儲蓄率"]
    assert cells[(0, 1)] == "2026" and lay["choices"] == ((0, 1), ["2025", "2026"])  # 預設選最後一年
    assert cells[(9, 0)] == "=DATE(VALUE($B$1),1,1)" and cells[(20, 0)] == "=DATE(VALUE($B$1),12,1)"
    food = cells[(9, 1)]
    assert food.count("SUMIFS") == 6 and '"飲品"' in food  # 兩個類別各三段:金額 − 有自付的金額 + 自付
    assert 'INDIRECT("\'"&$B$1&"\'!H:H")' in food and 'EDATE($A10,1)' in food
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
    write_rows(store, [["2025-03-01", 60, "測試公車", "交通", "台新", "", "t:8"]], dry_run=False)
    store.add_analysis("2026分析", analysis.layout(["2026"], []))  # 舊版每年一張的分析頁
    assert store.book["2026"]["H1"].value == "自付"
    assert store.book["2026"].freeze_panes == "A2"  # 標題列凍結
    assert analysis.ensure(store, {}) == ["分析"]
    assert "2026分析" not in store.sheets()  # 舊版的刪掉
    store.save()

    store = ExcelStore(path)
    sheet = store.book["分析"]
    assert sheet["B1"].value == "2026"
    assert sheet.data_validations.dataValidation[0].formula1 == '"2025,2026"'  # 下拉選年份
    assert {"網購", "交通"} <= set(store.row("分析", analysis.HEADER_ROW))  # 各年的類別都有欄位
    assert sheet["A10"].number_format == "yyyy-mm"
    assert len(sheet._charts) == 3
    assert analysis.ensure(store, {}) == []  # 已經有了、類別沒變就不動
    write_rows(store, [["2026-02-01", 80, "測試健身房", "運動", "台新", "", "t:9"]], dry_run=False)
    assert analysis.ensure(store, {}) == ["分析"]  # 出現新類別:重建補上欄位
    assert "運動" in store.row("分析", analysis.HEADER_ROW)
    write_rows(store, [["2027-01-02", 50, "測試早餐店", "食物", "台新", "", "t:10"]], dry_run=False)
    assert analysis.ensure(store, {}) == ["分析"]  # 新年份:重建補上選單
    assert store.book["分析"]["B1"].value == "2027" and "2027" in store.book["分析"]["E1"].value
    store.book["分析"]["A2"] = "使用者改過"
    assert analysis.ensure(store, {}, rebuild=True) == ["分析"]
    assert store.book["分析"]["A2"].value != "使用者改過"
    assert analysis.ensure(store, {"analysis": {"enabled": False}}) == []
