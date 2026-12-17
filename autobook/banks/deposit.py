"""解析各銀行存款對帳單(綜合對帳單)的活存交易明細。

每家銀行版面不同,但都是「日期 摘要 … 金額 … 餘額 備註」的表格。這裡每家用一組 SPEC 描述:
交易列的樣式、金額的寫法、表頭(用來判斷金額在支出欄還是存入欄)。
支出 / 存入先看餘額變化(上一筆餘額 ± 金額 = 這筆餘額),第一筆或沒印餘額時才看金額落在哪一欄。
最後用餘額串起來驗算,對不上就整份不用。

回傳的交易:{"date", "time", "summary", "out", "in", "balance", "note", "account"}
balance 為 None 表示該列沒印餘額(兆豐只在當天最後一筆印)。

用法: python -m autobook.banks.deposit <銀行> <對帳單.pdf>
"""
import getpass
import re
import sys
from dataclasses import dataclass

from autobook.pdf import pdf_text

INT = r"\$?\d{1,3}(?:,\d{3})*"
DEC = INT + r"\.\d{2}"


@dataclass
class Spec:
    line: str                  # 交易列的 regex,要有 date、summary、rest 群組(可另有 account、time)
    amount: str                # 金額的 regex(有些銀行一定有小數 .00,用來和備註裡的銀行代碼區分)
    header: str                # 表頭列的 regex(同一列要找得到 out_word、in_word)
    out_word: str
    in_word: str
    date: str = "iso"          # iso:2026/01/02;roc:115/01/02;roc7:1150102
    balance: bool = True       # 每列最後一個金額是餘額
    continuation: bool = False  # 交易列下一行可能是備註(轉帳附言)
    opening: str = r"承轉結餘|上期餘額|月底餘額"  # 期初餘額列:不是交易,但餘額拿來驗算第一筆
    end: str = r"消費明細|訊息公告"  # 交易表格結束(後面可能是金融卡消費明細等別的表)


SPECS = {
    "cathay": Spec(
        line=r"^\s*(?P<date>\d{4}/\d{2}/\d{2})\s+(?P<summary>\S+)\s+TWD\s+(?P<rest>.*)$",
        amount=INT, header=r"交易說明.*提出.*存入.*餘額", out_word="提出", in_word="存入"),
    "taishin": Spec(
        line=r"^\s*(?P<account>\d{6}\*{4}\d{4})\s+(?P<date>\d{4}/\d{2}/\d{2})\s+(?P<summary>\S+)\s+(?P<rest>.*)$",
        amount=r"\$\d{1,3}(?:,\d{3})*", header=r"摘要.*支出金額.*存入金額.*帳戶餘額", out_word="支出金額", in_word="存入金額",
        continuation=True),
    "esun": Spec(
        line=r"^\s*(?P<date>1\d{2}/\d{2}/\d{2})\s+(?P<summary>\S+)\s+(?P<rest>.*)$",
        amount=DEC, header=r"摘要\s+提款\s+存款", out_word="提款", in_word="存款", date="roc"),
    "fubon": Spec(
        line=r"^\s*(?:(?P<account>\S+)\s+)?(?P<date>20\d{2}/\d{2}/\d{2})\s+(?P<summary>\S+)\s+(?P<rest>.*)$",
        amount=DEC, header=r"日期\s+摘要\s+支出\s+收入\s+餘額", out_word="支出", in_word="收入"),
    "newnew": Spec(
        line=r"^\s*(?P<date>1\d{2}/\d{2}/\d{2})\s+(?P<summary>\S+)\s+(?P<rest>.*)$",
        amount=INT, header=r"摘要.*支出金額.*收入金額.*餘額", out_word="支出金額", in_word="收入金額", date="roc"),
    "mega": Spec(
        line=r"^\s*新台幣\s+\d+\s+(?P<date>1\d{6})\s+\*?\s*(?P<summary>[^\d\s](?:[^\d]*?[^\d\s])?)\s+(?P<rest>\d.*)$",
        amount=DEC, header=r"摘要\s+支出\s+存入\s+餘額", out_word="支出", in_word="存入", date="roc7"),
}


def number(text):
    return int(float(text.replace(",", "").replace("$", "")))


def to_iso(text, style):
    if style == "iso":
        return text.replace("/", "-")
    if style == "roc":
        y, m, d = text.split("/")
    else:
        y, m, d = text[:3], text[3:5], text[5:]
    return f"{int(y) + 1911}-{m}-{d}"


PERIOD = re.compile(r"(\d{3,4})\s*/\s*(\d{1,2})\s*/\s*\d{1,2}\s*[~－至-]\s*\d{3,4}\s*/")


def period(text):
    """對帳單期間的起始月份 YYYY-MM(找不到回 None)。各家寫法:2026/11/01~2026/11/30、115/11/1~115/11/30、
    115/11/01 至 115/11/30、2026/10/01－2026/10/31。"""
    m = PERIOD.search(text)
    if not m:
        return None
    year = int(m.group(1))
    return f"{year + 1911 if year < 1000 else year}-{int(m.group(2)):02d}"


def parse(text, bank):
    """回傳 (交易列表, 餘額驗算是否通過)。"""
    spec = SPECS[bank]
    line_re, amount_re, header_re = re.compile(spec.line), re.compile(rf"(?<![\w*/.-]){spec.amount}(?![\w*/.-])"), re.compile(spec.header)
    txns, columns, prev_balance, account = [], None, None, ""
    lines = text.splitlines()
    ok = True
    for i, line in enumerate(lines):
        if header_re.search(line):
            columns = (line.index(spec.out_word) + len(spec.out_word), line.index(spec.in_word) + len(spec.in_word),
                       line.rfind("餘額") + 2 if "餘額" in line else None)
            prev_balance = None  # 新的帳戶區塊(換帳戶或換頁時;換頁後第一筆改看金額在哪一欄)
            continue
        if re.search(spec.end, line):
            columns = None
            continue
        if columns is not None and re.search(spec.opening, line):
            found = amount_re.findall(line)
            prev_balance = number(found[-1]) if found else prev_balance
            continue
        m = line_re.match(line)
        if not m or columns is None:
            continue
        rest_start = m.start("rest")
        amounts = [(a.group(), rest_start + a.end()) for a in amount_re.finditer(m.group("rest"))]
        if not amounts:
            continue
        note = amount_re.sub(" ", m.group("rest"))
        balance = None
        if spec.balance and len(amounts) >= 2:
            balance, balance_end = number(amounts[-1][0]), amounts[-1][1]
            amounts = amounts[:-1]
        elif spec.balance and len(amounts) == 1 and spec.date != "roc7":
            continue  # 只有一個數字(例如餘額列)不是交易
        value, end = number(amounts[0][0]), amounts[0][1]
        shift = balance_end - columns[2] if balance is not None and columns[2] is not None else 0
        direction = None
        if prev_balance is not None and balance is not None:
            if prev_balance - value == balance:
                direction = "out"
            elif prev_balance + value == balance:
                direction = "in"
        if direction is None:  # 看金額比較靠近哪一欄;表頭字和數字的對齊差多少,用餘額欄量出來校正
            direction = "out" if abs(end - shift - columns[0]) < abs(end - shift - columns[1]) else "in"
        if spec.continuation and i + 1 < len(lines) and lines[i + 1].strip() and not line_re.match(lines[i + 1]) \
                and not header_re.search(lines[i + 1]) and len(lines[i + 1]) - len(lines[i + 1].lstrip()) > 40:
            note += " " + lines[i + 1].strip()
        if "account" in m.groupdict() and m.group("account"):
            account = m.group("account")
        summary = re.sub(r"\s+", "", m.group("summary"))
        if balance is not None and prev_balance is not None:
            expected = prev_balance - value if direction == "out" else prev_balance + value
            ok = ok and expected == balance
        txns.append({
            "date": to_iso(m.group("date"), spec.date),
            "time": (m.groupdict().get("time") or ""),
            "summary": summary,
            "out": value if direction == "out" else 0,
            "in": value if direction == "in" else 0,
            "balance": balance,
            "note": re.sub(r"\s+", " ", note).strip(),
            "account": account,
        })
        if balance is not None:
            prev_balance = balance
        elif prev_balance is not None:
            prev_balance = prev_balance - value if direction == "out" else prev_balance + value
    return txns, ok  # 沒有交易的月份也算通過


if __name__ == "__main__":
    txns, ok = parse(pdf_text(sys.argv[2], getpass.getpass("PDF 密碼:")), sys.argv[1])
    for t in txns:
        print("\t".join(str(v) for v in t.values()))
    print(f"\n{len(txns)} 筆,餘額驗算", "✅ 相符" if ok else "❌ 不符")


# 國泰 CUBE App 轉帳通知信:國泰對帳單不印對方帳號,用通知信補上
NOTICE = re.compile(r"您於\s*(\d{4})/(\d{2})/(\d{2})\s.*?轉出帳號\s*(\S+)\s*轉入銀行\s*(\S+)\s*轉入帳號\s*(\S+)\s*"
                    r"轉帳金額\s*([\d,]+)\s*手續費\s*([\d,]+)\s*備註\s*(.*?)\s*轉帳結果\s*(\S+)", re.S)


def transfer_notice(text):
    """通知信文字(已去 HTML 標籤)→ {date, from, bank, account, amount, fee, memo};不是成功的轉帳回傳 None。"""
    m = NOTICE.search(text)
    if not m or "成功" not in m[10]:
        return None
    return {"date": f"{m[1]}-{m[2]}-{m[3]}", "from": m[4], "bank": re.sub(r"^\d{3}", "", m[5]), "account": m[6],
            "amount": int(m[7].replace(",", "")), "fee": int(m[8].replace(",", "")), "memo": m[9].strip()}
