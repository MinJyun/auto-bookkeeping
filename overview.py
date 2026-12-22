"""總覽快照:讀記帳表、淨值表,輸出 JSON 給總覽頁面用。只讀不寫。

用法:python overview.py --out snapshot.json
"""
import argparse
import datetime
import json
import re
from zoneinfo import ZoneInfo

import networth
from autobook.store import serial_to_iso

RECENT = 20


def number(v):
    """Sheet 的值轉數字:UNFORMATTED 已是數字;字串去掉 NT$、逗號(「-NT$483」→ -483);空的當 0。"""
    if isinstance(v, (int, float)):
        return v
    s = re.sub(r"[NT$,\s]", "", str(v))
    if not s:
        return 0
    n = float(s)
    return int(n) if n.is_integer() else n


def iso(v):
    """日期轉 YYYY-MM-DD:序號(UNFORMATTED)或「2022/11/26」這類字串。"""
    if isinstance(v, (int, float)):
        return serial_to_iso(v)
    return datetime.date.fromisoformat(str(v).strip().replace("/", "-")).isoformat()


def optional(v):
    """空格回 None(不是 0),其餘同 number。"""
    return None if v == "" else number(v)


def filled(row, n):
    return row + [""] * (n - len(row))


def get(session, api, rng, errors, what, missing=None):
    """missing:分頁不存在時改呼叫它、回傳它的結果(新年度的分頁要等第一次寫入才建立);沒給就跟其他錯誤一樣記進 errors。"""
    resp = session.get(f"{api}/values/{rng}", params={"valueRenderOption": "UNFORMATTED_VALUE"})
    if not resp.ok:
        message = resp.json().get("error", {}).get("message", "")
        # 分頁不存在時 API 回 400「Unable to parse range: …」,其他 400 不算
        if missing and resp.status_code == 400 and message.startswith("Unable to parse range"):
            return missing()
        errors.append(f"{what}讀不到({resp.status_code}):{message}")
        return None
    return resp.json().get("values", [])


def bookkeeping(session, year, errors):
    out = {"yearly": [], "monthly": [], "categories": [], "recent": []}
    rows = get(session, networth.BOOKKEEPING_API, "統計!A5:I", errors, "記帳表「統計」分頁")
    if rows is not None:
        for r in map(lambda r: filled(r, 9), rows):
            if str(r[0]).strip().isdigit() and any(x != "" for x in r[1:4]):  # 年度總覽:只留有數字的年份
                out["yearly"].append({"year": int(number(r[0])), "income": number(r[1]),
                                      "expense": number(r[2]), "balance": number(r[3])})
            if str(r[5]).strip().isdigit() and 1 <= int(r[5]) <= 12:
                out["monthly"].append({"month": int(r[5]), "income": number(r[6]),
                                       "expense": number(r[7]), "balance": number(r[8])})
    rows = get(session, networth.BOOKKEEPING_API, "統計!A21:B", errors, "記帳表「統計」支出類別")
    if rows is not None:
        for r in rows:
            if not r or r[0] == "":
                break  # 類別表到空列為止
            out["categories"].append({"category": r[0], "amount": number(filled(r, 2)[1])})
        out["categories"].sort(key=lambda c: c["amount"], reverse=True)
    rows = get(session, networth.BOOKKEEPING_API, f"{year}!A2:F", errors, f"記帳表「{year}」分頁",
               missing=lambda: None)  # 新的一年還沒記帳:沒有近期消費
    if rows is not None:
        rows = [filled(r, 6) for r in rows if r and r[0] != ""]
        rows.sort(key=lambda r: iso(r[0]))
        out["recent"] = [{"date": iso(r[0]), "amount": number(r[1]), "category": r[3],
                          "note": str(r[5] or r[2])}  # 備註空的就用商店
                         for r in reversed(rows[-RECENT:])]
    return out


def net_worth(session, errors):
    rows = get(session, networth.API, f"{networth.TAB}!A1:AL", errors, "淨值表")
    if rows is None:
        email = json.load(open("service_account.json"))["client_email"]
        errors.append(f"需要主人把淨值表共用給服務帳戶 {email}(檢視者即可)")
        return []
    header = rows[0]
    col = {name: i for i, name in enumerate(header) if name}
    # 帳戶區:「日期」後到第一個空白表頭為止;股票淨值、期貨帳戶另計,其餘(銀行、電子支付、現金)算現金
    end = header.index("", 1) if "" in header[1:] else len(header)
    accounts = header[1:end]
    stocks = [c for c in accounts if c.endswith("股票淨值")]
    futures = [c for c in accounts if c.endswith("期貨帳戶")]
    cash = [c for c in accounts if c not in stocks + futures]

    def total(r, cols):
        return sum(number(r[col[c]]) for c in cols)

    out = []
    for r in rows[1:]:
        if not r or r[0] == "":
            continue
        r = filled(r, len(header))
        out.append({"date": iso(r[0]), "net_worth": number(r[col["淨值"]]), "mortgage": number(r[col["房貸剩餘"]]),
                    "property": number(r[col["房產價值"]]), "total_assets": number(r[col["總資產"]]),
                    "cash_accounts": total(r, cash), "stocks": total(r, stocks), "futures": total(r, futures)})
    return sorted(out, key=lambda x: x["date"])


DAILY = {"market_value": "持股市值", "cash": "現金", "unsettled": "未交割淨額", "total": "帳戶總值",
         "unrealized": "未實現損益", "net_deposit": "累計淨注資", "real_pnl": "真實累計損益"}
HOLDING = {"stock": "股名", "shares": "股數", "avg_cost": "平均成本", "price": "市價", "market_value": "市值",
           "unrealized": "未實現損益", "unrealized_pct": "未實現損益率"}


def table(session, tab, errors, missing=None):
    """讀淨值表某分頁,回傳 (欄名→索引, 資料列);讀不到回 None 並記進 errors。missing 同 get。"""
    rows = get(session, networth.API, f"'{tab}'!A1:Z", errors, f"淨值表「{tab}」分頁", missing)
    if not rows:
        return None
    return {name: i for i, name in enumerate(rows[0]) if name}, [filled(r, len(rows[0])) for r in rows[1:]]


def table_or_last_year(session, tab, year, errors):
    """當年的分頁還沒建立時改讀前一年的;兩年都沒有才記進 errors。"""
    last = f"淨值表「{tab} {year}」還沒建立,前一年「{tab} {year - 1}」分頁也"
    return table(session, f"{tab} {year}", errors,
                 missing=lambda: get(session, networth.API, f"'{tab} {year - 1}'!A1:Z", errors, last))


def stocks_daily(session, year, errors):
    out = []
    for account in ["元富", "玉山"]:
        t = table_or_last_year(session, f"每日總覽-{account}", year, errors)
        if t is None:
            continue
        col, rows = t
        for r in rows:
            values = {k: optional(r[col[name]]) for k, name in DAILY.items()}
            if r[0] == "" or all(v is None for v in values.values()):
                continue  # 整列空白
            out.append({"date": iso(r[0]), "account": account, **values})
    return sorted(out, key=lambda x: x["date"])


def holdings_latest(session, year, errors):
    t = table_or_last_year(session, "每日持股", year, errors)
    if t is None:
        return []
    col, rows = t
    rows = [r for r in rows if r[0] != "" and r[col["股名"]] != ""]
    if not rows:
        return []
    latest = max(iso(r[0]) for r in rows)
    return [{"date": latest, "account": r[col["帳戶"]],
             **{k: r[col[name]] if k == "stock" else optional(r[col[name]]) for k, name in HOLDING.items()}}
            for r in rows if iso(r[0]) == latest]


def pnl_daily(session, year, errors):
    """淨值表「總收益 <年>」分頁的每日收益,舊到新;回傳 (每日列表, 加總)。"""
    t = table(session, f"總收益 {year}", errors, missing=lambda: None)  # 不拿去年的收益充當今年
    if t is None:
        return [], 0
    col, rows = t
    out = sorted(({"date": iso(r[col["日期"]]), "pnl": number(r[col["收益"]])}
                  for r in rows if r[col["日期"]] != "" and r[col["收益"]] != ""), key=lambda x: x["date"])
    total = round(sum(x["pnl"] for x in out), 2)  # 浮點加總的尾差
    return out, int(total) if total == int(total) else total


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    out_path = parser.parse_args().out
    now = datetime.datetime.now(ZoneInfo("Asia/Taipei"))
    session = networth.sheets()
    errors = []
    pnl, pnl_ytd = pnl_daily(session, now.year, errors)
    snapshot = {"generated_at": now.isoformat(timespec="seconds"), **bookkeeping(session, now.year, errors),
                "networth": net_worth(session, errors), "stocks_daily": stocks_daily(session, now.year, errors),
                "holdings_latest": holdings_latest(session, now.year, errors),
                "pnl_daily": pnl, "pnl_ytd": pnl_ytd, "errors": errors}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2)
    for e in errors:
        print("❌", e)
