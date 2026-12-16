"""解析台新信用卡電子帳單 PDF(需要系統有 pdftotext)。

用法: python -m autobook.banks.taishin <TSB_Creditcard_Estatement_YYYYMM.pdf>
"""
import getpass
import re
import sys

from autobook.pdf import pdf_text, roc_to_iso

DATE_LINE = re.compile(r"^\s*(\d{3}/\d{2}/\d{2})\s+(\d{3}/\d{2}/\d{2})\s+(.*)$")
AMOUNT = re.compile(r"^(-?[\d,]+)(?: \d{4})?$")  # 金額,後面可能黏著外幣折算日
AMOUNT_HEAD = re.compile(r"^(-?[\d,]+)(?: \d{4})?(?:\s+(\S.*))?$")  # 金額開頭,後面可能黏著折算日、消費地、幣別
# 繳卡費那列的名稱:自動轉帳扣繳,或自己在 Richart Life 繳款
PAYMENTS = ("扣繳台新信用卡款", "Richart Life繳款")
FEE = "國外交易服務費"


def parse(text, keep_payments=False):
    """回傳 (交易列表, 帳單上的本期新增款項)。keep_payments 保留繳卡費那列(負數),算淨值時用。"""
    statement_total = int(re.search(r"\+本期新增款項\s+([\d,]+)", text).group(1).replace(",", ""))

    rows = []
    in_table = False
    head = ""           # 折行明細的上半段,等待下一個日期列
    waiting_tail = False  # 上一筆是折行明細,下一個非日期列是它的下半段
    for line in text.splitlines():
        # 有的月份「入帳起息日」被折成兩行,所以也認「新臺幣金額」
        if "消費日" in line and ("入帳起息日" in line or "新臺幣金額" in line):
            in_table = True
            continue
        if not in_table or not line.strip():
            continue
        if line.lstrip().startswith("【"):
            break

        m = DATE_LINE.match(line)
        if not m:
            if waiting_tail:
                rows[-1]["merchant"] += line.strip()
                waiting_tail = False
            else:
                head = line.strip()
            continue

        fields = re.split(r"\s{2,}", m.group(3).strip())
        if AMOUNT.match(fields[0]):  # 折行:這一列沒有明細文字
            merchant, rest = head, fields
            waiting_tail = True
        else:
            merchant, rest = fields[0], fields[1:]
            waiting_tail = False
        head = ""

        # 商店名稱很長時欄位間只剩一個空白,「金額 [折算日] 消費地 幣別」會黏在同一欄,先拆開
        m_amt = AMOUNT_HEAD.match(rest[0])
        amount = int(m_amt.group(1).replace(",", ""))
        extra = (m_amt.group(2) or "").split() + rest[1:]  # 可能是 [消費地] 或 [消費地, 幣別, 外幣金額]
        rows.append({
            "date": roc_to_iso(m.group(1)),
            "post_date": roc_to_iso(m.group(2)),
            "merchant": merchant,
            "amount": amount,
            "country": extra[0] if extra else "",
            "currency": extra[1] if len(extra) > 1 else "",
            "foreign_amount": extra[2] if len(extra) > 2 else "",
        })

    if not keep_payments:
        rows = [r for r in rows if not any(p in r["merchant"] for p in PAYMENTS)]
    return merge_fees(rows), statement_total


def merge_fees(rows):
    """把「國外交易服務費」併進緊接在前的那筆消費。"""
    merged = []
    for r in rows:
        if r["merchant"].startswith(FEE) and merged:
            merged[-1]["amount"] += r["amount"]
            merged[-1]["fee"] = r["amount"]
        else:
            merged.append({**r, "fee": 0})
    return merged


if __name__ == "__main__":
    text = pdf_text(sys.argv[1], getpass.getpass("PDF 密碼:"))
    rows, statement_total = parse(text)
    for r in rows:
        print("\t".join(str(v) for v in r.values()))
    total = sum(r["amount"] for r in rows)
    print(f"\n{len(rows)} 筆,合計 {total},帳單本期新增款項 {statement_total}",
          "✅ 相符" if total == statement_total else "❌ 不符")
