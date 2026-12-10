"""解析中信銀行電子對帳單 PDF 裡的房貸列(需要系統有 pdftotext)。

這份 PDF 的中文字無法抽出文字(字型沒有 Unicode 對照),所以只靠數字欄位的排列來辨識:
貸款帳號  起日~迄日  貸款本金  最近一次還款日期  最近一次還款金額  貸款餘額

用法: python -m autobook.banks.ctbc samples/CTBC_Bank_Estatement_11511.pdf
"""
import getpass
import re
import sys

from autobook.pdf import pdf_text

LOAN_LINE = re.compile(
    r"(\d+\*+\d+\*)\s+\d{4}/\d{2}/\d{2}~\d{4}/\d{2}/\d{2}\s+([\d,.]+)"
    r"\s+(\d{4})/(\d{2})/(\d{2})\s+([\d,.]+)\s+([\d,.]+)"
)


def number(text):
    return int(float(text.replace(",", "")))


def parse(text):
    loans = []
    for m in LOAN_LINE.finditer(text):
        loans.append({
            "account": m.group(1),
            "last_payment_date": f"{m.group(3)}-{m.group(4)}-{m.group(5)}",
            "last_payment_amount": number(m.group(6)),
            "balance": number(m.group(7)),
        })
    return loans


if __name__ == "__main__":
    text = pdf_text(sys.argv[1], getpass.getpass("PDF 密碼:"))
    loans = parse(text)
    for loan in loans:
        print(loan)
    if not loans:
        print("❌ 找不到房貸列,帳單格式可能變了")
