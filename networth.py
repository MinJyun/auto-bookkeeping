"""每月月底的帳戶餘額填進「淨值表」的「淨值記錄表」分頁。

用法: python3 networth.py [YYYY-MM] [--dry-run]    (不給月份 = 上個月;月底當天 = 當月)

一個月一列,日期是月底。只寫下面 VALUES 會算的欄位,其他欄位(電子支付、身上現金、房產價值、
信用卡額度…)新增列時從上一列複製過來,留給使用者手動改。
資料都要等下個月對帳單寄來才齊,每天重跑會把已經拿得到的欄位補上(重跑結果相同)。

- 銀行:各家月對帳單的月底餘額
- 玉山、元富證券:marketbot 寫的「每日總覽」分頁,取當月最後一天;股票淨值 = 帳戶總值 − 現金
  (帳戶總值 = 持股市值 + 現金 + 未交割 − 融資)
- 永豐期貨:月對帳單的權益總值
- 信用卡可用額度 = 額度 − 月底已占用額度。已占用 = 當月帳單應繳總額 + 下月帳單裡消費日 ≤ 月底的
  所有明細(含繳款,繳款是負數;月底後才扣款的就不扣)。所以要等下個月帳單寄來才寫。
  驗算:當月應繳 + 下月全部明細 = 下月應繳。分期未到期本金沒算進去。

另外把證券月對帳單上的手續費折讓填進「股票損益表 YYYY」:當月對帳單的折讓下個月才撥入,
所以填在下個月那列(11 月對帳單 → 12 月列;12 月對帳單 → 隔年的表 1 月列,表由 trade-sync 跨年建立)。
格子是 0 或空白才寫,已有不同的數字就報錯、不覆蓋。
"""
import calendar
import datetime
import email
import re
import sys
from email.header import decode_header, make_header

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

from autobook import config, gmail
from autobook.banks import cathay, cathay_bill, chb, ctbc, ctbc_card, taishin
from autobook.pdf import pdf_attachments
from autobook.sources import CHB_SENDER, CTBC_SENDER, TAISHIN_SENDER
from autobook.store import serial_to_iso

# 個人設定在 config.toml 的 [networth]:sheet_id(淨值表)、pdf_password(各銀行對帳單共用的密碼)
CFG = config.load()
SHEET_ID = CFG["networth"]["sheet_id"]
PDF_PASSWORD = CFG["networth"]["pdf_password"]
BOOKKEEPING_API = f"https://sheets.googleapis.com/v4/spreadsheets/{CFG['output']['sheet_id']}"  # overview.py 用
API = f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET_ID}"
TAB = "淨值記錄表"
START = (2026, 11)  # 使用者手動記到 2026-05,6–10 月不補
ABANDONED = ["中信股票帳戶", "中信股票淨值", "康和期貨帳戶"]  # 已不用的帳戶,填 0
AUTO = ["中信台幣帳戶", "中信外幣帳戶", "房貸剩餘", "彰銀帳戶", "富邦帳戶", "將來帳戶", "Richert帳戶", "永豐期貨帳戶",
        "玉山台幣帳戶", "玉山股票淨值", "元富分帳", "元富股票淨值", "台新可用額度", "國泰可用額度", "中信可用額度"]
REBATE_TAB = "股票損益表 {year}"
# (股票損益表欄名, 名稱, 寄件者, 主旨, 附件檔名開頭, PDF 密碼取身分證字號後幾碼, 折讓金額)
REBATES = [
    ("元富折讓", "台新證券", "service@billu.tssco.com.tw", "台新證券電子月對帳單-{y}年{m}月", "綜合月對帳單", 4,
     r"折讓[:：]\s*NT\$([\d,]+)\s*元\s*\({m}月\)"),
    ("玉山折讓", "玉山證券", "esunnotify@bhcr.esunsec.com.tw", "綜合月對帳單 {y}年{m}月", "綜合月對帳單", None,
     r"手續費折讓金額\s*([\d,]+)\s*元"),
]


def sheets():
    return AuthorizedSession(Credentials.from_service_account_file(
        str(config.path(CFG, CFG["output"].get("service_account", "service_account.json"))),
        scopes=["https://www.googleapis.com/auth/spreadsheets"]))


def amount(text):
    return round(float(text.replace(",", "")))


def statements(imap, sender, since, subject, prefix, password):
    """主旨含 subject 的信裡、檔名以 prefix 開頭的 PDF 文字。"""
    texts = []
    for message in gmail.search(imap, sender, since):
        if subject in str(make_header(decode_header(message["Subject"]))):
            texts += pdf_attachments(message, password, prefix)
    return texts


def ctbc_deposits(text):
    """中信對帳單的帳戶列「12345**6789*  1,234」:整數是台幣帳戶,帶小數的是外幣帳戶。"""
    rows = re.findall(r"^\s+\d{5}\*\*\d{4}\*\s+([\d,]+(?:\.\d{2})?)\s*$", text, re.M)
    return sum(amount(r) for r in rows if "." not in r), sum(amount(r) for r in rows if "." in r)


def card_debt(prev_total, next_lines, month_end):
    return prev_total + sum(t["amount"] for t in next_lines if t["date"] <= month_end)


CATHAY_PAYMENT = re.compile(r"^\s*(\d{2}/\d{2})\s+\d{2}/\d{2}\s+\S+\s+(-[\d,]+)\s*$")  # 「本行自動扣繳 -1,234」


def cathay_bill_all(text):
    """國泰帳單:(帳單年月, 本期應繳總額, 全部明細含繳款)。"""
    lines, _, _ = cathay_bill.parse(text)
    head = re.search(r"信用卡帳單\s*(\d+)年(\d+)月", text)
    year, month = int(head.group(1)) + 1911, int(head.group(2))
    payments = [{"date": cathay_bill.to_iso(m.group(1), year, month), "amount": amount(m.group(2))}
                for m in map(CATHAY_PAYMENT.match, text.splitlines()) if m]
    total = amount(re.search(r"本期應繳總額\s+(-?[\d,]+)", text).group(1))
    return total, lines + payments


def taishin_bill_all(text):
    lines, _ = taishin.parse(text, keep_payments=True)
    return amount(re.search(r"本期累計應繳金額\s+(-?[\d,]+)", text).group(1)), lines


def ctbc_card_all(text):
    charges, info = ctbc_card.parse(text, [])  # 只要金額,不用 OCR 商店名稱
    return info["due"], charges + info["payments"]


def overview(session, tab, month_end):
    """每日總覽分頁當月最後一天那列:(現金, 帳戶總值 − 現金)。"""
    rows = session.get(f"{API}/values/{tab}!A2:E", params={"valueRenderOption": "UNFORMATTED_VALUE"}).json()["values"]
    first = month_end.replace(day=1)
    rows = [r for r in rows if r and isinstance(r[0], (int, float))
            and first <= datetime.date.fromisoformat(serial_to_iso(r[0])) <= month_end]
    if not rows:
        return None
    last = max(rows, key=lambda r: r[0])
    return round(last[2]), round(last[4] - last[2])


def collect(year, month, errors):
    pw = PDF_PASSWORD
    month_end = datetime.date(year, month, calendar.monthrange(year, month)[1])
    nxt = month_end + datetime.timedelta(days=1)
    since = month_end.replace(day=1)
    values = {}
    imap = gmail.connect(CFG)

    def one(name, texts):
        if len(texts) > 1:
            errors.append(f"{name}:找到 {len(texts)} 份,用最後一份")
        return texts[-1] if texts else None

    # 中信主旨的年月是寄出月份:10 月的對帳單 11/06 寄,主旨「電子對帳單 11511」
    t = one("中信", statements(imap, CTBC_SENDER, since, f"電子對帳單 {nxt.year - 1911}{nxt.month:02d}",
                               "CTBC_Bank_Estatement_", pw))
    if t:
        twd, foreign = ctbc_deposits(t)
        values["中信台幣帳戶"], values["中信外幣帳戶"] = twd, foreign
        loans = ctbc.parse(t)
        if loans:
            values["房貸剩餘"] = sum(loan["balance"] for loan in loans)

    t = one("彰銀", statements(imap, CHB_SENDER, since, f"{year}年{month}月份綜合對帳單", "彰銀綜合對帳單", pw))
    if t:
        _, ok = chb.parse(t)
        if ok:
            values["彰銀帳戶"] = amount(re.search(r"臺幣存款總計[:：]\s*([\d,.]+)", t).group(1))
        else:
            errors.append("彰銀:餘額驗算不符,略過")

    for col, name, sender, subject, prefix, pattern in [
        ("富邦帳戶", "富邦", "service@bhu.taipeifubon.com.tw", f"{year}年{month}月 銀行對帳單", "銀行對帳單",
         r"資產總計\s+([\d,.]+)"),
        ("將來帳戶", "將來", "no_reply@eblsdr.nextbank.com.tw", f"{year}年{month}月綜合對帳單", "NEXTBANK_綜合對帳單",
         r"總餘額[:：]\s*NT\$([\d,]+)"),
        ("Richert帳戶", "Richart", TAISHIN_SENDER, f"綜合對帳單 {year}年{month}月份", "電子對帳單",
         r"Richart總資產\s+\$([\d,]+)"),
        ("永豐期貨帳戶", "永豐期貨", "service@bhu.sinotrade.com.tw", "期貨月對帳單", f"{year}年{month}月期貨月對帳單",
         r"權益總值\s+(-?[\d,.]+)"),
    ]:
        t = one(name, statements(imap, sender, since, subject, prefix, pw))
        if t:
            m = re.search(pattern, t)
            if m:
                values[col] = amount(m.group(1))
            else:
                errors.append(f"{name}:對帳單裡找不到餘額,格式可能變了")

    session = sheets()
    for tab, cash_col, stock_col in [("每日總覽-玉山 2026", "玉山台幣帳戶", "玉山股票淨值"),
                                     ("每日總覽-元富 2026", "元富分帳", "元富股票淨值")]:
        tab = tab.replace("2026", str(year))
        got = overview(session, tab, month_end)
        if got:
            values[cash_col], values[stock_col] = got

    # 信用卡:當月帳單 + 下月帳單
    for name, sender, subject, prefix, parse, card_pw, col in [
        ("台新卡", TAISHIN_SENDER, "信用卡電子帳單 {y}年{m}月", "TSB_Creditcard_Estatement_", taishin_bill_all,
         CFG["banks"]["taishin_card"]["pdf_password"], "台新"),
        ("國泰卡", cathay.SENDER, "信用卡{y}年{m}月電子帳單", "信用卡電子帳單消費明細", cathay_bill_all,
         PDF_PASSWORD, "國泰"),
        ("中信卡", CTBC_SENDER, "信用卡電子帳單 {roc}{m:02d}", "CTBC_card_Estatement_", ctbc_card_all,
         PDF_PASSWORD, "中信"),
    ]:
        cur = one(name, statements(imap, sender, since, subject.format(y=year, m=month, roc=year - 1911), prefix, card_pw))
        later = one(name, statements(imap, sender, nxt, subject.format(y=nxt.year, m=nxt.month, roc=nxt.year - 1911), prefix, card_pw))
        if not cur:
            continue
        cur_total, _ = parse(cur)
        if not later:  # 下月帳單還沒到:先用當月應繳估計,少了結帳日到月底的消費,下月帳單到了會覆蓋
            print(f"{name}:下月帳單未到,已用額度先用當月應繳 {cur_total} 估計")
            values[f"{col}已用額度"] = cur_total
            continue
        next_total, next_lines = parse(later)
        if cur_total + sum(t["amount"] for t in next_lines) != next_total:
            errors.append(f"{name}:{cur_total} + 下月明細 {sum(t['amount'] for t in next_lines)} ≠ 下月應繳 {next_total},略過")
            continue
        values[f"{col}已用額度"] = card_debt(cur_total, next_lines, month_end.isoformat())
    return month_end, values


def write(month_end, values, dry_run):
    session = sheets()
    sheet_id = next(s["properties"]["sheetId"] for s in session.get(API, params={"fields": "sheets.properties"}).json()["sheets"]
                    if s["properties"]["title"] == TAB)
    rows = session.get(f"{API}/values/{TAB}!A1:AL", params={"valueRenderOption": "UNFORMATTED_VALUE"}).json()["values"]
    header = rows[0]
    col = {name: i for i, name in enumerate(header) if name}
    serial = (month_end - datetime.date(1899, 12, 30)).days
    index = next((i for i, r in enumerate(rows) if r and r[0] == serial), None)

    new = index is None
    updates = {}
    if new:
        index = len(rows)
        print(f"新增第 {index + 1} 列 {month_end},其他欄位從第 {index} 列複製")
        if not dry_run:
            session.post(f"{API}:batchUpdate", json={"requests": [{"copyPaste": {
                "source": {"sheetId": sheet_id, "startRowIndex": index - 1, "endRowIndex": index},
                "destination": {"sheetId": sheet_id, "startRowIndex": index, "endRowIndex": index + 1},
                "pasteType": "PASTE_NORMAL"}}]}).raise_for_status()
        row = list(rows[index - 1])
    else:
        row = list(rows[index])
    row += [""] * (len(header) - len(row))
    if new:  # 複製來的舊值不能留在程式負責的欄位,拿不到的先清空
        updates = {c: "" for c in AUTO}

    updates.update({"日期": month_end.isoformat(), **{c: 0 for c in ABANDONED}})
    for k, v in values.items():
        if k.endswith("已用額度"):
            bank = k[:2]
            limit = row[col[f"{bank}信用卡額度"]]
            if not isinstance(limit, (int, float)):
                print(f"⚠️ {bank}信用卡額度欄是空的,可用額度沒寫")
                continue
            updates[f"{bank}可用額度"] = -limit - v
        else:
            updates[k] = v

    data = []
    for name, v in updates.items():
        old = row[col[name]]
        print(f"  {name}: {old} → {v}" if old != v and name != "日期" else f"  {name}: {v}")
        letter = column_letter(col[name])
        data.append({"range": f"{TAB}!{letter}{index + 1}", "values": [[v]]})
    missing = [c for c in AUTO if updates.get(c, "") == ""]
    if missing:
        print("還沒拿到(對帳單未到):", "、".join(missing))
    if not dry_run:
        session.post(f"{API}/values:batchUpdate", json={"valueInputOption": "USER_ENTERED", "data": data}).raise_for_status()


def rebates(year, month, errors):
    """當月證券對帳單上的手續費折讓:{股票損益表欄名: 金額}。對帳單還沒寄來的不列。"""
    pw = PDF_PASSWORD
    imap = gmail.connect(CFG)
    values = {}
    for col, name, sender, subject, prefix, tail, pattern in REBATES:
        # 用 Gmail 搜尋語法在伺服器端連主旨一起篩,只下載對帳單那封
        # (同寄件者每天還有交割憑單,用 gmail.search 會整個月逐封下載)
        imap.literal = f'from:{sender} subject:"{subject.format(y=year, m=month)}" after:{year}/{month:02d}/01'.encode()
        _, data = imap.search("UTF-8", "X-GM-RAW")
        texts = []
        for num in data[0].split():
            _, fetched = imap.fetch(num, "(RFC822)")
            texts += pdf_attachments(email.message_from_bytes(fetched[0][1]), pw[-tail:] if tail else pw, prefix)
        if not texts:
            continue
        m = re.search(pattern.format(m=month), texts[-1])
        if m:
            values[col] = amount(m.group(1))
        else:
            errors.append(f"{name}:對帳單裡找不到折讓金額,格式可能變了")
    return values


def write_rebates(year, month, values, errors, dry_run):
    """折讓填進下個月那列;格子是 0 或空白才寫。"""
    if not values:
        return
    nxt = datetime.date(year + month // 12, month % 12 + 1, 1)
    tab = REBATE_TAB.format(year=nxt.year)
    session = sheets()
    resp = session.get(f"{API}/values/'{tab}'!P1:AZ60", params={"valueRenderOption": "UNFORMATTED_VALUE"})
    if resp.status_code == 400:
        errors.append(f"折讓:還沒有「{tab}」分頁(trade-sync 跨年第一次同步時建立)")
        return
    grid = resp.json()["values"]
    header = next(r for r in grid if "月份" in r)
    month_col = header.index("月份")
    serial = (nxt - datetime.date(1899, 12, 30)).days
    row = next((i for i, r in enumerate(grid) if len(r) > month_col and r[month_col] == serial), None)
    if row is None:
        errors.append(f"折讓:「{tab}」找不到 {nxt:%Y-%m} 那列")
        return
    data = []
    for col, v in values.items():
        j = header.index(col)
        old = grid[row][j] if j < len(grid[row]) else ""
        if old == v:
            continue
        if old not in ("", 0):
            errors.append(f"折讓:{tab} {nxt:%Y-%m} {col} 已經是 {old},對帳單是 {v},沒覆蓋")
            continue
        print(f"  {tab} {nxt:%Y-%m} {col}: {old} → {v}")
        data.append({"range": f"'{tab}'!{column_letter(15 + j)}{row + 1}", "values": [[v]]})  # P 欄是第 15 欄(0 起算)
    if data and not dry_run:
        session.post(f"{API}/values:batchUpdate", json={"valueInputOption": "USER_ENTERED", "data": data}).raise_for_status()


def column_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    today = datetime.date.today()
    if args:
        y, m = map(int, args[0].split("-"))
    else:  # 月底當天填當月(先寫進每日總覽的數字),其他日子補上個月(對帳單陸續寄來)
        tomorrow = today + datetime.timedelta(days=1)
        last = today if tomorrow.day == 1 else today.replace(day=1) - datetime.timedelta(days=1)
        y, m = last.year, last.month
        if (y, m) < START:
            print(f"{y}-{m:02d} 早於 {START[0]}-{START[1]:02d},不處理")
            sys.exit(0)
    errors = []
    if not args and today.day <= 5:  # 月初幾天再重算前前個月:下月卡帳單可能月底後才寄到,把可用額度估計值換成準確值
        prev = datetime.date(y, m, 1) - datetime.timedelta(days=1)
        if (prev.year, prev.month) >= START:
            write(*collect(prev.year, prev.month, errors), "--dry-run" in sys.argv)
    month_end, values = collect(y, m, errors)
    write(month_end, values, "--dry-run" in sys.argv)
    write_rebates(y, m, rebates(y, m, errors), errors, "--dry-run" in sys.argv)
    for e in errors:
        print("❌", e)
    sys.exit(1 if errors else 0)
