# 自動記帳

每天從 Gmail 讀信用卡帳單、消費通知與銀行對帳單,解析後寫進 Google Sheet(記帳表、淨值表)。

- 個人設定(PDF 密碼、Gmail 帳號、Sheet ID 等)放 `.env`,格式見 `.env.example`;Google 服務帳戶金鑰放 `service_account.json`。兩者都不進 git。
- 詳細做法與個人資料寫在 `CLAUDE.local.md`(不進 git)。
- 程式碼、註解與 commit 裡不要寫入帳號、金額、Sheet ID、Email 等個人資料。
- 執行:`uv run --no-project --with google-auth --with requests --with pyobjc-framework-Vision --with pyobjc-framework-Quartz python main.py [起始日] [--dry-run]`;淨值表用 `networth.py`。每日排程見 `run_daily.sh`。
- PDF 用系統的 `pdftotext`、`pdftoppm`(Homebrew poppler)解;中信 PDF 的中文要用 macOS Vision OCR。
- 測試:`uv run --no-project --with pytest --with google-auth --with requests python -m pytest`。fixture 只能用手寫的假帳單文字,不可放真實帳單、商店明細或金額。
