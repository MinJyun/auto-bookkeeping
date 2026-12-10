"""解析彰化銀行綜合對帳單 PDF 的數位存款交易明細(需要系統有 pdftotext,密碼同中信)。

每列:帳號  交易日期 時間  記帳日  摘要  TWD  支出金額  存入金額  餘額  備註

用法: python -m autobook.banks.chb <彰銀綜合對帳單.pdf>
"""
import getpass
import re
import sys

from autobook.pdf import pdf_text, roc_to_iso

TXN_LINE = re.compile(
    r"^\s*\S+\s+(\d{3}/\d{2}/\d{2}) (\d{2}:\d{2}):\d{2}\s+\d{3}/\d{2}/\d{2}\s+(\S+)\s+TWD"
    r"\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})\s*(.*)$"
)


def number(text):
    return int(float(text.replace(",", "")))


def parse(text):
    """回傳 (交易列表, 餘額驗算是否通過)。"""
    txns = [{
        "date": roc_to_iso(m.group(1)),
        "time": m.group(2),
        "summary": m.group(3),
        "out": number(m.group(4)),
        "in": number(m.group(5)),
        "balance": number(m.group(6)),
        "note": m.group(7).strip(),
    } for m in map(TXN_LINE.match, text.splitlines()) if m]

    total = re.search(r"臺幣存款總計:\s*([\d,]+\.\d{2})", text.replace("：", ":"))
    ok = bool(txns) and bool(total) and txns[-1]["balance"] == number(total.group(1))
    for prev, cur in zip(txns, txns[1:]):
        ok = ok and prev["balance"] - cur["out"] + cur["in"] == cur["balance"]
    return txns, ok


if __name__ == "__main__":
    txns, ok = parse(pdf_text(sys.argv[1], getpass.getpass("PDF 密碼:")))
    for t in txns:
        print("\t".join(str(v) for v in t.values()))
    print(f"\n{len(txns)} 筆,餘額驗算", "✅ 相符" if ok else "❌ 不符")
