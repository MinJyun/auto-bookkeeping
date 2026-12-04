# auto-bookkeeping

每天自動從 Gmail 讀信用卡帳單、消費通知與銀行對帳單 PDF,解析成一筆筆交易寫進 Google Sheet 記帳表;每月月底再把各帳戶餘額填進淨值表。用來取代手動在記帳 app 一筆一筆輸入。

## 功能

- **記帳**:IMAP 讀 Gmail → 解密 PDF 附件或解析通知信 HTML → 分類 → 去重後寫入 Google Sheet(依年份分頁)
  - 信用卡:台新、國泰(即時消費通知 + 月帳單)、中信
  - 銀行:彰銀綜合對帳單(薪資、利息、繳費)、中信對帳單(貸款還款)
- **淨值表**:月底自動填一列
  - 銀行與期貨帳戶:各家月對帳單的月底餘額
  - 證券:讀另一個專案每天寫入 Sheet 的「每日總覽」分頁,股票淨值 = 帳戶總值 − 現金
  - 信用卡可用額度:額度 − 月底已占用額度(由當月與下月帳單推算,見下方設計重點)
- **排程**:launchd 每天執行,輸出寫 `logs/`,失敗時跳 macOS 通知

## 架構

```
Gmail (IMAP, 唯讀)
  ├─ cathay.py        國泰消費通知信(HTML)
  ├─ cathay_bill.py   國泰信用卡帳單 PDF
  ├─ taishin.py       台新信用卡帳單 PDF(也提供 pdftotext 與 .env 共用函式)
  ├─ ctbc_card.py     中信信用卡帳單 PDF(文字層 + macOS Vision OCR)
  ├─ ctbc.py          中信銀行對帳單 PDF
  └─ chb.py           彰銀綜合對帳單 PDF
        │
        ▼
  categories.py       商店名稱 → 類別
        │
        ▼
  main.py             彙整、去重、國泰通知信與帳單對帳,寫入記帳表
  networth.py         月底帳戶餘額與信用卡可用額度,寫入淨值表
  overview.py         讀記帳表、淨值表,輸出總覽 JSON(只讀)
  run_daily.sh        依序跑 main.py、networth.py(launchd 每日觸發)
  gmail.py            IMAP 連線與搜尋
```

每家銀行一個解析模組,都是「PDF 文字 → 交易列表 + 帳單上的合計」的純函式,方便單獨測試與除錯;每個模組也能單獨執行,印出解析結果與驗算。

## 設計重點

- **用帳單自己的合計驗算**:解析出的明細合計必須等於帳單上的「本期新增款項」或「正卡本期消費」,不符就整份略過並回報錯誤,不寫入半套資料。彰銀對帳單則驗算每列餘額的連續性與存款總計。
- **冪等寫入**:每筆交易有穩定 ID(`來源:日期 unix 秒:金額:入帳日+商店短雜湊`),寫入前比對 Sheet 既有 ID,重跑不會重複記。同一份帳單裡完全相同的兩筆(例如同天買兩張同價車票),第二筆起加 `#2`。
- **通知信先記、帳單為準**:國泰的即時消費通知先寫入;月帳單出來後找回對應列(日期差 1 天內、國內同額、國外差 5% 內),把金額換成實際請款(含國外交易手續費),保留使用者手動改過的類別。
- **抽不出中文的 PDF 用 OCR 補**:中信 PDF 的中文是 Type 3 字型、沒有 Unicode 對照。日期、金額從文字層讀(準確),商店名稱用 macOS Vision OCR 讀頁面圖片,再依每列的日期對齊回去;OCR 漏列時往後找日期相符的列。因為 OCR 可能有錯字,這家的 ID 改用入帳日 + 卡號雜湊,不依賴商店名稱。
- **信用卡可用額度的推算**:帳單只給結帳日的數字,但月底前已刷、尚未結帳的消費也占額度。月底已占用 = 當月應繳 + 下月帳單裡消費日 ≤ 月底的明細(含繳款),並以「當月應繳 + 下月全部明細 = 下月應繳」驗算,對不上就不填。
- **不洩漏機密**:`pdftotext` 失敗時不用 `check=True`,避免例外訊息印出含 PDF 密碼的整行指令;帳號、Sheet ID 等個人設定都放 `.env`,不進版本控制。
- **`--dry-run`**:只印出將新增或更新的列,不寫入。

## 安裝與執行

需要 macOS(中信帳單的 OCR 用 Vision framework)、[uv](https://docs.astral.sh/uv/)、poppler(`brew install poppler`,提供 `pdftotext`、`pdftoppm`)。

1. `cp .env.example .env`,填入 PDF 密碼、Gmail 帳號與[應用程式密碼](https://support.google.com/accounts/answer/185833)、兩份 Sheet 的 ID。
2. 建立 Google Cloud 服務帳戶、開啟 Sheets API,金鑰存成 `service_account.json`,並把兩份 Sheet 共用給該服務帳戶。
3. 執行:

```sh
DEPS="--with google-auth --with requests --with pyobjc-framework-Vision --with pyobjc-framework-Quartz"
uv run --no-project $DEPS python main.py 2026-10-01 --dry-run   # 從指定日期回補,先看結果
uv run --no-project $DEPS python main.py                        # 預設讀最近 40 天
uv run --no-project $DEPS python networth.py 2026-11 --dry-run  # 填某個月的淨值表
uv run --no-project $DEPS python overview.py --out snapshot.json  # 輸出總覽 JSON
```

每日排程:用 launchd 定時執行 `run_daily.sh`。

## 測試

```sh
uv run --no-project --with pytest --with google-auth --with requests python -m pytest
```

測試只測解析器與計算邏輯的純函式,不連 Gmail、Google Sheets,也不跑 OCR;帳單內容全是手寫的假資料,版面模仿 `pdftotext -layout` 的輸出。涵蓋:各家帳單的筆數與金額、國外交易手續費合併、折行明細、分期款標記、跨年日期、餘額驗算失敗、OCR 漏列時的對齊、去重 ID 的穩定性與 `#2` 規則、分類規則順序、信用卡占用額度驗算式。
