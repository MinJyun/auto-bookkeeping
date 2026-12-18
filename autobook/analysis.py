"""一張「分析」頁,B1 下拉選年份:全年摘要、每月各類別支出、收入與結餘、各類別全年佔比,外加三張圖。

格子全是公式,用 INDIRECT 指向 B1 選的那年的記帳表,之後新增或改類別、改金額都會自動更新,不用重建。
支出不含「收入」類別,退款(負數)會抵銷;H 欄「自付」有填的列用自付金額(代墊、公司補助),沒填用原金額。
沒有獨立欄位的類別都算進「其他」,所以總額不會漏。

版面用 layout() 產生成與輸出無關的格子、格式、圖表描述,再由 store 畫到 Excel 或 Google 試算表。
"""
from autobook import categories

INCOME = "收入"
OTHER = "其他"
HEADER_ROW = 9  # 每月表格的標題列(月份、各類別…)
FIRST_MONTH_ROW = 10  # 1 月在第 10 列


SHEET = "分析"
YEAR_CELL = "$B$1"


def years_text(years):
    return "、".join(years)


def year_sheets(names):
    """記帳表的工作表就是以年份命名的那些。"""
    return sorted(n for n in names if len(n) == 4 and n.isdigit())


def columns(cfg, rows):
    """分析頁的類別欄:[(欄名, [要加總的類別…])]。

    [analysis] categories 有設就照它;沒設就列各年出現過的類別(花最多的在前),「未分類」有的話放最後。
    [analysis.merge] 把類別併進另一欄,例如 飲品 = "食物"。"""
    settings = cfg.get("analysis", {})
    merge = settings.get("merge", {})
    if "categories" in settings:
        names = [n for n in settings["categories"] if n not in (INCOME, OTHER) and n not in merge]
    else:
        totals = {}
        for r in rows:
            if r[3] and isinstance(r[1], (int, float)):
                c = merge.get(r[3], r[3])
                totals[c] = totals.get(c, 0) + r[1]
        names = sorted((c for c in totals if c not in (INCOME, OTHER, categories.UNCLASSIFIED)), key=lambda c: -totals[c])
        if categories.UNCLASSIFIED in totals:
            names.append(categories.UNCLASSIFIED)
    return [(n, [n, *(k for k, v in merge.items() if v == n)]) for n in names]


def quote(text):
    return '"' + str(text).replace('"', '""') + '"'


def col(i):
    """0 起算的欄號轉欄名:0→A、26→AA。"""
    name = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        name = chr(65 + r) + name
    return name


def layout(years, cols):
    """years:下拉選單的年份,預設選最後一年。月平均都除以「有支出的月份數」,收入還沒入帳的月份也算在內,三個平均才對得起來。
    回傳 {"cells": {(列, 欄): 值或公式}, "formats": [(列起, 列迄, 欄起, 欄迄, 種類)], "charts": [...]}。
    列、欄都從 0 起算,範圍含頭不含尾。"""
    year = years[-1]
    a, b, d, h = (f"INDIRECT(\"'\"&{YEAR_CELL}&\"'!{c}:{c}\")" for c in "ABDH")

    def spent(crit, dates):
        # 金額 − 有填自付那幾列的金額 + 自付
        return (f"(SUMIFS({b},{d},{crit}{dates})-SUMIFS({b},{d},{crit}{dates},{h},\"<>\")"
                f"+SUMIFS({h},{d},{crit}{dates}))")

    n = len(cols)
    other_c, total_c, income_c, balance_c, rate_c = n + 1, n + 2, n + 3, n + 4, n + 5
    first, last = FIRST_MONTH_ROW, FIRST_MONTH_ROW + 11  # 1-based 列號
    sum_row = last + 1
    cells = {
        (0, 0): "年份", (0, 1): year, (0, 3): "可選年份", (0, 4): years_text(years),
        (1, 0): "資料來源:B1 選的年份的工作表,公式自動更新。支出不含「收入」類別,退款(負數)會抵銷;"
                "「自付」欄(H)有填的列用自付金額,沒填的用原金額。沒有獨立欄位的類別算在「其他」。",
        (3, 0): "全年總支出", (3, 1): f"={col(total_c)}{sum_row}",
        (3, 3): "全年收入", (3, 4): f"={col(income_c)}{sum_row}",
        (4, 0): "月平均支出", (4, 1): "=IFERROR(B4/H6,0)",
        (3, 6): "月平均收入", (3, 7): "=IFERROR(E4/H6,0)",
        (4, 6): "月平均結餘", (4, 7): "=IFERROR(E5/H6,0)",
        (5, 6): "有資料的月份", (5, 7): f"=COUNTIF({col(total_c)}{first}:{col(total_c)}{last},\"<>0\")",
        (4, 3): "全年結餘", (4, 4): f"={col(balance_c)}{sum_row}",
        (5, 0): "交易筆數", (5, 1): f"=COUNTIFS({a},\"<>\",{d},\"<>{INCOME}\")-1",  # 扣掉標題列
        (5, 3): "儲蓄率", (5, 4): "=IFERROR(E5/E4,0)",
        (7, 0): "每月各類別支出",
    }
    header = ["月份", *(name for name, _ in cols), OTHER, "支出合計", INCOME, "結餘", "儲蓄率"]
    for c, text in enumerate(header):
        cells[(8, c)] = text
    for m in range(12):
        r = first + m  # 1-based
        dates = f",{a},\">=\"&$A{r},{a},\"<\"&EDATE($A{r},1)"
        cells[(r - 1, 0)] = f"=DATE(VALUE({YEAR_CELL}),{m + 1},1)"
        for c, (_, cats) in enumerate(cols, start=1):
            cells[(r - 1, c)] = "=" + "+".join(spent(quote(cat), dates) for cat in cats)
        cells[(r - 1, other_c)] = f"={col(total_c)}{r}-SUM(B{r}:{col(n)}{r})" if n else f"={col(total_c)}{r}"
        cells[(r - 1, total_c)] = "=" + spent(quote("<>" + INCOME), dates)
        cells[(r - 1, income_c)] = f"=SUMIFS({b},{d},{quote(INCOME)}{dates})"
        cells[(r - 1, balance_c)] = f"={col(income_c)}{r}-{col(total_c)}{r}"
        cells[(r - 1, rate_c)] = f"=IFERROR({col(balance_c)}{r}/{col(income_c)}{r},0)"
    cells[(sum_row - 1, 0)] = "合計"
    for c in range(1, balance_c + 1):
        cells[(sum_row - 1, c)] = f"=SUM({col(c)}{first}:{col(c)}{last})"
    cells[(sum_row - 1, rate_c)] = f"=IFERROR({col(balance_c)}{sum_row}/{col(income_c)}{sum_row},0)"

    top = sum_row + 1  # 0-based:合計下面空一列
    cells[(top, 0)] = "各類別全年"
    cells[(top + 1, 0)], cells[(top + 1, 1)], cells[(top + 1, 2)] = "類別", "金額", "佔比"
    names = [*(name for name, _ in cols), OTHER]
    start, end = top + 3, top + 2 + len(names)  # 1-based 第一列、最後一列
    for i, name in enumerate(names):
        r = start + i
        cells[(r - 1, 0)] = name
        cells[(r - 1, 1)] = f"={col(i + 1)}{sum_row}"
        cells[(r - 1, 2)] = f"=IFERROR(B{r}/SUM($B${start}:$B${end}),0)"

    width = rate_c + 1
    months = (8, sum_row - 1)  # 0-based,含標題列
    formats = [
        (0, 1, 0, 2, "title"),
        (3, 6, 0, 1, "bold"), (3, 6, 3, 4, "bold"), (3, 6, 6, 7, "bold"),
        (3, 6, 1, 2, "int"), (3, 5, 4, 5, "int"), (5, 6, 4, 5, "pct"), (3, 6, 7, 8, "int"),
        (7, 8, 0, 1, "bold"), (top, top + 1, 0, 1, "bold"),
        (8, 9, 0, width, "header"), (top + 1, top + 2, 0, 3, "header"),
        (9, sum_row - 1, 0, 1, "month"),
        (9, sum_row, 1, rate_c, "int"), (9, sum_row, rate_c, width, "pct"),
        (sum_row - 1, sum_row, 0, width, "bold"),
        (top + 2, end, 1, 2, "int"), (top + 2, end, 2, 3, "pct"),
    ]
    chart_row = end + 2
    charts = [
        {"kind": "stacked", "title": "每月支出(依類別)", "rows": months, "domain": 0,
         "series": list(range(1, other_c + 1)), "anchor": (chart_row, 0), "size": (900, 420)},
        {"kind": "pie", "title": "全年類別佔比", "rows": (top + 1, end), "domain": 0, "series": [1],
         "anchor": (chart_row, 10), "size": (520, 340)},
        {"kind": "combo", "title": "每月收入、支出與結餘", "rows": months, "domain": 0,
         "series": [income_c, total_c], "line": [balance_c], "anchor": (chart_row + 22, 0), "size": (900, 380)},
    ]
    return {"cells": cells, "formats": formats, "charts": charts, "width": width, "choices": ((0, 1), years)}


def ensure(store, cfg, rebuild=False):
    """沒有分析頁就建一張;已經有的,出現新類別或新年份才重建(補上欄位、選單);rebuild 時一律刪掉重建。
    舊版每年一張的「2026分析」順手刪掉。回傳建立或重建的工作表名稱。"""
    if cfg.get("analysis", {}).get("enabled", True) is False and not rebuild:
        return []
    existing = store.sheets()
    years = year_sheets(existing)
    if not years:
        return []
    for old in (f"{y}分析" for y in years):
        if old in existing:
            store.remove_sheet(old)
    cols = columns(cfg, [r for y in years for r in store.read(y)])
    if SHEET in existing:
        header = set(store.row(SHEET, HEADER_ROW))
        if not rebuild and all(n in header for n, _ in cols) and years_text(years) in store.row(SHEET, 1):
            return []
        store.remove_sheet(SHEET)
    store.add_analysis(SHEET, layout(years, cols))
    return [SHEET]
