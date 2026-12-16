"""各銀行解析器。所有帳單文字都是手寫的假資料,版面模仿 pdftotext -layout 的輸出。"""
from autobook.banks import cathay, cathay_bill, chb, ctbc, ctbc_card, taishin

TAISHIN = """\
台新信用卡帳單
+本期新增款項                1,435
消費日      入帳起息日   消費明細                       新臺幣金額   消費地   幣別   外幣金額
115/10/01   115/10/03   測試早餐店                       120         TW
115/10/02   115/10/04   EXAMPLE STORE                  1,000        JP      JPY    5,000
115/10/02   115/10/04   國外交易服務費                     15
115/10/05   115/10/05   扣繳台新信用卡款                -2,000
測試很長的商店名稱
115/10/06   115/10/07   300         TW
下半段
【注意事項】
115/10/09   115/10/09   這列在表格外面                   999
"""


def test_taishin_parse():
    rows, total = taishin.parse(TAISHIN)
    assert total == 1435
    assert [(r["date"], r["merchant"], r["amount"]) for r in rows] == [
        ("2026-10-01", "測試早餐店", 120),
        ("2026-10-02", "EXAMPLE STORE", 1015),  # 服務費併進前一筆
        ("2026-10-06", "測試很長的商店名稱下半段", 300),  # 折行明細接回來
    ]
    assert rows[1]["fee"] == 15 and rows[1]["currency"] == "JPY" and rows[1]["foreign_amount"] == "5,000"
    assert sum(r["amount"] for r in rows) == total  # 合計對得上帳單


def test_taishin_keep_payments():
    rows, _ = taishin.parse(TAISHIN, keep_payments=True)
    assert [r["amount"] for r in rows if "扣繳" in r["merchant"]] == [-2000]


def test_taishin_richart_payment_is_not_spending():
    """用 Richart Life 繳卡費時,繳款列名稱不同,也不能算成消費。"""
    text = """\
台新信用卡帳單
+本期新增款項                  120
消費日      入帳起息日   消費明細                       新臺幣金額   消費地   幣別   外幣金額
115/10/01   115/10/03   測試早餐店                       120         TW
115/10/05   115/10/05   Richart Life繳款              -2,000
【注意事項】
"""
    rows, total = taishin.parse(text)
    assert [r["amount"] for r in rows] == [120] and sum(r["amount"] for r in rows) == total
    kept, _ = taishin.parse(text, keep_payments=True)
    assert [r["amount"] for r in kept] == [120, -2000]


def test_taishin_long_merchant_squeezes_columns():
    """商店名稱很長時,金額、折算日、消費地、幣別黏在同一欄,要拆開。"""
    text = """\
台新信用卡帳單
+本期新增款項                1,234
消費日      入帳起息日   消費明細                       新臺幣金額   消費地   幣別   外幣金額
115/10/01   115/10/03   LONG FAKE SHOP NAME TOKYO          1,234 1003 JP JPY   5,000.00
【注意事項】
"""
    (row,), total = taishin.parse(text)
    assert (row["amount"], row["country"], row["currency"], row["foreign_amount"]) == (1234, "JP", "JPY", "5,000.00")
    assert row["merchant"] == "LONG FAKE SHOP NAME TOKYO" and total == 1234


def test_taishin_header_split_across_lines():
    """有的月份「入帳起息日」被折成兩行,表頭還是要認得。"""
    text = """\
台新信用卡帳單
+本期新增款項                  120
          入帳起息
消費日                消費明細                            新臺幣金額 外幣折算日 消費地 幣 別      外幣金額
             日
115/10/01   115/10/03   測試早餐店                       120         TW
【注意事項】
"""
    rows, total = taishin.parse(text)
    assert [r["amount"] for r in rows] == [120] == [total]


CATHAY_BILL = """\
國泰世華銀行 信用卡帳單 115年10月
正卡本期消費        1,815
10/01  10/03  測試餐廳                         300  1234  TW
10/02  10/04  ANTHROPIC                      1,000  1234  US  USD  30.00  10/03
10/02  10/04  國外交易手續費 -ANTHRO              15  1234
10/05  10/06  測試保險 03/12                     500  1234
"""


def test_cathay_bill_parse():
    rows, total, parsed_total = cathay_bill.parse(CATHAY_BILL)
    assert total == parsed_total == 1815
    by_name = {r["merchant"]: r for r in rows}
    assert by_name["ANTHROPIC"]["amount"] == 1015 and by_name["ANTHROPIC"]["fee"] == 15
    assert by_name["測試保險 03/12"]["installment"] is True
    assert by_name["測試餐廳"]["installment"] is False
    assert len(rows) == 3  # 手續費已併掉


def test_cathay_bill_foreign_refund():
    """國外退款的外幣金額也是負數,不能整列漏掉。"""
    text = """\
國泰世華銀行 信用卡帳單 115年10月
正卡本期消費          230
10/01  10/03  測試餐廳                         300  1234  TW
10/10  10/12  EXAMPLE REFUND                   -70  1234  US  USD  -2.30  10/11
"""
    rows, total, parsed_total = cathay_bill.parse(text)
    assert total == parsed_total == 230
    refund = next(r for r in rows if r["merchant"] == "EXAMPLE REFUND")
    assert refund["amount"] == -70 and refund["foreign_amount"] == "-2.30"


def test_cathay_bill_no_spending():
    """當月沒消費時帳單沒有「正卡本期消費」這一行,不能當掉。"""
    text = "國泰世華銀行 信用卡帳單 115年02月\n您本月消費明細如下:\n本期應繳總額        -100\n"
    rows, total, parsed_total = cathay_bill.parse(text)
    assert rows == [] and total == parsed_total == 0


def test_cathay_bill_missing_total_with_rows_mismatches():
    """有明細卻找不到合計時,驗算要對不上(整份略過),不能默默當成 0 收下。"""
    text = "國泰世華銀行 信用卡帳單 115年02月\n02/01  02/03  測試餐廳                         300  1234  TW\n"
    rows, total, parsed_total = cathay_bill.parse(text)
    assert total == 0 and parsed_total == 300


def test_cathay_bill_year_rollover():
    assert cathay_bill.to_iso("12/28", 2027, 1) == "2026-12-28"  # 一月帳單裡的十二月消費
    assert cathay_bill.to_iso("01/03", 2027, 1) == "2027-01-03"


CATHAY_MAIL = """\
<p>卡號後4碼:5678</p><table>
<tr><td>卡別</td><td>行動卡號後4碼</td><td>授權日期</td><td>授權時間</td><td>消費地區</td></tr>
<tr><td>正卡</td><td>&nbsp;</td><td>2026/10/01</td><td>12:30</td><td>TW</td></tr>
<tr><td>消費金額</td><td>商店名稱</td><td>消費類別</td><td>備註</td></tr>
<tr><td>NT$1,234</td><td>測試餐廳</td><td>餐飲</td><td>&nbsp;</td></tr>
</table>"""


def test_cathay_notification():
    [t] = cathay.parse(CATHAY_MAIL)
    assert t == {"date": "2026-10-01", "time": "12:30", "region": "TW", "card": "5678", "mobile_card": "",
                 "amount": 1234, "merchant": "測試餐廳", "category": "餐飲"}


CHB = """\
12345678901234 115/10/05 09:00:00 115/10/05 薪水 TWD 0.00 50,000.00 60,000.00
12345678901234 115/10/10 10:00:00 115/10/10 繳費 TWD 500.00 0.00 59,500.00 0912000000
臺幣存款總計:59,500.00
"""


def test_chb_balance_check():
    txns, ok = chb.parse(CHB)
    assert ok
    assert [(t["summary"], t["out"], t["in"]) for t in txns] == [("薪水", 0, 50000), ("繳費", 500, 0)]
    assert txns[1]["note"] == "0912000000"


def test_chb_balance_mismatch():
    _, ok = chb.parse(CHB.replace("59,500.00 0912", "59,400.00 0912"))  # 餘額不連續
    assert not ok


def test_ctbc_loan():
    text = "  12345***6789*  2020/01/01~2050/01/01  1,000,000  2026/10/15  10,000  900,000\n"
    assert ctbc.parse(text) == [{"account": "12345***6789*", "last_payment_date": "2026-10-15",
                                 "last_payment_amount": 10000, "balance": 900000}]


CTBC_CARD = """\
  115/10/29    1,000    500    0    1,000    0    +500
  115/10/01   115/10/03     300   1234  TW
  115/10/02   115/10/04     185   1234  JP  JPY  1,000
  115/10/02   115/10/04      15   1234
  115/10/20    -1,000
"""


def test_ctbc_card_parse():
    # OCR 結果:每列 (日期集合, 商店名稱);手續費那列 OCR 漏掉了,要靠日期往後找
    merchants = [({"115/10/01", "115/10/03"}, "測試早餐"), ({"115/10/02", "115/10/04"}, "TEST SHOP"),
                 ({"115/10/20"}, "")]
    charges, info = ctbc_card.parse(CTBC_CARD, merchants)
    assert [(c["merchant"], c["amount"], c["fee"]) for c in charges] == [("測試早餐", 300, 0), ("TEST SHOP", 200, 15)]
    assert sum(c["amount"] for c in charges) == info["new"] == 500
    assert info["due"] == 500 and info["closing"] == "2026-10-29"
    assert [p["amount"] for p in info["payments"]] == [-1000]
    assert info["unnamed"] == []


def test_ctbc_card_without_ocr():
    charges, info = ctbc_card.parse(CTBC_CARD, [])  # 淨值表只要金額
    assert sum(c["amount"] for c in charges) == 500 and len(info["unnamed"]) == 2
