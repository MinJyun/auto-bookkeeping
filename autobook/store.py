"""記帳資料寫到哪裡:本機 Excel 或 Google 試算表。兩者都是每年一個工作表,欄位見 HEADER。

列的格式一律是 [日期 YYYY-MM-DD, 金額, 商店, 類別, 來源, 備註, ID];ID 欄可能有多個 ID 以空白分隔
(國泰通知信列被帳單校正後會接上帳單 ID)。
"""
import datetime

from autobook import config

HEADER = ["日期", "金額", "商店", "類別", "來源", "備註", "ID"]
SHEET_HEADER = [*HEADER, "自付"]  # 自付:代墊或有補助時手動填自己實際負擔的金額,分析頁會用它
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")  # 試算表會當成公式的開頭
HEADER_COLOR = "E8EFF9"  # 分析頁標題列底色
NUMBER_FORMATS = {"int": ("NUMBER", "#,##0"), "pct": ("PERCENT", "0.0%"), "month": ("DATE", "yyyy-mm")}


def serial_to_iso(serial):
    """試算表的日期序號轉 YYYY-MM-DD。"""
    return (datetime.date(1899, 12, 30) + datetime.timedelta(days=serial)).isoformat()


def normalize(row):
    row = list(row) + [""] * (len(HEADER) - len(row))
    date = row[0]
    if isinstance(date, (int, float)):
        date = serial_to_iso(date)
    elif isinstance(date, (datetime.date, datetime.datetime)):
        date = date.strftime("%Y-%m-%d")
    return [date, *["" if v is None else v for v in row[1:6]], "" if row[6] is None else str(row[6])]


def open_store(cfg):
    out = cfg["output"]
    if out["type"] == "excel":
        return ExcelStore(config.path(cfg, out["path"]))
    if out["type"] == "google_sheet":
        return GoogleSheetStore(out["sheet_id"], config.path(cfg, out.get("service_account", "service_account.json")))
    raise SystemExit(f"[output] type 只能是 excel 或 google_sheet,不是「{out['type']}」")


class ExcelStore:
    def __init__(self, path):
        import openpyxl
        self.path = path
        if path.exists():
            self.book = openpyxl.load_workbook(path)
        else:
            self.book = openpyxl.Workbook()
            self.book.remove(self.book.active)

    def sheets(self):
        return set(self.book.sheetnames)

    def read(self, year):
        if year not in self.book.sheetnames:
            return []
        return [normalize(r) for r in self.book[year].iter_rows(min_row=2, max_col=len(HEADER), values_only=True)
                if any(v not in (None, "") for v in r)]

    def append(self, year, rows):
        if year not in self.book.sheetnames:
            sheet = self.book.create_sheet(year)
            sheet.append(SHEET_HEADER)
            sheet.freeze_panes = "A2"  # 凍結標題列
        sheet = self.book[year]
        for row in rows:
            i = sheet.max_row + 1
            self.write(sheet, i, row)
            sheet.cell(i, 1).number_format = "yyyy-mm-dd"

    def update(self, updates):
        """updates:[(年, 工作表列號, 列)]。"""
        for year, i, row in updates:
            self.write(self.book[year], i, row)

    def remove_sheet(self, name):
        self.book.remove(self.book[name])

    def row(self, name, i):
        """工作表第 i 列(1 起算)的值。"""
        return [v for v in next(self.book[name].iter_rows(min_row=i, max_row=i, values_only=True)) if v is not None]

    def add_analysis(self, name, lay):
        """把 analysis.layout() 的版面畫成工作表。公式在 Excel 開檔時才計算。"""
        from autobook.analysis import col
        from openpyxl.chart import BarChart, LineChart, PieChart, Reference
        from openpyxl.styles import Font, PatternFill
        ws = self.book.create_sheet(name)
        for (r, c), v in lay["cells"].items():
            ws.cell(r + 1, c + 1, v)
        for r0, r1, c0, c1, kind in lay["formats"]:
            for r in range(r0, r1):
                for c in range(c0, c1):
                    cell = ws.cell(r + 1, c + 1)
                    if kind == "title":
                        cell.font = Font(bold=True, size=16)
                    elif kind in ("bold", "header"):
                        cell.font = Font(bold=True)
                        if kind == "header":
                            cell.fill = PatternFill("solid", fgColor=HEADER_COLOR)
                    else:
                        cell.number_format = NUMBER_FORMATS[kind][1]
        ws.column_dimensions["A"].width = 20
        from openpyxl.worksheet.datavalidation import DataValidation
        (r, c), years = lay["choices"]
        dv = DataValidation(type="list", formula1='"' + ",".join(years) + '"', allow_blank=False)
        ws.add_data_validation(dv)
        dv.add(f"{col(c)}{r + 1}")

        def ref(c, r0, r1):
            return Reference(ws, min_col=c + 1, min_row=r0 + 1, max_row=r1)

        for spec in lay["charts"]:
            r0, r1 = spec["rows"]
            if spec["kind"] == "pie":
                chart = PieChart()
            else:
                chart = BarChart()
                chart.type = "col"
                if spec["kind"] == "stacked":
                    chart.grouping, chart.overlap = "stacked", 100
            for c in spec["series"]:
                chart.add_data(ref(c, r0, r1), titles_from_data=True)
            if spec.get("line"):
                line = LineChart()
                for c in spec["line"]:
                    line.add_data(ref(c, r0, r1), titles_from_data=True)
                line.set_categories(ref(spec["domain"], r0 + 1, r1))
                chart += line
            chart.set_categories(ref(spec["domain"], r0 + 1, r1))
            chart.title = spec["title"]
            chart.width, chart.height = (px / 38 for px in spec["size"])  # 公分
            row, column = spec["anchor"]
            ws.add_chart(chart, f"{col(column)}{row + 1}")

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.book.save(self.path)
        except PermissionError:
            raise SystemExit(f"寫不進 {self.path},檔案可能正在 Excel 裡開著,關掉後再跑一次")

    @classmethod
    def write(cls, sheet, i, row):
        """寫一列。商店、備註等來自信件和發票,= + - @ 開頭的一律存成文字,不讓 Excel 當公式執行。
        用 Excel 自己的「文字」標記(等同手動在前面打 '),讀回來仍是原文,不影響去重與合併。"""
        for col, v in enumerate(cls.cells(row), start=1):
            cell = sheet.cell(i, col, v)
            risky = isinstance(v, str) and v.startswith(FORMULA_PREFIXES)
            if risky:
                cell.data_type = "s"  # openpyxl 看到 = 開頭會自動設成公式
            if risky or cell.quotePrefix:  # 舊標記在內容換掉後要清掉
                cell.quotePrefix = risky

    @staticmethod
    def cells(row):
        return [datetime.date.fromisoformat(row[0]), *row[1:]]


class GoogleSheetStore:
    def __init__(self, sheet_id, service_account):
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2.service_account import Credentials
        self.api = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}"
        self.session = AuthorizedSession(Credentials.from_service_account_file(
            str(service_account), scopes=["https://www.googleapis.com/auth/spreadsheets"]))

    def sheets(self):
        resp = self.session.get(self.api, params={"fields": "sheets.properties.title"})
        resp.raise_for_status()
        return {s["properties"]["title"] for s in resp.json()["sheets"]}

    def read(self, year):
        resp = self.session.get(f"{self.api}/values/{year}!A2:G", params={"valueRenderOption": "UNFORMATTED_VALUE"})
        if not resp.ok:  # 工作表不存在
            return []
        return [normalize(r) for r in resp.json().get("values", [])]

    def append(self, year, rows):
        if year not in self.sheets():
            self.session.post(f"{self.api}:batchUpdate", json={"requests": [{"addSheet": {"properties": {
                "title": year, "gridProperties": {"frozenRowCount": 1}}}}]}  # 凍結標題列
                              ).raise_for_status()
            rows = [SHEET_HEADER] + rows
        self.session.post(f"{self.api}/values/{year}!A:G:append",
                          params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                          json={"values": [self.cells(r) if r is not SHEET_HEADER else r for r in rows]}
                          ).raise_for_status()

    def update(self, updates):
        self.session.post(f"{self.api}/values:batchUpdate", json={"valueInputOption": "USER_ENTERED", "data": [
            {"range": f"{year}!A{i}:G{i}", "values": [self.cells(row)]} for year, i, row in updates]}).raise_for_status()

    def row(self, name, i):
        resp = self.session.get(f"{self.api}/values/'{name}'!{i}:{i}")
        resp.raise_for_status()
        return (resp.json().get("values") or [[]])[0]

    def remove_sheet(self, name):
        resp = self.session.get(self.api, params={"fields": "sheets.properties(title,sheetId)"})
        resp.raise_for_status()
        sheet_id = next(s["properties"]["sheetId"] for s in resp.json()["sheets"] if s["properties"]["title"] == name)
        self.session.post(f"{self.api}:batchUpdate", json={"requests": [{"deleteSheet": {"sheetId": sheet_id}}]}
                          ).raise_for_status()

    def add_analysis(self, name, lay):
        """把 analysis.layout() 的版面畫成工作表(公式、格式、圖表)。"""
        resp = self.session.post(f"{self.api}:batchUpdate", json={"requests": [{"addSheet": {"properties": {
            "title": name, "gridProperties": {"columnCount": max(26, lay["width"])}}}}]})
        resp.raise_for_status()
        sheet_id = resp.json()["replies"][0]["addSheet"]["properties"]["sheetId"]
        height = max(r for r, _ in lay["cells"]) + 1
        grid = [[""] * lay["width"] for _ in range(height)]
        for (r, c), v in lay["cells"].items():
            grid[r][c] = v if str(v).startswith("=") else f"'{v}"  # 類別名稱一律當文字
        self.session.put(f"{self.api}/values/'{name}'!A1", params={"valueInputOption": "USER_ENTERED"},
                         json={"values": grid}).raise_for_status()

        def grid_range(r0, r1, c0, c1):
            return {"sheetId": sheet_id, "startRowIndex": r0, "endRowIndex": r1,
                    "startColumnIndex": c0, "endColumnIndex": c1}

        styles = {
            "title": ({"textFormat": {"bold": True, "fontSize": 16}}, "userEnteredFormat.textFormat"),
            "bold": ({"textFormat": {"bold": True}}, "userEnteredFormat.textFormat.bold"),
            "header": ({"textFormat": {"bold": True}, "backgroundColor": {
                k: int(HEADER_COLOR[i:i + 2], 16) / 255 for k, i in (("red", 0), ("green", 2), ("blue", 4))}},
                "userEnteredFormat(textFormat.bold,backgroundColor)"),
            **{k: ({"numberFormat": {"type": t, "pattern": p}}, "userEnteredFormat.numberFormat")
               for k, (t, p) in NUMBER_FORMATS.items()},
        }
        requests = [{"repeatCell": {"range": grid_range(*f[:4]), "cell": {"userEnteredFormat": styles[f[4]][0]},
                                    "fields": styles[f[4]][1]}} for f in lay["formats"]]
        (r, c), years = lay["choices"]
        requests.append({"setDataValidation": {"range": grid_range(r, r + 1, c, c + 1), "rule": {
            "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": y} for y in years]},
            "showCustomUi": True, "strict": True}}})
        requests.append({"updateDimensionProperties": {"range": {"sheetId": sheet_id, "dimension": "COLUMNS",
                         "startIndex": 0, "endIndex": 1}, "properties": {"pixelSize": 160}, "fields": "pixelSize"}})
        for spec in lay["charts"]:
            r0, r1 = spec["rows"]

            def source(c):
                return {"sourceRange": {"sources": [grid_range(r0, r1, c, c + 1)]}}

            if spec["kind"] == "pie":
                chart = {"pieChart": {"legendPosition": "RIGHT_LEGEND", "domain": source(spec["domain"]),
                                      "series": source(spec["series"][0])}}
            else:
                series = [{"series": source(c), "targetAxis": "LEFT_AXIS", "type": "COLUMN"} for c in spec["series"]]
                series += [{"series": source(c), "targetAxis": "LEFT_AXIS", "type": "LINE"} for c in spec.get("line", [])]
                chart = {"basicChart": {
                    "chartType": "COMBO" if spec.get("line") else "COLUMN", "headerCount": 1,
                    "legendPosition": "RIGHT_LEGEND" if spec["kind"] == "stacked" else "BOTTOM_LEGEND",
                    "axis": [{"position": "BOTTOM_AXIS", "title": "月份"}, {"position": "LEFT_AXIS", "title": "金額"}],
                    "domains": [{"domain": source(spec["domain"])}], "series": series,
                    **({"stackedType": "STACKED"} if spec["kind"] == "stacked" else {})}}
            row, column = spec["anchor"]
            width, height = spec["size"]
            requests.append({"addChart": {"chart": {"spec": {"title": spec["title"], **chart}, "position": {
                "overlayPosition": {"anchorCell": {"sheetId": sheet_id, "rowIndex": row, "columnIndex": column},
                                    "widthPixels": width, "heightPixels": height}}}}})
        self.session.post(f"{self.api}:batchUpdate", json={"requests": requests}).raise_for_status()

    def save(self):
        pass

    @staticmethod
    def cells(row):
        """USER_ENTERED 讓日期、金額照型別存;文字欄前加 ' 強制存成文字(否則「13:01」會變時間)。"""
        return row[:2] + [f"'{v}" if v != "" else "" for v in row[2:]]
