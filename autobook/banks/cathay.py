"""解析國泰世華「消費彙整通知」信件。

每筆消費在 HTML 裡是兩組「標題列 + 資料列」:
  卡別 | 行動卡號後4碼 | 授權日期 | 授權時間 | 消費地區
  消費金額 | 商店名稱 | 消費類別 | 備註
空欄位是 &nbsp;(非特約商店沒有商店名稱、部分交易沒有消費地區)。
金額是授權時的新臺幣金額,外幣交易實際請款以帳單為準。

用法: python -m autobook.banks.cathay [起始日 YYYY-MM-DD,預設 30 天前]
"""
import datetime
import html
import re
import sys
from email.header import decode_header, make_header

from autobook import config, gmail

SENDER = "service@pxbillrc01.cathaybk.com.tw"
SUBJECT = "消費彙整通知"


def cells(row_html):
    return [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)]


def parse(body):
    card = re.search(r"卡號後4碼[:：]\s*(\d{4})", body)
    rows = [cells(r) for r in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)]
    txns = []
    for header, data in zip(rows, rows[1:]):
        if header[:1] == ["卡別"]:
            _, mobile_card, date, time, region = data
            txns.append({
                "date": date.replace("/", "-"),
                "time": time,
                "region": region,
                "card": card.group(1) if card else "",
                "mobile_card": mobile_card,
            })
        elif header[:1] == ["消費金額"]:
            amount, merchant, category, _note = data
            txns[-1].update({
                "amount": int(amount.removeprefix("NT$").replace(",", "")),
                "merchant": merchant,
                "category": category,
            })
    return txns


def fetch(imap, since, errors):
    txns = []
    for m in gmail.search(imap, SENDER, since, errors):
        if SUBJECT in str(make_header(decode_header(m["Subject"]))):
            txns += parse(gmail.html_body(m))
    return txns


if __name__ == "__main__":
    since = (datetime.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1
             else datetime.date.today() - datetime.timedelta(days=30))
    imap, errors = gmail.connect(config.load()), []
    try:
        txns = fetch(imap, since, errors)
    finally:
        imap.logout()
    for e in errors:
        print("❌", e)
    for t in txns:
        print("\t".join(str(v) for v in t.values()))
    print(f"\n{len(txns)} 筆,合計 {sum(t['amount'] for t in txns)}")
