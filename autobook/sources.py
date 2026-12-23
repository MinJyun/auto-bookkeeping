"""每家銀行:從 Gmail 找信、解析,轉成記帳列 [日期, 金額, 商店, 類別, 來源, 備註, ID]。

ID 格式「來源:unix 秒(台北時間,無時間用 00:00):金額」,帳單類另加入帳日+商店的短雜湊,用來去重,
重跑不會重複寫入。帳單合計和明細對不上時整份略過並記錯誤。
"""
import datetime
import hashlib
import html
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from autobook import categories, einvoice, gmail
from autobook.banks import cathay, cathay_bill, chb, ctbc, ctbc_card, deposit, taishin
from autobook.banks import ubot_card as ubot_card_parser
from autobook.pdf import attachments, pdf_attachments, pdf_text, with_temp_pdf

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
        # 各信用卡帳單的繳款 / 應繳金額 [(日期, 金額, 往後幾天內)]:存款帳戶轉出同樣金額 = 繳卡費,不記
        self.card_payments = []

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
    for message in gmail.search(ctx.imap, TAISHIN_SENDER, ctx.since, ctx.errors):
        for text in pdf_attachments(message, bank["pdf_password"], "TSB_Creditcard_Estatement_"):
            txns, statement_total = taishin.parse(text)
            payments, _ = taishin.parse(text, keep_payments=True)
            ctx.card_payments += [(t["date"], -t["amount"], 3) for t in payments
                                  if any(p in t["merchant"] for p in taishin.PAYMENTS)]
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
            for t in cathay.fetch(ctx.imap, ctx.since, ctx.errors)]


def cathay_bill_rows(ctx, bank):
    """回傳 [(列, 不含手續費的金額, 是否國外)],後兩項給 reconcile_cathay 比對通知信用。
    分期款不記:原消費當初已記全額。"""
    rows = []
    for message in gmail.search(ctx.imap, cathay.SENDER, ctx.since, ctx.errors):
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


UBOT_CARD_SENDER = "estatement@ebillv2.card.ubot.com.tw"


def ubot_card(ctx, bank):
    """聯邦信用卡帳單。帳單應繳總計記進 card_payments,之後存款帳戶扣同樣金額就知道是繳卡費。"""
    rows = []
    for message in gmail.search(ctx.imap, UBOT_CARD_SENDER, ctx.since, ctx.errors):
        for text in pdf_attachments(message, bank["pdf_password"], "UBOT_Estatement_"):
            txns, new, total, bill_date = ubot_card_parser.parse(text)
            ctx.card_payments.append((bill_date, total, 45))
            if sum(t["amount"] for t in txns) != new:
                ctx.errors.append(f"聯邦卡帳單 {bill_date[:7]}:明細合計 {sum(t['amount'] for t in txns)} ≠ 本期新增 {new},整份略過")
                continue
            seen = {}
            for t in txns:
                # 國外網站以新臺幣計價(淘寶、Canva 等)是網購,不算出國;外幣計價才當國外消費
                foreign = is_foreign(t["country"]) and t["currency"] not in ("", "TWD")
                rows.append([t["date"], t["amount"], t["merchant"], ctx.classify(t["merchant"], foreign), "聯邦",
                             bill_note(t), bill_id("ubotcard", t, seen)])
    return rows


def ctbc_loan(ctx, bank):
    rows = []
    for message in gmail.search(ctx.imap, CTBC_SENDER, ctx.since, ctx.errors):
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
    for message in gmail.search(ctx.imap, CTBC_SENDER, ctx.since, ctx.errors):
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
    for message in gmail.search(ctx.imap, CHB_SENDER, ctx.since, ctx.errors):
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


# 存款對帳單:設定名稱 → (來源欄顯示的名稱, 寄件者, 附件檔名開頭)。國泰的要自己從網銀下載,放在設定的資料夾。
# 玉山只在有交易的月份寄對帳單,沒寄就當那個月沒交易(不用等)。
DEPOSIT_BANKS = {
    "cathay": ("國泰帳戶", None, None),
    "taishin": ("台新帳戶", TAISHIN_SENDER, "電子對帳單"),
    "esun": ("玉山帳戶", "estatement@esunbank.com", "玉山銀行綜合對帳單"),
    "fubon": ("富邦帳戶", "service@bhu.taipeifubon.com.tw", "銀行對帳單"),
    "newnew": ("New New Bank", "NewNewBank@ubot.com.tw", "數位存款電子對帳單"),
    "mega": ("兆豐帳戶", "service@emailer.megabank.com.tw", "MegaAttachmentFile"),
}
DEPOSIT_ONLY_WHEN_ACTIVE = {"esun"}
# 存款交易怎麼記,依序比對「摘要 備註」,先到先得;設定的 rules 排在最前面。值是類別,"略過" 表示不記。
SKIP = "略過"
DEPOSIT_RULES = [
    (r"信用卡款|卡費|繳信用卡", SKIP),          # 繳卡費:每筆刷卡已經記過
    (r"提款", SKIP),                           # ATM 提款:現金之後花在哪追不到
    (r"證交款存入|證券", SKIP),                 # 賣股票的錢是投資,不是收入
    (r"薪資|薪轉", "收入"),
    (r"利息|存款息|配息|股息|減資|中獎|折讓", "收入"),
    (r"保費", "保費"),
    (r"儲值", "交通"),                         # 電子票證自動儲值
]
INTERNAL_FEES = (0, 10, 15)  # 跨行轉帳手續費:轉出比轉入多這些錢,仍算同一筆
INTERNAL_DAYS = 3


def deposit_statements(ctx, bank):
    """回傳 [(銀行代號, 對帳單文字)]。"""
    since = ctx.since - datetime.timedelta(days=45)  # 往前多讀一期,轉帳配對才完整
    texts = []
    for code in bank.get("banks", []):
        _, sender, prefix = DEPOSIT_BANKS[code]
        if code == "cathay":
            if not bank.get("cathay_dir"):
                ctx.errors.append("存款帳戶設定了 cathay 但沒有 cathay_dir:國泰對帳單要從網銀下載 PDF,放進一個資料夾並在設定填路徑")
                continue
            folder = Path(bank["cathay_dir"]).expanduser()
            texts += [(code, pdf_text(p, bank["pdf_password"])) for p in sorted(folder.glob("*.pdf"))]
            continue
        for message in gmail.search(ctx.imap, sender, since, ctx.errors):
            texts += [(code, text) for text in pdf_attachments(message, bank["pdf_password"], prefix)]
    return texts


CATHAY_NOTICE_SENDER = "service@pxbillrc01.cathaybk.com.tw"
NOTICE_DAYS = 4  # 通知信是轉帳當下寄的,對帳單記帳日可能晚幾天(假日)


def transfer_notices(ctx):
    since = ctx.since - datetime.timedelta(days=45)
    notices = []
    for message in gmail.search(ctx.imap, CATHAY_NOTICE_SENDER, since, ctx.errors):
        try:
            text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", gmail.html_body(message))))
        except StopIteration:
            continue
        if n := deposit.transfer_notice(text):
            notices.append(n)
    return notices


def attach_notices(txns, notices):
    """國泰轉出補上對方銀行、帳號、備註:同金額、通知信日期在記帳日當天或前幾天,最近的優先。"""
    used = set()
    for t in txns:
        if t["bank"] != "cathay" or not t["out"] or t["note"]:
            continue
        day = datetime.date.fromisoformat(t["date"])
        gaps = [((day - datetime.date.fromisoformat(n["date"])).days, k) for k, n in enumerate(notices)
                if k not in used and t["out"] in (n["amount"], n["amount"] + n["fee"])]
        best = min(((d, k) for d, k in gaps if 0 <= d <= NOTICE_DAYS), default=None)
        if best:
            n = notices[best[1]]
            used.add(best[1])
            t["note"] = " ".join(x for x in [n["memo"], n["bank"], n["account"]] if x)  # 有備註就當商店名稱


def pair_internal(txns, exclude=()):
    """自己帳戶間的轉帳:A 行轉出、B 行 3 天內轉入同樣金額(轉出可多手續費),兩筆都不記。
    同一帳戶當天一出一入同金額(更正、沖正)也不記。exclude:已經由規則認定用途的轉出,不拿來配。回傳配到的交易 index 集合。"""
    used = set(exclude)
    ins = [i for i, t in enumerate(txns) if t["in"]]
    for i, o in sorted(enumerate(txns), key=lambda x: x[1]["date"]):
        if not o["out"] or i in used:
            continue
        o_day = datetime.date.fromisoformat(o["date"])
        best = None
        for j in ins:
            n = txns[j]
            if j in used:
                continue
            days = (datetime.date.fromisoformat(n["date"]) - o_day).days
            if n["bank"] != o["bank"] and o["out"] - n["in"] in INTERNAL_FEES and 0 <= days <= INTERNAL_DAYS \
                    or n["bank"] == o["bank"] and n["in"] == o["out"] and days == 0:
                if best is None or days < best[0]:
                    best = (days, j)
        if best:
            used |= {i, best[1]}
    return used - set(exclude)


def card_payment(t, payments):
    """轉出金額等於某張卡帳單的繳款 / 應繳金額,且在帳單日之後的期限內 → 繳卡費。"""
    if not t["out"]:  # 只看轉出;應繳 0 元的帳單不能配到轉入
        return False
    day = datetime.date.fromisoformat(t["date"])
    return any(t["out"] == amount and 0 <= (day - datetime.date.fromisoformat(date)).days <= within
               for date, amount, within in payments)


def deposit_rule(t, rules):
    text = " ".join(x for x in [t["summary"], t["note"], str(t["out"] or t["in"])] if x)  # 金額也比對:「網銀轉帳 999」
    for pattern, category in rules:
        if re.search(pattern, text, re.IGNORECASE):
            return category
    return None


def deposit_merchant(t):
    """商店欄:刷卡類用備註;其他取備註裡的名稱(對方戶名、SHOPEE 等),沒有就用摘要。"""
    if re.search(r"刷卡|消費|保費|儲值", t["summary"]) and t["note"]:
        return t["note"]
    for tok in t["note"].split():
        if not re.search(r"\d", tok) and not re.fullmatch(r"[A-Z]{1,3}", tok):
            return tok
    return t["summary"]


def deposit_rows(ctx, bank):
    """各銀行存款對帳單:收入(薪資、利息等)和沒經過信用卡的支出(轉帳給別人、繳費、金融卡刷卡)。
    卡費、ATM 提款、自己帳戶互轉不記。某個月所有設定的銀行對帳單都到齊才記那個月,轉帳才配得完整。"""
    codes = bank.get("banks", [])
    rules = [(re.escape(k), v) for k, v in bank.get("rules", {}).items()] + DEPOSIT_RULES
    txns, months, seen = [], {}, set()
    for code, text in deposit_statements(ctx, bank):
        month = deposit.period(text)
        parsed, ok = deposit.parse(text, code)
        if not ok or month is None:
            ctx.errors.append(f"{DEPOSIT_BANKS[code][0]}對帳單 {month or '(期間不明)'}:餘額驗算不符或格式不認得,整份略過")
            continue
        months.setdefault(month, set()).add(code)
        for t in parsed:
            key = (code, t["date"], t["summary"], t["out"], t["in"], t["balance"], t["note"])
            if key not in seen:  # 前後兩期可能重疊
                seen.add(key)
                txns.append({**t, "bank": code})
    required = set(codes) - DEPOSIT_ONLY_WHEN_ACTIVE
    complete = {m for m, got in months.items() if got >= required}
    for m in sorted(set(months) - complete):
        missing = "、".join(DEPOSIT_BANKS[c][0] for c in sorted(required - months[m]))
        if m >= ctx.since.isoformat()[:7]:
            ctx.errors.append(f"存款帳戶 {m} 還缺{missing}的對帳單,這個月先不記")
    if "cathay" in codes:
        attach_notices(txns, transfer_notices(ctx))
    ruled = {i for i, t in enumerate(txns) if t["out"] and deposit_rule(t, rules) not in (None, SKIP)}
    internal = pair_internal(txns, ruled)
    rows, ids = [], {}
    for i, t in enumerate(txns):
        if i in internal or t["date"][:7] not in complete or card_payment(t, ctx.card_payments):
            continue
        category = deposit_rule(t, rules)
        if category is None:
            if t["in"]:
                continue  # 其他轉入:多半是自己帳戶或朋友還錢(代墊另外算),不記
            if re.search(r"刷卡|消費", t["summary"]):
                category = ctx.classify(t["note"])
            else:
                category = categories.UNCLASSIFIED  # 轉帳給別人、繳費等,備註留對方資訊讓使用者分類
        if category == SKIP:
            continue
        amount = t["in"] or t["out"]
        if category != "收入" and t["in"]:
            amount = -amount  # 轉入但不是收入(例如退款):記負數抵銷
        merchant = deposit_merchant(t)
        key = f"{t['bank']}acct:{unix(t['date'])}:{amount}"
        ids[key] = ids.get(key, 0) + 1
        rows.append([t["date"], amount, merchant, category, DEPOSIT_BANKS[t["bank"]][0],
                     f"{t['summary']} {t['note']}".strip(), key if ids[key] == 1 else f"{key}#{ids[key]}"])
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
SOURCES = {"taishin_card": taishin_card, "ubot_card": ubot_card, "ctbc_loan": ctbc_loan, "ctbc_card": ctbc_card_rows, "chb": chb_rows,
           "deposits": deposit_rows}

