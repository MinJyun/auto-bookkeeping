"""從 Gmail 抓國泰、台新、中信房貸、彰銀資料,去重後寫進 Google Sheet「記帳表」。

每筆依日期年份寫到同名分頁(例如「2026」),分頁不存在就建立。ID 欄已存在的不重寫。

用法:
  uv run --no-project --with google-auth --with requests --with pyobjc-framework-Vision --with pyobjc-framework-Quartz main.py [起始日 YYYY-MM-DD] [--dry-run]
起始日預設 40 天前(涵蓋每月一次的帳單)。--dry-run 只印出要新增的列,不寫入。
"""
import datetime
import hashlib
import sys
import tempfile
from email.header import decode_header, make_header
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

import categories
import cathay
import cathay_bill
import chb
import ctbc
import ctbc_card
import gmail
import taishin
from taishin import load_env, pdf_text

SHEET_ID = load_env()["BOOKKEEPING_SHEET_ID"]
API = f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET_ID}"
HEADER = ["日期", "金額", "商店", "類別", "來源", "備註", "ID"]
TAISHIN_SENDER = "webmaster@bhurecv.taishinbank.com.tw"
CTBC_SENDER = "ebill@estats.ctbcbank.com"
CATHAY_BILL_START = "2026-10-01"  # 之前的國泰消費已由記帳城市記錄
CTBC_CARD_START = "2026-10-27"  # 10/26 以前由記帳城市記錄
CHB_SENDER = "service@bill.chb.com.tw"
CHB_START = "2026-10-01"  # 之前的薪水、利息已由記帳城市記錄
# 彰銀摘要 → (類別, 備註);網轉多為自己帳戶間轉帳或繳卡費,不記
CHB_SUMMARY = {"薪水": ("收入", "薪資"), "活息": ("收入", "利息"), "繳費": (categories.UNCLASSIFIED, "繳費")}
CHB_PHONE_BILL_PREFIX = "09"  # 「繳費」備註(銷帳編號)以手機號碼開頭 → 電話費
CHB_SKIP = {"網轉"}
# 例外:轉到這些帳號的網轉要記(備註欄 → (類別, 備註))
CHB_TRANSFER_KEEP = {load_env()["CHB_TRAVEL_FUND_NOTE"]: ("旅遊", "存旅遊基金")}


def unix(date, time="00:00"):
    """台北時間的 YYYY-MM-DD [HH:MM] 轉 unix 秒,用來組 ID。"""
    return int(datetime.datetime.fromisoformat(f"{date} {time}").replace(tzinfo=ZoneInfo("Asia/Taipei")).timestamp())


def pdf_attachments(message, password, prefix):
    """回傳信件裡檔名以 prefix 開頭的 PDF 附件解密後的文字。"""
    texts = []
    for part in message.walk():
        if str(make_header(decode_header(part.get_filename() or ""))).startswith(prefix):
            with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
                f.write(part.get_payload(decode=True))
                f.flush()
                texts.append(pdf_text(f.name, password))
    return texts


def is_foreign(country):
    return country not in ("", "TW")


def cathay_rows(since):
    return [[t["date"], t["amount"], t["merchant"],
             categories.classify(t["merchant"], is_foreign(t["region"]), t["category"]), "國泰",
             " ".join(x for x in [t["time"], t["region"], t["category"]] if x),  # 保留國泰原本的類別
             f"cathay:{unix(t['date'], t['time'])}:{t['amount']}"]
            for t in cathay.fetch(since)]


def taishin_rows(imap, since, password, errors):
    rows = []
    for message in gmail.search(imap, TAISHIN_SENDER, since):
        for text in pdf_attachments(message, password, "TSB_Creditcard_Estatement_"):
            txns, statement_total = taishin.parse(text)
            total = sum(t["amount"] for t in txns)
            if total != statement_total:
                errors.append(f"台新帳單 {message['Date']}:解析合計 {total} ≠ 本期新增款項 {statement_total},整份略過")
                continue
            seen = {}
            for t in txns:
                rows.append([t["date"], t["amount"], t["merchant"],
                             categories.classify(t["merchant"], is_foreign(t["country"])), "台新", bill_note(t),
                             bill_id("taishin", t, seen)])
    return rows


def bill_note(t):
    note = " ".join(x for x in [t["country"], t["currency"], t["foreign_amount"]] if x)
    if t["fee"]:
        note += f" 含國外交易服務費 {t['fee']}"
    return note.strip()


def bill_id(prefix, t, seen):
    """帳單只有日期沒有時間,加上入帳日+商店的短雜湊,區分不同帳單裡同天同金額的交易。
    同一份帳單可能有完全相同的兩筆(例如同天訂兩次同價車票),第二筆起加 #2、#3(seen 每份帳單一個)。"""
    digest = hashlib.sha1(f"{t['post_date']}{t['merchant']}".encode()).hexdigest()[:6]
    key = f"{prefix}:{unix(t['date'])}:{t['amount']}:{digest}"
    seen[key] = seen.get(key, 0) + 1
    return key if seen[key] == 1 else f"{key}#{seen[key]}"


def cathay_bill_rows(imap, since, password, errors):
    """回傳 [(列, 不含手續費的金額, 是否國外)],後兩項給 reconcile_cathay 比對通知信用。"""
    rows = []
    for message in gmail.search(imap, cathay.SENDER, since):
        for text in pdf_attachments(message, password, "信用卡電子帳單消費明細"):
            txns, total, parsed_total = cathay_bill.parse(text)
            if parsed_total != total:
                errors.append(f"國泰帳單 {message['Date']}:明細合計 {parsed_total} ≠ 正卡本期消費 {total},整份略過")
                continue
            seen = {}
            for t in txns:
                if t["installment"] or t["date"] < CATHAY_BILL_START:
                    continue
                foreign = is_foreign(t["country"])
                row = [t["date"], t["amount"], t["merchant"], categories.classify(t["merchant"], foreign),
                       "國泰", bill_note(t), bill_id("cathaybill", t, seen)]
                rows.append((row, t["amount"] - t["fee"], foreign))
    return rows


def ctbc_rows(imap, since, password, errors):
    rows = []
    for message in gmail.search(imap, CTBC_SENDER, since):
        for text in pdf_attachments(message, password, "CTBC_Bank_Estatement_"):
            loans = ctbc.parse(text)
            if not loans:
                errors.append(f"中信對帳單 {message['Date']}:找不到房貸列,格式可能變了")
            for loan in loans:
                rows.append([loan["last_payment_date"], loan["last_payment_amount"], "中信房貸", "房貸", "中信",
                             f"貸款餘額 {loan['balance']}",
                             f"ctbc:{unix(loan['last_payment_date'])}:{loan['last_payment_amount']}"])
    return rows


def ctbc_card_rows(imap, since, password, errors):
    """中信卡帳單。商店名稱是 OCR 來的,可能有錯字,所以 ID 用入帳日+卡號雜湊(不用商店名稱),重跑才穩定。"""
    rows = []
    for message in gmail.search(imap, CTBC_SENDER, since):
        for part in message.walk():
            if not (part.get_filename() or "").startswith("CTBC_card_Estatement_"):
                continue
            with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
                f.write(part.get_payload(decode=True))
                f.flush()
                txns, info = ctbc_card.read(f.name, password)
            if sum(t["amount"] for t in txns) != info["new"]:
                errors.append(f"中信卡帳單 {message['Date']}:明細合計 {sum(t['amount'] for t in txns)} ≠ 本期帳款 {info['new']},整份略過")
                continue
            if info["unnamed"]:
                errors.append(f"中信卡帳單 {message['Date']}:{len(info['unnamed'])} 筆 OCR 沒對到商店名稱,照常記入")
            seen = {}
            for t in txns:
                if t["date"] < CTBC_CARD_START:
                    continue
                foreign = is_foreign(t["country"])
                rows.append([t["date"], t["amount"], t["merchant"], categories.classify(t["merchant"], foreign), "中信",
                             bill_note(t), bill_id("ctbccard", {**t, "merchant": t["card"]}, seen)])
    return rows


def chb_rows(imap, since, password, errors):
    rows = []
    for message in gmail.search(imap, CHB_SENDER, since):
        for text in pdf_attachments(message, password, "彰銀綜合對帳單"):
            txns, ok = chb.parse(text)
            if not ok:
                errors.append(f"彰銀對帳單 {message['Date']}:餘額驗算不符,整份略過")
                continue
            for t in txns:
                if t["date"] < CHB_START:
                    continue
                if t["note"] in CHB_TRANSFER_KEEP:
                    category, note = CHB_TRANSFER_KEEP[t["note"]]
                elif t["summary"] in CHB_SKIP:
                    continue
                elif t["summary"] == "繳費" and t["note"].startswith(CHB_PHONE_BILL_PREFIX):
                    category, note = "3C", "電話費"
                elif t["summary"] in CHB_SUMMARY:
                    category, note = CHB_SUMMARY[t["summary"]]
                else:
                    errors.append(f"彰銀 {t['date']} 未知摘要「{t['summary']}」{t['out'] or t['in']},未記")
                    continue
                amount = t["in"] or t["out"]  # 收入、支出都存正數,收入靠類別區分
                rows.append([t["date"], amount, "", category, "彰銀", note,
                             f"chb:{unix(t['date'], t['time'])}:{amount}"])
    return rows


def sheet_row(row):
    """USER_ENTERED 讓日期、金額照型別存;文字欄前加 ' 強制存成文字(否則「13:01」會變時間)。"""
    return row[:2] + [f"'{v}" if v != "" else "" for v in row[2:]]


def sheets():
    return AuthorizedSession(Credentials.from_service_account_file(
        "service_account.json", scopes=["https://www.googleapis.com/auth/spreadsheets"]))


def serial_to_iso(serial):
    return (datetime.date(1899, 12, 30) + datetime.timedelta(days=serial)).isoformat()


def reconcile_cathay(bill, dry_run):
    """帳單為主:帳單上的消費若在 Sheet 找得到對應的通知信紀錄(日期差 1 天內;國內金額相同、
    國外金額差 5% 內),就把那列的金額、商店換成帳單的,類別保留,ID 欄接上帳單 ID。
    回傳找不到對應的帳單列,交給 write_sheet 新增。"""
    session = sheets()
    unmatched, updates = [], []
    sheet_rows = {}
    for year in sorted({r[0][:4] for r, _, _ in bill}):
        resp = session.get(f"{API}/values/{year}!A2:G", params={"valueRenderOption": "UNFORMATTED_VALUE"})
        sheet_rows[year] = [r + [""] * (7 - len(r)) for r in resp.json().get("values", [])] if resp.ok else []
    ids = {tok for rs in sheet_rows.values() for r in rs for tok in str(r[6]).split()}
    for row, base, foreign in bill:
        if row[6] in ids:
            continue
        year = row[0][:4]
        bill_day = datetime.date.fromisoformat(row[0])
        match = next((i for i, r in enumerate(sheet_rows[year], start=2)
                      if str(r[6]).startswith("cathay:") and "cathaybill:" not in str(r[6])
                      and abs((datetime.date.fromisoformat(serial_to_iso(r[0])) - bill_day).days) <= 1
                      and (r[1] == base or (foreign and abs(r[1] - base) <= base * 0.05))), None)
        if match is None:
            unmatched.append(row)
            continue
        old = sheet_rows[year][match - 2]
        note = "; ".join(x for x in [str(old[5]), f"帳單 {row[5]}" if row[5] else "帳單",
                                      f"通知信記 {old[1]}" if old[1] != row[1] else ""] if x)
        new = [row[0], row[1], row[2], old[3], old[4], note, f"{old[6]} {row[6]}"]
        sheet_rows[year][match - 2] = new  # 同一次執行不會再配到同一列
        updates.append((year, match, old, new))
    for year, i, old, new in updates:
        print(f"國泰帳單更新 {year} 列{i}:{old[1]} {old[2] or '(無商店)'} → {new[1]} {new[2]}")
    if updates and not dry_run:
        session.post(f"{API}/values:batchUpdate", json={"valueInputOption": "USER_ENTERED", "data": [
            {"range": f"{year}!A{i}:G{i}", "values": [sheet_row(new)]} for year, i, _, new in updates]}
                     ).raise_for_status()
    return unmatched


def write_sheet(rows, dry_run):
    session = sheets()
    tabs = {s["properties"]["title"] for s in
            session.get(API, params={"fields": "sheets.properties.title"}).json()["sheets"]}

    by_year = {}
    for row in rows:
        by_year.setdefault(row[0][:4], []).append(row)

    for year, year_rows in sorted(by_year.items()):
        if year in tabs:
            resp = session.get(f"{API}/values/{year}!G2:G")
            resp.raise_for_status()
            # 一格可能有多個 ID(通知信 + 帳單),以空白分隔
            existing = {tok for r in resp.json().get("values", []) if r for tok in r[0].split()}
        else:
            existing = set()
        new = sorted((r for r in year_rows if r[6] not in existing), key=lambda r: r[0])
        # 同一次執行內也去重(例如兩份對帳單列出同一次還款)
        new = list({r[6]: r for r in new}.values())
        print(f"分頁 {year}:{len(year_rows)} 筆中 {len(new)} 筆是新的")
        for r in new:
            mark = "⚠️ " if r[3] == categories.UNCLASSIFIED else "  "
            print(mark + "\t".join(str(v) for v in r))
        if dry_run or not new:
            continue
        if year not in tabs:
            session.post(f"{API}:batchUpdate", json={"requests": [{"addSheet": {"properties": {"title": year}}}]}
                         ).raise_for_status()
            new = [HEADER] + new
        session.post(f"{API}/values/{year}!A:G:append",
                     params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                     json={"values": [sheet_row(r) for r in new]}).raise_for_status()


def main():
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    dry_run = "--dry-run" in sys.argv
    since = (datetime.date.fromisoformat(args[0]) if args
             else datetime.date.today() - datetime.timedelta(days=40))
    env = load_env()
    errors = []

    rows = cathay_rows(since)
    imap = gmail.connect()
    try:
        rows += taishin_rows(imap, since, env["TAISHIN_PDF_PASSWORD"], errors)
        rows += ctbc_rows(imap, since, env["CTBC_PDF_PASSWORD"], errors)
        rows += ctbc_card_rows(imap, since, env["CTBC_PDF_PASSWORD"], errors)
        rows += chb_rows(imap, since, env["CTBC_PDF_PASSWORD"], errors)
        bill = cathay_bill_rows(imap, since, env["CTBC_PDF_PASSWORD"], errors)
    finally:
        imap.logout()

    write_sheet(rows, dry_run)
    # 通知信先寫入,再用國泰帳單校正(dry-run 時本次的通知信還沒寫入,帳單可能顯示成新增)
    write_sheet(reconcile_cathay(bill, dry_run), dry_run)
    for e in errors:
        print("❌", e)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
