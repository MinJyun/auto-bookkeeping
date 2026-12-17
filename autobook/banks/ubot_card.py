"""解析聯邦銀行信用卡電子帳單 PDF(需要系統有 pdftotext,密碼是身分證字號)。

明細每列:入帳日  消費日  消費明細  [消費地] [國別 結匯日 幣別 外幣金額]  新臺幣金額
「國外交易手續費」「國外交易結匯手續費」各自一列,併進前一筆。日期只有月/日,年份看帳單結帳日。

用法: python -m autobook.banks.ubot_card <UBOT_Estatement_YYYMM.pdf>
"""
import getpass
import re
import sys

from autobook.pdf import pdf_text

LINE = re.compile(r"^\s*\+?\s*(\d{2})/(\d{2})\s+(\d{2})/(\d{2})\s+(.+?)\s+(-?[\d,]+)\s*$")
FOREIGN = re.compile(r"\s([A-Z]{2})(?:\s+\d{2}/\d{2})?\s+([A-Z]{3})\s+([\d,]+\.\d{2})$")
DOMESTIC = re.compile(r"\s([A-Z]{2})$")
FEE = re.compile(r"^國外交易(結匯)?手續費")
BILL_DATE = re.compile(r"(1\d{2})/(\d{2})/(\d{2})")
BILL_MONTH = re.compile(r"以下為您(\d{2})月份之信用卡消費帳單")
CHARGE = re.compile(r"^\s*(循環信用利息|違約金|年費)\s+(-?[\d,]+)\s*$")  # 沒有日期的費用列,日期記結帳日


def number(text):
    return int(text.replace(",", ""))


def amount_after(label, text):
    m = re.search(rf"{label}\s+(-?[\d,]+)\s*$", text, re.MULTILINE)
    return number(m.group(1)) if m else 0


def parse(text):
    """回傳 (交易列表, 本期新增金額, 帳單應繳總計, 帳單月份的 1 號)。本期新增 = 總計 − 上期金額 − 上期付款(負數)。"""
    bill = BILL_DATE.search(text)
    bill_year, bill_month = int(bill.group(1)) + 1911, int(BILL_MONTH.search(text).group(1))
    if bill_month > int(bill.group(2)):  # 找到的日期在跨年後(例如 12 月帳單印的繳款截止日在隔年 1 月)
        bill_year -= 1
    bill_date = f"{bill_year}-{bill_month:02d}-01"
    rows = []
    for line in text.splitlines():
        if c := CHARGE.match(line):
            rows.append({"date": bill_date, "post_date": bill_date, "merchant": c.group(1), "amount": number(c.group(2)),
                         "country": "", "currency": "", "foreign_amount": ""})
            continue
        m = LINE.match(line)
        if not m:
            continue
        post_m, post_d, month, day, desc, amount = m.groups()

        def iso(mm, dd):
            year = bill_year - 1 if int(mm) > bill_month else bill_year  # 12 月消費出現在 1 月帳單
            return f"{year}-{mm}-{dd}"

        desc = desc.strip()
        country = currency = foreign = ""
        if f := FOREIGN.search(desc):
            country, currency, foreign = f.groups()
            desc = desc[:f.start()]
        elif d := DOMESTIC.search(desc):
            country = d.group(1)
            desc = desc[:d.start()]
        merchant = re.split(r"\s{2,}", desc.strip())[0]
        rows.append({"date": iso(month, day), "post_date": iso(post_m, post_d), "merchant": merchant,
                     "amount": number(amount), "country": country, "currency": currency, "foreign_amount": foreign})
    total = amount_after("總計", text)
    new = total - amount_after("上期金額", text) - amount_after("上期付款金額已收到，謝謝！", text)
    return merge_fees(rows), new, total, bill_date


def merge_fees(rows):
    merged = []
    for r in rows:
        if FEE.match(r["merchant"]) and merged:
            merged[-1]["amount"] += r["amount"]
            merged[-1]["fee"] += r["amount"]
        else:
            merged.append({**r, "fee": 0})
    return merged


if __name__ == "__main__":
    rows, new, total, bill_date = parse(pdf_text(sys.argv[1], getpass.getpass("PDF 密碼:")))
    for r in rows:
        print("\t".join(str(v) for v in r.values()))
    s = sum(r["amount"] for r in rows)
    print(f"\n結帳日 {bill_date},{len(rows)} 筆,合計 {s},本期新增 {new}", "✅ 相符" if s == new else "❌ 不符")
