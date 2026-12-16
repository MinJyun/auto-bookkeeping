"""解析國泰世華信用卡電子帳單 PDF(需要系統有 pdftotext,密碼同中信)。

明細列:消費日  入帳起息日  交易說明  新臺幣金額  卡號後四碼  [行動卡號後四碼]  [國家  幣別  [外幣金額  折算日]]
- 「國外交易手續費 -ANTHRO」併進同一天、商店名稱以 ANTHRO 開頭的那筆,另留 fee 欄
- 分期款(交易說明結尾是「期數/總期數」)標記 installment:原消費當初已記全額,不再記
- 驗算:所有明細(含手續費、分期款)合計 = 「正卡本期消費」

用法: python -m autobook.banks.cathay_bill <信用卡電子帳單消費明細_YYYMM.pdf>
"""
import getpass
import re
import sys

from autobook.pdf import pdf_text

LINE = re.compile(
    r"^\s*(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(.+?)\s{2,}(-?[\d,]+)\s+\d{4}(?:\s+\d{4})?"
    r"(?:\s+([A-Z]{2}))?(?:\s+([A-Z]{3}))?(?:\s+(-?[\d,.]+)\s+\d{2}/\d{2})?\s*$"
)
FEE = re.compile(r"^國外交易手續費\s*-(\S+)")
INSTALLMENT = re.compile(r"\s\d{2}/\d{2}$")


def to_iso(mmdd, bill_year, bill_month):
    month, day = mmdd.split("/")
    year = bill_year - 1 if int(month) > bill_month else bill_year  # 一月帳單裡的十二月消費
    return f"{year}-{month}-{day}"


def parse(text):
    """回傳 (交易列表, 帳單上的正卡本期消費)。"""
    head = re.search(r"信用卡帳單\s*(\d+)年(\d+)月", text)
    bill_year, bill_month = int(head.group(1)) + 1911, int(head.group(2))
    # 當月沒有消費時帳單不印「正卡本期消費」這一行,視為 0;若其實有明細,驗算會對不上而整份略過
    m = re.search(r"正卡本期消費\s+(-?[\d,]+)", text)
    total = int(m.group(1).replace(",", "")) if m else 0

    lines, fees = [], []
    for m in map(LINE.match, text.splitlines()):
        if not m:
            continue
        row = {
            "date": to_iso(m.group(1), bill_year, bill_month),
            "post_date": to_iso(m.group(2), bill_year, bill_month),
            "merchant": m.group(3).strip(),
            "amount": int(m.group(4).replace(",", "")),
            "country": m.group(5) or "",
            "currency": m.group(6) or "",
            "foreign_amount": m.group(7) or "",
            "fee": 0,
        }
        row["installment"] = bool(INSTALLMENT.search(row["merchant"]))
        (fees if FEE.match(row["merchant"]) else lines).append(row)

    parsed_total = sum(r["amount"] for r in lines + fees)
    for f in fees:
        prefix = FEE.match(f["merchant"]).group(1)
        target = next((r for r in lines if r["date"] == f["date"] and r["merchant"].startswith(prefix)), None)
        if target is None:  # 找不到對應的消費就獨立成一筆
            lines.append(f)
        else:
            target["amount"] += f["amount"]
            target["fee"] += f["amount"]
    return lines, total, parsed_total


if __name__ == "__main__":
    txns, total, parsed_total = parse(pdf_text(sys.argv[1], getpass.getpass("PDF 密碼:")))
    for t in txns:
        print("\t".join(str(v) for v in t.values()))
    print(f"\n{len(txns)} 筆,明細合計 {parsed_total},帳單正卡本期消費 {total}",
          "✅ 相符" if parsed_total == total else "❌ 不符")
