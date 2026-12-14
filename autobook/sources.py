"""每家銀行:從 Gmail 找信、解析,轉成記帳列 [日期, 金額, 商店, 類別, 來源, 備註, ID]。

ID 格式「來源:unix 秒(台北時間,無時間用 00:00):金額」,帳單類另加入帳日+商店的短雜湊,用來去重,
重跑不會重複寫入。帳單合計和明細對不上時整份略過並記錯誤。
"""
import datetime
import hashlib
from zoneinfo import ZoneInfo

from autobook import categories, einvoice, gmail
from autobook.banks import cathay, cathay_bill, chb, ctbc, ctbc_card, taishin
from autobook.pdf import attachments, pdf_attachments, with_temp_pdf

TAISHIN_SENDER = "webmaster@bhurecv.taishinbank.com.tw"
CTBC_SENDER = "ebill@estats.ctbcbank.com"
CHB_SENDER = "service@bill.chb.com.tw"

# 彰銀摘要 → (類別, 備註);網轉多為自己帳戶間轉帳或繳卡費,不記(例外見設定 transfer_keep)
CHB_SUMMARY = {"薪水": ("收入", "薪資"), "活息": ("收入", "利息"), "繳費": (categories.UNCLASSIFIED, "繳費")}
CHB_PHONE_BILL_PREFIX = "09"  # 「繳費」備註(銷帳編號)以手機號碼開頭 → 電話費
CHB_SKIP = {"網轉"}


class Context:
    def __init__(self, imap, since, errors, custom_categories=None):
        self.imap, self.since, self.errors = imap, since, errors
        self.custom = custom_categories or {}

    def classify(self, merchant, foreign=False, bank_category=""):
        return categories.classify(merchant, foreign, bank_category, self.custom)


def unix(date, time="00:00"):
    """台北時間的 YYYY-MM-DD [HH:MM] 轉 unix 秒,用來組 ID。"""
    return int(datetime.datetime.fromisoformat(f"{date} {time}").replace(tzinfo=ZoneInfo("Asia/Taipei")).timestamp())


def is_foreign(country):
    return country not in ("", "TW")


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


def taishin_card(ctx, bank):
    rows = []
    for message in gmail.search(ctx.imap, TAISHIN_SENDER, ctx.since):
        for text in pdf_attachments(message, bank["pdf_password"], "TSB_Creditcard_Estatement_"):
            txns, statement_total = taishin.parse(text)
            total = sum(t["amount"] for t in txns)
            if total != statement_total:
                ctx.errors.append(f"台新帳單 {message['Date']}:解析合計 {total} ≠ 本期新增款項 {statement_total},整份略過")
                continue
            seen = {}
            for t in txns:
                rows.append([t["date"], t["amount"], t["merchant"], ctx.classify(t["merchant"], is_foreign(t["country"])),
                             "台新", bill_note(t), bill_id("taishin", t, seen)])
    return rows


def cathay_notifications(ctx):
    return [[t["date"], t["amount"], t["merchant"],
             ctx.classify(t["merchant"], is_foreign(t["region"]), t["category"]), "國泰",
             " ".join(x for x in [t["time"], t["region"], t["category"]] if x),  # 保留國泰原本的類別
             f"cathay:{unix(t['date'], t['time'])}:{t['amount']}"]
            for t in cathay.fetch(ctx.imap, ctx.since)]


def cathay_bill_rows(ctx, bank):
    """回傳 [(列, 不含手續費的金額, 是否國外)],後兩項給 reconcile_cathay 比對通知信用。
    分期款不記:原消費當初已記全額。"""
    rows = []
    for message in gmail.search(ctx.imap, cathay.SENDER, ctx.since):
        for text in pdf_attachments(message, bank["pdf_password"], "信用卡電子帳單消費明細"):
            txns, total, parsed_total = cathay_bill.parse(text)
            if parsed_total != total:
                ctx.errors.append(f"國泰帳單 {message['Date']}:明細合計 {parsed_total} ≠ 正卡本期消費 {total},整份略過")
                continue
            seen = {}
            for t in txns:
                if t["installment"]:
                    continue
                foreign = is_foreign(t["country"])
                row = [t["date"], t["amount"], t["merchant"], ctx.classify(t["merchant"], foreign),
                       "國泰", bill_note(t), bill_id("cathaybill", t, seen)]
                rows.append((row, t["amount"] - t["fee"], foreign))
    return rows


def ctbc_loan(ctx, bank):
    rows = []
    for message in gmail.search(ctx.imap, CTBC_SENDER, ctx.since):
        for text in pdf_attachments(message, bank["pdf_password"], "CTBC_Bank_Estatement_"):
            loans = ctbc.parse(text)
            if not loans:
                ctx.errors.append(f"中信對帳單 {message['Date']}:找不到房貸列,格式可能變了")
            for loan in loans:
                rows.append([loan["last_payment_date"], loan["last_payment_amount"], "中信房貸", "居家", "中信",
                             f"貸款餘額 {loan['balance']}",
                             f"ctbc:{unix(loan['last_payment_date'])}:{loan['last_payment_amount']}"])
    return rows


def ctbc_card_rows(ctx, bank):
    """中信卡帳單。商店名稱是 OCR 來的,可能有錯字,所以 ID 用入帳日+卡號雜湊(不用商店名稱),重跑才穩定。"""
    rows = []
    for message in gmail.search(ctx.imap, CTBC_SENDER, ctx.since):
        for data in attachments(message, "CTBC_card_Estatement_"):
            txns, info = with_temp_pdf(data, lambda path: ctbc_card.read(path, bank["pdf_password"]))
            if sum(t["amount"] for t in txns) != info["new"]:
                ctx.errors.append(f"中信卡帳單 {message['Date']}:明細合計 {sum(t['amount'] for t in txns)} ≠ 本期帳款 {info['new']},整份略過")
                continue
            if info["unnamed"]:
                ctx.errors.append(f"中信卡帳單 {message['Date']}:{len(info['unnamed'])} 筆 OCR 沒對到商店名稱,照常記入")
            seen = {}
            for t in txns:
                foreign = is_foreign(t["country"])
                rows.append([t["date"], t["amount"], t["merchant"], ctx.classify(t["merchant"], foreign), "中信",
                             bill_note(t), bill_id("ctbccard", {**t, "merchant": t["card"]}, seen)])
    return rows


def chb_rows(ctx, bank):
    keep = {note: tuple(v) for note, v in bank.get("transfer_keep", {}).items()}
    rows = []
    for message in gmail.search(ctx.imap, CHB_SENDER, ctx.since):
        for text in pdf_attachments(message, bank["pdf_password"], "彰銀綜合對帳單"):
            txns, ok = chb.parse(text)
            if not ok:
                ctx.errors.append(f"彰銀對帳單 {message['Date']}:餘額驗算不符,整份略過")
                continue
            for t in txns:
                if t["date"] < bank.get("start", ""):  # 先跳過,不然起始日之前的未知摘要也會報錯
                    continue
                if t["note"] in keep:
                    category, note = keep[t["note"]]
                elif t["summary"] in CHB_SKIP:
                    continue
                elif t["summary"] == "繳費" and t["note"].startswith(CHB_PHONE_BILL_PREFIX):
                    category, note = "3C", "電話費"
                elif t["summary"] in CHB_SUMMARY:
                    category, note = CHB_SUMMARY[t["summary"]]
                else:
                    ctx.errors.append(f"彰銀 {t['date']} 未知摘要「{t['summary']}」{t['out'] or t['in']},未記")
                    continue
                amount = t["in"] or t["out"]  # 收入、支出都存正數,收入靠類別區分
                rows.append([t["date"], amount, "", category, "彰銀", note, f"chb:{unix(t['date'], t['time'])}:{amount}"])
    return rows


# 發票存摺的店家分類 → 記帳類別(品項、商店名稱都分不出來時用)
EINVOICE_CATEGORY = {"restaurant": "食物", "grocery": "消費", "transport": "交通"}


def einvoice_rows(ctx, bank):
    """電子發票。品項含設定 skip 裡的字就不記(例如停車費已經從 eTag 儲值記過)。
    要和刷卡紀錄合併,run.merge 另外處理。"""
    expires = bank.get("expires")
    if expires and datetime.date.fromisoformat(expires) - datetime.date.today() <= datetime.timedelta(days=14):
        ctx.errors.append(f"發票存摺金鑰 {expires} 到期,請在 App 建新的金鑰並更新設定檔的 api_key 和 expires")
    skip = bank.get("skip", [])
    rows = []
    try:
        invoices = einvoice.fetch(bank["api_key"], ctx.since)
    except (RuntimeError, OSError) as e:  # 金鑰過期、連不上:記錯誤,其他來源照常寫入
        ctx.errors.append(f"發票存摺:{e}")
        return []
    for inv in invoices:
        items = "、".join(i["name"] for i in inv["items"])
        seller = inv["seller"]
        merchant = seller["parent_name"] or seller["name"]
        if any(word in f"{merchant} {items}" for word in skip):
            continue
        # 品項優先(便利商店買的可能是飲料或紅包袋),分不出來的品項看商店名稱、再看發票存摺的店家分類
        fallback = ctx.classify(merchant)
        if fallback == categories.UNCLASSIFIED:
            fallback = EINVOICE_CATEGORY.get(seller["category"], categories.UNCLASSIFIED)
        category = categories.classify_items([(i["name"], float(i.get("total_price") or 0)) for i in inv["items"]],
                                             fallback, ctx.custom)
        rows.append([inv["invoice_datetime"][:10], round(float(inv["price"])), merchant, category, "發票",
                     items, f"einvoice:{inv['invoice_number']}"])
    return rows


# 設定檔的銀行名稱 → 讀取函式(國泰、發票另外處理)
SOURCES = {"taishin_card": taishin_card, "ctbc_loan": ctbc_loan, "ctbc_card": ctbc_card_rows, "chb": chb_rows}

