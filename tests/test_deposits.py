"""存款對帳單解析與記帳規則。對帳單文字都是手寫的假資料,版面模仿 pdftotext -layout 的輸出。"""
import datetime

from autobook import sources
from autobook.banks import deposit, ubot_card

# 支出 / 存入只寫一個金額,要靠餘額變化或欄位位置判斷方向
CATHAY = """\
國泰世華銀行綜合月對帳單                                           2026/10/01 ~ 2026/10/31
活期存款                                                          帳號 000000000000
   日期               交易說明   幣別    提出            存入                   餘額
2026/10/01   跨行轉入          TWD                      10,000               60,000
2026/10/02   網銀轉帳          TWD          999                               59,001
2026/10/05   薪資獎金          TWD                       50,000              109,001
2026/10/06   CD提款            TWD        2,000                              107,001
"""

ESUN = """\
                                                    對 帳 單 期 間 ：2026/10/01－2026/10/31
交易日期               摘要          提款             存款       轉入帳戶/備註                對方帳號                            餘額
115/10/16    測試配息                           902.00    12345678                                         10,902.00
115/10/18    網路非約轉帳          9,749.00                    王*明             808 0000*****0000           1,153.00
"""

TAISHIN = """\
                                                資料期間：2026/10/01~2026/10/31
     帳號             日期          摘要    支票號碼   支出金額         存入金額        帳戶餘額                     備註
000000****0000   2026/10/02   媒體轉帳            $1,000                     $9,000 台新卡費測試
000000****0000   2026/10/09   CD轉入                          $1,460         $10,460
                                                                                    999 測試旅費
"""

MEGA = """\
                                              交易期間: 115/10/01 至 115/10/31
  幣別           帳號          交易日期   次日帳註記     摘要        支出          存入            餘額              發動行             備註           交易時間
 新台幣       00000000000                                                                17,432.00                 115/09 月底餘額
 新台幣       00000000000    1151004          *   網際轉          1,500.00                  15,932.00            000-0000 1151003(19:58:49)
 新台幣       00000000000    1151022          *   利   息                     21.00                                                       1151021
 新台幣       00000000000    1151022          *   轉   帳                    8,000.00      23,953.00            000-0000 1151020(17:56:04)
"""


def test_cathay_direction_from_balance_and_column():
    txns, ok = deposit.parse(CATHAY, "cathay")
    assert ok
    assert [(t["summary"], t["out"], t["in"]) for t in txns] == [
        ("跨行轉入", 0, 10000),  # 第一筆沒有上一筆餘額,看金額落在「存入」欄
        ("網銀轉帳", 999, 0), ("薪資獎金", 0, 50000), ("CD提款", 2000, 0)]
    assert deposit.period(CATHAY) == "2026-10"


def test_esun_note_and_bank_code_not_amount():
    txns, ok = deposit.parse(ESUN, "esun")
    assert ok and deposit.period(ESUN) == "2026-10"
    assert txns[1]["out"] == 9749 and txns[1]["note"].startswith("王*明 808")  # 銀行代碼 808 不是金額


def test_taishin_continuation_note():
    txns, ok = deposit.parse(TAISHIN, "taishin")
    assert ok
    assert txns[1]["in"] == 1460 and txns[1]["note"] == "999 測試旅費"


def test_mega_missing_balance_and_spaced_summary():
    txns, ok = deposit.parse(MEGA, "mega")
    assert ok and deposit.period(MEGA) == "2026-10"
    assert [(t["summary"], t["out"], t["in"], t["balance"]) for t in txns] == [
        ("網際轉", 1500, 0, 15932), ("利息", 0, 21, None), ("轉帳", 0, 8000, 23953)]


def test_balance_mismatch():
    _, ok = deposit.parse(CATHAY.replace("107,001", "107,000"), "cathay")
    assert not ok


def txn(bank, date, out=0, inn=0, summary="轉帳", note=""):
    return {"bank": bank, "date": date, "out": out, "in": inn, "summary": summary, "note": note}


def test_pair_internal_transfers():
    txns = [txn("cathay", "2026-10-01", out=10015), txn("taishin", "2026-10-02", inn=10000),  # 跨行手續費 15
            txn("cathay", "2026-10-03", out=500), txn("cathay", "2026-10-03", inn=500),        # 同帳戶沖正
            txn("cathay", "2026-10-05", out=3000), txn("esun", "2026-10-20", inn=3000)]        # 隔太久,不算
    assert sources.pair_internal(txns) == {0, 1, 2, 3}


def test_card_payment_and_rules():
    payments = [("2026-10-01", 3168, 45)]
    assert sources.card_payment(txn("newnew", "2026-10-20", out=3168), payments)
    assert not sources.card_payment(txn("newnew", "2026-09-30", out=3168), payments)  # 帳單之前
    assert not sources.card_payment(txn("cathay", "2026-10-30", inn=50000), [("2026-10-01", 0, 45)])  # 應繳 0 元
    rules = [("網銀轉帳 999", "美容")] + sources.DEPOSIT_RULES
    assert sources.deposit_rule(txn("cathay", "d", out=999, summary="網銀轉帳"), rules) == "美容"
    assert sources.deposit_rule(txn("cathay", "d", inn=50000, summary="薪資獎金"), rules) == "收入"
    assert sources.deposit_rule(txn("taishin", "d", out=1000, summary="媒體轉帳", note="台新卡費"), rules) == sources.SKIP
    assert sources.deposit_rule(txn("cathay", "d", out=2000, summary="CD提款"), rules) == sources.SKIP
    assert sources.deposit_rule(txn("cathay", "d", out=2000, summary="電子轉出"), rules) is None


UBOT = """\
以下為您10月份之信用卡消費帳單：
                             115/10/24
入帳日     消費日                       消費明細                結匯日   幣別      外幣金額 新臺幣金額
              上期金額                                                         3,168
              上期付款金額已收到，謝謝！                                               -3,168
              測試卡－正卡 0000
  10/10   10/09   連加＊測試早餐店                          TW                                618
  10/12   09/30   TEST SHOP             LONDON          GB 10/10     TWD   1,554.00     1,554
  10/12   09/30   國外交易手續費              1554.00 TWD                                           23
+ 10/13   10/11   TEST REFUND           LONDON          GB   10/12   TWD      98.00       -98
              循環信用利息                                                                 10
              總計                                                               2,107
"""


def test_ubot_card():
    rows, new, total, bill_date = ubot_card.parse(UBOT)
    assert bill_date == "2026-10-01" and total == 2107
    assert [(r["date"], r["merchant"], r["amount"]) for r in rows] == [
        ("2026-10-09", "連加＊測試早餐店", 618),
        ("2026-09-30", "TEST SHOP", 1577),  # 手續費併進前一筆
        ("2026-10-11", "TEST REFUND", -98),
        ("2026-10-01", "循環信用利息", 10)]
    assert rows[1]["country"] == "GB" and rows[1]["currency"] == "TWD" and rows[1]["fee"] == 23
    assert sum(r["amount"] for r in rows) == new


def test_unix_id_prefix_is_stable():
    assert sources.unix("2026-10-01") == int(datetime.datetime(2026, 10, 1, tzinfo=datetime.timezone(
        datetime.timedelta(hours=8))).timestamp())


def test_deposit_merchant():
    from autobook.sources import deposit_merchant
    t = lambda summary, note="": {"summary": summary, "note": note}
    assert deposit_merchant(t("委代付", "SHOPEE")) == "SHOPEE"
    assert deposit_merchant(t("網路轉帳", "王*明 808 0000123***456")) == "王*明"
    assert deposit_merchant(t("轉帳支取", "轉入123456****7890 ATM 013-0000****1")) == "轉帳支取"
    assert deposit_merchant(t("薪資")) == "薪資"
    assert deposit_merchant(t("利息", "1150101")) == "利息"
    assert deposit_merchant(t("刷卡消費", "測試商店 台北")) == "測試商店 台北"


NOTICE = ("親愛的客戶 您好： 您於 2026/03/01 10:00:00 之即時非約定轉帳結果如下： 轉出帳號 0000111****22222 "
          "轉入銀行 812台新銀行 轉入帳號 0000333****44444 轉帳金額 1,200 手續費 15 備註 午餐 轉帳結果 交易成功 常轉帳給這個帳號嗎？")


def test_transfer_notice():
    n = deposit.transfer_notice(NOTICE)
    assert n == {"date": "2026-03-01", "from": "0000111****22222", "bank": "台新銀行", "account": "0000333****44444",
                 "amount": 1200, "fee": 15, "memo": "午餐"}
    assert deposit.transfer_notice(NOTICE.replace("交易成功", "交易失敗")) is None


def test_attach_notices():
    from autobook.sources import attach_notices, deposit_merchant
    t = lambda date, out, bank="cathay": {"date": date, "summary": "電子轉出", "out": out, "in": 0, "note": "", "bank": bank}
    txns = [t("2026-03-02", 1215), t("2026-03-02", 1200, "esun"), t("2026-03-09", 1215), t("2026-03-02", 500)]
    attach_notices(txns, [deposit.transfer_notice(NOTICE)])
    assert txns[0]["note"] == "午餐 台新銀行 0000333****44444"
    assert deposit_merchant(txns[0]) == "午餐"
    assert [x["note"] for x in txns[1:]] == ["", "", ""]  # 別家銀行、超過天數、金額不同都不配


def test_pair_internal_exclude():
    t = lambda bank, date, out=0, inn=0: {"bank": bank, "date": date, "out": out, "in": inn}
    txns = [t("cathay", "2026-02-02", out=100), t("cathay", "2026-02-04", out=100), t("esun", "2026-02-04", inn=100)]
    assert sources.pair_internal(txns) == {0, 2}
    assert sources.pair_internal(txns, exclude={0}) == {1, 2}  # 第一筆是規則認定的房貸,不能搶走配對
