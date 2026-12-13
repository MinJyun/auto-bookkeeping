# 自動記帳

每天從 Gmail 讀信用卡帳單、消費通知與銀行對帳單,解析後寫進 Excel 或 Google 試算表。程式在 `autobook/` 套件,別人也能裝來用;`networth.py`、`overview.py` 是作者自用的淨值表腳本。

- 個人設定(PDF 密碼、Gmail 帳號、Sheet ID 等)放 `config.toml`,格式見 `config.example.toml`;Google 服務帳戶金鑰放 `service_account.json`。兩者都不進 git。
- 詳細做法與個人資料寫在 `CLAUDE.local.md`(不進 git)。
- 程式碼、註解與 commit 裡不要寫入帳號、金額、Sheet ID、Email 等個人資料。
- 執行:`uv run autobook run [起始日] [--dry-run]`;淨值表用 `uv run python networth.py [YYYY-MM] [--dry-run]`。每日排程見 `run_daily.sh`。
- 不要把只有作者用得到的規則寫死在 `autobook/` 裡,要做成設定(`config.toml`)。
- 電子發票透過發票存摺的 MCP 服務(`autobook/einvoice.py`,直接打 HTTP,不經 AI);和刷卡紀錄的合併規則在 `autobook/run.py` 的 `merge`。
- PDF 用系統的 `pdftotext`、`pdftoppm`(Homebrew poppler)解;中信 PDF 的中文要用 macOS Vision OCR。
- 測試:`uv run --group dev pytest`。fixture 只能用手寫的假帳單文字,不可放真實帳單、商店明細或金額。
