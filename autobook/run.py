"""讀 Gmail、解析各銀行資料、去重後寫進記帳檔(Excel 或 Google 試算表)。

每筆依日期年份寫到同名工作表(例如「2026」),工作表不存在就建立。ID 已存在的不重寫。
"""
import datetime

from autobook import categories, gmail, sources
from autobook.store import open_store


def write_rows(store, rows, dry_run):
    by_year = {}
    for row in rows:
        by_year.setdefault(row[0][:4], []).append(row)

    for year, year_rows in sorted(by_year.items()):
        # 一格可能有多個 ID(通知信 + 帳單),以空白分隔
        existing = {tok for r in store.read(year) for tok in r[6].split()}
        new = sorted((r for r in year_rows if r[6] not in existing), key=lambda r: r[0])
        # 同一次執行內也去重(例如兩份對帳單列出同一次還款)
        new = list({r[6]: r for r in new}.values())
        print(f"工作表 {year}:{len(year_rows)} 筆中 {len(new)} 筆是新的")
        for r in new:
            mark = "⚠️ " if r[3] == categories.UNCLASSIFIED else "  "
            print(mark + "\t".join(str(v) for v in r))
        if new and not dry_run:
            store.append(year, new)


def reconcile_cathay(store, bill, dry_run):
    """帳單為主:帳單上的消費若找得到對應的通知信紀錄(日期差 1 天內;國內金額相同、
    國外金額差 5% 內),就把那列的金額、商店換成帳單的,類別保留(使用者可能改過),ID 欄接上帳單 ID。
    回傳找不到對應的帳單列,交給 write_rows 新增。"""
    unmatched, updates = [], []
    rows = {year: store.read(year) for year in sorted({r[0][:4] for r, _, _ in bill})}
    ids = {tok for rs in rows.values() for r in rs for tok in r[6].split()}
    for row, base, foreign in bill:
        if row[6] in ids:
            continue
        year = row[0][:4]
        bill_day = datetime.date.fromisoformat(row[0])
        match = next((i for i, r in enumerate(rows[year], start=2)
                      if r[6].startswith("cathay:") and "cathaybill:" not in r[6]
                      and abs((datetime.date.fromisoformat(r[0]) - bill_day).days) <= 1
                      and (r[1] == base or (foreign and abs(r[1] - base) <= base * 0.05))), None)
        if match is None:
            unmatched.append(row)
            continue
        old = rows[year][match - 2]
        note = "; ".join(x for x in [str(old[5]), f"帳單 {row[5]}" if row[5] else "帳單",
                                      f"通知信記 {old[1]}" if old[1] != row[1] else ""] if x)
        new = [row[0], row[1], row[2], old[3], old[4], note, f"{old[6]} {row[6]}"]
        rows[year][match - 2] = new  # 同一次執行不會再配到同一列
        updates.append((year, match, new))
        print(f"國泰帳單更新 {year} 列{match}:{old[1]} {old[2] or '(無商店)'} → {new[1]} {new[2]}")
    if updates and not dry_run:
        store.update(updates)
    return unmatched


def run(cfg, since, dry_run):
    """回傳錯誤訊息列表。"""
    banks = cfg.get("banks", {})
    errors = []
    store = open_store(cfg)
    imap = gmail.connect(cfg)
    try:
        ctx = sources.Context(imap, since, errors, cfg.get("categories"))
        rows, bill = [], []
        for name, bank in banks.items():
            if name == "cathay_card":
                rows += in_range(sources.cathay_notifications(ctx), bank)
                bill = [b for b in sources.cathay_bill_rows(ctx, bank) if b[0][0] >= bank.get("start", "")]
            else:
                rows += in_range(sources.SOURCES[name](ctx, bank), bank)
    finally:
        imap.logout()

    write_rows(store, rows, dry_run)
    # 通知信先寫入,再用國泰帳單校正(dry-run 時本次的通知信還沒寫入,帳單可能顯示成新增)
    write_rows(store, reconcile_cathay(store, bill, dry_run), dry_run)
    if not dry_run:
        store.save()
    return errors


def in_range(rows, bank):
    """只留設定 start 之後的交易(之前的帳可能已經記在別處)。"""
    return [r for r in rows if r[0] >= bank.get("start", "")]
