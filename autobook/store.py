"""記帳資料寫到哪裡:本機 Excel 或 Google 試算表。兩者都是每年一個工作表,欄位見 HEADER。

列的格式一律是 [日期 YYYY-MM-DD, 金額, 商店, 類別, 來源, 備註, ID];ID 欄可能有多個 ID 以空白分隔
(國泰通知信列被帳單校正後會接上帳單 ID)。
"""
import datetime

from autobook import config

HEADER = ["日期", "金額", "商店", "類別", "來源", "備註", "ID"]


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

    def years(self):
        return set(self.book.sheetnames)

    def read(self, year):
        if year not in self.book.sheetnames:
            return []
        return [normalize(r) for r in self.book[year].iter_rows(min_row=2, max_col=len(HEADER), values_only=True)
                if any(v not in (None, "") for v in r)]

    def append(self, year, rows):
        if year not in self.book.sheetnames:
            self.book.create_sheet(year).append(HEADER)
        sheet = self.book[year]
        for row in rows:
            sheet.append(self.cells(row))
            sheet.cell(sheet.max_row, 1).number_format = "yyyy-mm-dd"

    def update(self, updates):
        """updates:[(年, 工作表列號, 列)]。"""
        for year, i, row in updates:
            for col, v in enumerate(self.cells(row), start=1):
                self.book[year].cell(i, col, v)

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.book.save(self.path)
        except PermissionError:
            raise SystemExit(f"寫不進 {self.path},檔案可能正在 Excel 裡開著,關掉後再跑一次")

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

    def years(self):
        resp = self.session.get(self.api, params={"fields": "sheets.properties.title"})
        resp.raise_for_status()
        return {s["properties"]["title"] for s in resp.json()["sheets"]}

    def read(self, year):
        resp = self.session.get(f"{self.api}/values/{year}!A2:G", params={"valueRenderOption": "UNFORMATTED_VALUE"})
        if not resp.ok:  # 工作表不存在
            return []
        return [normalize(r) for r in resp.json().get("values", [])]

    def append(self, year, rows):
        if year not in self.years():
            self.session.post(f"{self.api}:batchUpdate", json={"requests": [{"addSheet": {"properties": {"title": year}}}]}
                              ).raise_for_status()
            rows = [HEADER] + rows
        self.session.post(f"{self.api}/values/{year}!A:G:append",
                          params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                          json={"values": [self.cells(r) if r is not HEADER else r for r in rows]}).raise_for_status()

    def update(self, updates):
        self.session.post(f"{self.api}/values:batchUpdate", json={"valueInputOption": "USER_ENTERED", "data": [
            {"range": f"{year}!A{i}:G{i}", "values": [self.cells(row)]} for year, i, row in updates]}).raise_for_status()

    def save(self):
        pass

    @staticmethod
    def cells(row):
        """USER_ENTERED 讓日期、金額照型別存;文字欄前加 ' 強制存成文字(否則「13:01」會變時間)。"""
        return row[:2] + [f"'{v}" if v != "" else "" for v in row[2:]]
