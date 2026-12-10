"""測試不碰真的 Gmail、Google 試算表、OCR。

networth.py 在 import 時會讀設定檔(Sheet ID 等),所以用環境變數指向一份假的 config.toml。
"""
import os
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
Path(_tmp, "config.toml").write_text("""
[gmail]
user = "test@example.com"
app_password = "x"

[output]
type = "google_sheet"
sheet_id = "fake-bookkeeping"

[networth]
sheet_id = "fake-networth"
pdf_password = "x"

[banks.taishin_card]
pdf_password = "x"
""", encoding="utf-8")
os.environ["AUTOBOOK_CONFIG"] = str(Path(_tmp, "config.toml"))
