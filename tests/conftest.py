"""測試不碰真的 Gmail、Google Sheets、OCR。

main.py、networth.py 在 import 時會讀 .env(Sheet ID 等),所以把 load_env 預設路徑換成一份假的 .env。
"""
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
Path(_tmp, ".env").write_text(
    "GMAIL_USER=test@example.com\nGMAIL_APP_PASSWORD=x\n"
    "BOOKKEEPING_SHEET_ID=fake-bookkeeping\nNETWORTH_SHEET_ID=fake-networth\n"
    "CHB_TRAVEL_FUND_NOTE=99999999999999999999\n"
    "TAISHIN_PDF_PASSWORD=x\nCTBC_PDF_PASSWORD=x\n"
)
import taishin  # noqa: E402

taishin.load_env.__defaults__ = (str(Path(_tmp, ".env")),)
