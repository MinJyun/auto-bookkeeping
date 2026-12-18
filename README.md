# auto-bookkeeping

每天自動從 Gmail 讀信用卡帳單、消費通知與銀行對帳單 PDF,解析成一筆筆交易寫進本機 Excel 或 Google 試算表。用來取代手動在記帳 app 一筆一筆輸入。設定好 `config.toml` 就能用。

(作者另有月底自動填淨值表的 `networth.py`,綁著自己的試算表欄位,只供參考。)

## 功能

- **記帳**:IMAP 讀 Gmail → 解密 PDF 附件或解析通知信 HTML → 分類 → 去重後寫入 Excel 或 Google 試算表(每年一個工作表)
  - 信用卡:台新、國泰(即時消費通知 + 月帳單)、中信、聯邦
  - 銀行:彰銀綜合對帳單(薪資、利息、繳費)、中信對帳單(貸款還款)
  - 存款帳戶(綜合對帳單):國泰、台新、玉山、富邦、New New Bank、兆豐。薪資、利息、配息記收入,轉帳給別人、繳費、金融卡刷卡記支出;
    繳卡費、ATM 提款、證券交割、自己帳戶互轉(各行一出一入同金額)不記。國泰對帳單要自己從網銀下載到資料夾
  - 電子發票(選用):透過「發票存摺」App 的 MCP 服務讀手機條碼歸戶的發票,補上付現、行動支付的消費與品項明細
- **分析頁**:每年自動建一張「2026分析」:全年支出、收入、結餘、儲蓄率,每月各類別支出,各類別全年佔比,外加三張圖。全是公式,記帳表改了會跟著更新
- **淨值表**(作者自用):月底自動填一列
  - 銀行與期貨帳戶:各家月對帳單的月底餘額
  - 證券:讀另一個專案每天寫入 Sheet 的「每日總覽」分頁,股票淨值 = 帳戶總值 − 現金
  - 信用卡可用額度:額度 − 月底已占用額度(由當月與下月帳單推算,見下方設計重點)
- **排程**:launchd 每天執行,輸出寫 `logs/`,失敗時跳 macOS 通知

## 架構

```
Gmail (IMAP, 唯讀)                    autobook/gmail.py
  │
  ▼
autobook/banks/   每家銀行一個解析器(PDF 文字 → 交易列表 + 帳單合計)
  ├─ cathay.py        國泰消費通知信(HTML)
  ├─ cathay_bill.py   國泰信用卡帳單 PDF
  ├─ taishin.py       台新信用卡帳單 PDF
  ├─ ctbc_card.py     中信信用卡帳單 PDF(文字層 + macOS Vision OCR)
  ├─ ctbc.py          中信銀行對帳單 PDF
  ├─ chb.py           彰銀綜合對帳單 PDF
  ├─ ubot_card.py     聯邦信用卡帳單 PDF
  └─ deposit.py       各銀行存款對帳單(綜合對帳單)的活存明細,用餘額驗算
autobook/einvoice.py  電子發票(發票存摺 MCP,HTTP JSON-RPC,不經 AI)
  │
  ▼
autobook/sources.py   找信、驗算、轉成記帳列(含分類 categories.py、去重 ID)
  │
  ▼
autobook/run.py       去重、國泰通知信與帳單對帳、發票與刷卡紀錄合併
  │
  ▼
autobook/store.py     Excel(openpyxl)或 Google 試算表
autobook/analysis.py  每年的分析頁版面(公式、格式、圖表),由 store.py 畫出

autobook/config.py    讀 config.toml
autobook/cli.py       autobook init / run / schedule / analysis 指令
autobook/setup.py     問答式建立設定檔
autobook/schedule.py  每日排程(launchd、工作排程器)
networth.py           (作者自用)月底帳戶餘額與信用卡可用額度,寫入淨值表
overview.py           (作者自用)讀記帳表、淨值表,輸出總覽 JSON
run_daily.sh          (作者自用)launchd 每日依序跑記帳與淨值表
```

解析器都是純函式,方便單獨測試與除錯;每個也能單獨執行(`python -m autobook.banks.taishin 帳單.pdf`),印出解析結果與驗算。輸出端只有讀列、新增、更新三個動作,所以 Excel 與 Google 試算表共用同一套去重與對帳邏輯。

## 設計重點

- **用帳單自己的合計驗算**:解析出的明細合計必須等於帳單上的「本期新增款項」或「正卡本期消費」,不符就整份略過並回報錯誤,不寫入半套資料。彰銀對帳單則驗算每列餘額的連續性與存款總計。
- **冪等寫入**:每筆交易有穩定 ID(`來源:日期 unix 秒:金額:入帳日+商店短雜湊`),寫入前比對 Sheet 既有 ID,重跑不會重複記。同一份帳單裡完全相同的兩筆(例如同天買兩張同價車票),第二筆起加 `#2`。
- **通知信先記、帳單為準**:國泰的即時消費通知先寫入;月帳單出來後找回對應列(日期差 1 天內、國內同額、國外差 5% 內),把金額換成實際請款(含國外交易手續費),保留使用者手動改過的類別。
- **發票和刷卡合併成一列**:同一筆消費會同時有發票和刷卡紀錄。金額相同、日期差 1 天內就合併,ID 欄接上兩邊的 ID。發票通常比帳單早到,先記成一列;帳單進來後併進那列,商店名稱、品項用發票的。發票存摺偶爾會重複回傳同一張發票,一律以發票號碼去重。
- **發票依品項金額分類**:每個品項各自比對關鍵字,取金額最多的類別。便利商店只買一瓶綠茶算飲品,漢堡套餐附的紅茶不會讓整筆變飲品;「茶葉蛋」「烏龍麵」這類例外先比對。品項都分不出來才看店名。
- **抽不出中文的 PDF 用 OCR 補**:中信 PDF 的中文是 Type 3 字型、沒有 Unicode 對照。日期、金額從文字層讀(準確),商店名稱用 macOS Vision OCR 讀頁面圖片,再依每列的日期對齊回去;OCR 漏列時往後找日期相符的列。因為 OCR 可能有錯字,這家的 ID 改用入帳日 + 卡號雜湊,不依賴商店名稱。
- **信用卡可用額度的推算**:帳單只給結帳日的數字,但月底前已刷、尚未結帳的消費也占額度。月底已占用 = 當月應繳 + 下月帳單裡消費日 ≤ 月底的明細(含繳款),並以「當月應繳 + 下月全部明細 = 下月應繳」驗算,對不上就不填。
- **不洩漏機密**:`pdftotext` 失敗時不用 `check=True`,避免例外訊息印出含 PDF 密碼的整行指令;密碼、帳號、試算表 ID 等個人設定都放 `config.toml`,不進版本控制。
- **`--dry-run`**:只印出將新增或更新的列,不寫入。

## 安裝與執行

> 不熟終端機的話,看一步一步的 [試用說明](docs/試用說明.md)。

需要 [uv](https://docs.astral.sh/uv/) 與 poppler(提供 `pdftotext`、`pdftoppm`):

- macOS:`brew install poppler`
- Windows:`winget install oschwartz10612.Poppler`(或 `scoop install poppler`),確認 `pdftotext` 在 PATH 裡。中信卡帳單的商店名稱靠 macOS OCR,在 Windows 會留空、分類成「未分類」。

1. 安裝:`uv tool install git+https://github.com/MinJyun/auto-bookkeeping`
2. 設定:`autobook init`,依問答填 Gmail 帳號、[應用程式密碼](https://support.google.com/accounts/answer/185833)、要讀的銀行與各家 PDF 密碼(電子發票則是填發票存摺 App「個人設定 → 隱私與通知 → 我的金鑰」建立的金鑰,最長 180 天,到期前 14 天會提醒),寫完會試登入 Gmail。設定檔存在使用者設定目錄(macOS `~/Library/Application Support/autobook/`、Windows `%APPDATA%\autobook\`),之後要改直接編輯,欄位說明見 [`config.example.toml`](config.example.toml)。
3. 試跑:

```sh
autobook run 2026-10-01 --dry-run   # 從指定日期的信開始,只印出結果不寫入
autobook run                        # 預設讀最近 40 天的信
```

4. 每天自動跑:`autobook schedule`(預設 22:00,`--time 07:30` 改時間,`--remove` 取消)。macOS 用 launchd,電腦睡著錯過的會在醒來後補跑;Windows 用工作排程器。輸出寫在設定目錄的 `autobook.log`。錯過幾天也沒關係,每次都讀最近 40 天的信,已記過的不會重複寫入。

預設寫進 `~/Documents/記帳.xlsx`(執行時 Excel 檔不能開著)。要寫進 Google 試算表:建立 Google Cloud 服務帳戶、開啟 Sheets API、金鑰存成 `service_account.json`,把試算表共用給該服務帳戶,`autobook init` 時選 Google 試算表。

## 記帳表格式與分類

每年一個工作表,欄位是:日期、金額、商店、類別、來源、備註、ID。收入也記正數,靠類別「收入」區分;ID 用來去重,不要改。同一筆消費有兩個來源時(例如發票 + 信用卡),來源欄記成「發票+台新」,ID 欄放兩邊的 ID。

類別依序判斷:

1. 訂閱服務(Spotify、Apple 等)→ 3C;國外刷卡 → 旅遊
2. 你在 `config.toml` 的 `[categories]` 自訂的關鍵字
3. 內建關鍵字(`autobook/categories.py`),發票會先看品項
4. 國泰通知信自帶的消費類別
5. 都對不上 → 「未分類」,執行時以 ⚠️ 標出

看到「未分類」或分錯的,直接在試算表改類別即可,之後重跑不會被蓋掉。同一家店常出現的話,加一條自訂規則,以後自動分:

```toml
[categories]
"健身" = "運動"     # 商店名稱或發票品項含「健身」→ 運動
"紅包" = "禮物"
```

### 自付欄與分析頁

新建的年度工作表多一欄 H「自付」(舊的工作表可以自己在 H1 加)。幫別人代墊、公司會補助的消費,在自付填自己實際負擔的金額(全額報帳就填 0);沒填就算全額。要改回全額,把格子清空(Delete),不要填空字串。

`autobook run` 寫入資料後,該年還沒有分析頁就建一張「年份分析」:

- 摘要:全年總支出、收入、結餘,月平均支出、收入、結餘(除以有支出的月份數),交易筆數、儲蓄率
- 每月各類別支出、支出合計、收入、結餘、儲蓄率;最下面是各類別全年金額與佔比
- 圖表:每月支出(依類別堆疊)、全年類別佔比、每月收入、支出與結餘

支出是「收入」以外的所有類別,退款(負數)會抵銷。類別欄位是今年出現過的類別(花最多的在前),類別寫「其他」的算在「其他」欄,總額不會漏。之後出現新類別,下次執行會自動重建分析頁補上欄位,所以不要在分析頁上手動改東西。想立刻重建(例如重排順序),跑 `autobook analysis`(預設今年,也可以指定 `autobook analysis 2025`)。

```toml
[analysis]
# enabled = false              # 不要自動建分析頁
# categories = ["食物", "交通"]  # 自訂類別欄位與順序
[analysis.merge]
"飲品" = "食物"                  # 飲品併進食物那欄
```

## 測試

```sh
uv run --group dev pytest
```

測試不連 Gmail、Google 試算表,也不跑 OCR;帳單內容全是手寫的假資料,版面模仿 `pdftotext -layout` 的輸出。涵蓋:各家帳單的筆數與金額、國外交易手續費合併、折行明細、分期款標記、跨年日期、餘額驗算失敗、OCR 漏列時的對齊、去重 ID 的穩定性與 `#2` 規則、分類規則順序與自訂分類、發票品項金額加權分類、Excel 去重寫入與國泰帳單校正、分析頁的類別欄位與公式、發票期別換算與去重、發票和刷卡紀錄雙向合併、設定檔檢查、問答產生的設定檔能被正確讀回(含特殊字元密碼)、排程檔內容、信用卡占用額度驗算式。
