"""讀 Gmail、解析各銀行資料、去重後寫進記帳檔(Excel 或 Google 試算表)。

每筆依日期年份寫到同名工作表(例如「2026」),工作表不存在就建立。ID 已存在的不重寫。

電子發票和刷卡是同一筆消費的兩份紀錄,金額相同、日期差 1 天內就併成一列(ID 欄接上兩邊的 ID):
發票先到,之後帳單進來會併進發票那列;刷卡先記,發票進來會把品項補進那列的備註。
"""
import datetime

from autobook import analysis, categories, gmail, sources
from autobook.store import open_store


def write_rows(store, rows, dry_run):
    """回傳實際新增(試跑時是會新增)的列。"""
    added = []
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
        added += new
    return added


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
                      if " cathay:" in f" {r[6]}" and "cathaybill:" not in r[6]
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


def tokens(row):
    return row[6].split()


def invoice_only(row):
    """只有發票、還沒併進刷卡紀錄的列。"""
    return bool(row[6]) and all(t.startswith("einvoice:") for t in tokens(row))


def no_invoice(row):
    return not any(t.startswith("einvoice:") for t in tokens(row)) and row[3] != "收入"


def onto_invoice(old, new):
    """刷卡紀錄併進發票列:商店、類別、日期用發票的(較準),來源、備註、ID 接上刷卡的。"""
    return [old[0], new[1], old[2], old[3], f"{old[4]}+{new[4]}",
            "; ".join(x for x in [old[5], new[5]] if x), " ".join(tokens(old) + tokens(new))]


def invoice_onto(old, new):
    """發票併進既有列:只補品項和 ID,其他保留(可能被使用者改過);原本未分類的改用發票的類別。"""
    category = new[3] if old[3] == categories.UNCLASSIFIED else old[3]
    return [old[0], old[1], old[2] or new[2], category, f"{old[4]}+發票",
            "; ".join(x for x in [old[5], f"發票 {new[5]}"] if x), " ".join(tokens(old) + tokens(new))]


def merge(store, rows, ok, combine, dry_run, pending=()):
    """rows 每筆找記帳表裡金額相同、日期差 1 天內、ok(既有列) 的列(日期最近的優先),找到就換成 combine(既有列, 新列)。
    pending:本次執行新增的列,試跑時還沒寫入,也拿來配對(只印出,不更新)。回傳找不到的,交給 write_rows 新增。"""
    pending = list(pending)
    sheets = {y: store.read(y) for y in sorted({r[0][:4] for r in rows})}
    ids = {t for rs in sheets.values() for r in rs for t in tokens(r)} | {t for r in pending for t in tokens(r)}
    unmatched, updates = [], []
    for row in rows:
        if row[6] in ids:
            unmatched.append(row)  # 已經記過,交給 write_rows 略過
            continue
        day = datetime.date.fromisoformat(row[0])
        candidates = [(abs((datetime.date.fromisoformat(r[0]) - day).days), where, i)
                      for where, rs in [("sheet", sheets[row[0][:4]]), ("pending", pending)]
                      for i, r in enumerate(rs) if r[1] == row[1] and ok(r)]
        candidates = [c for c in candidates if c[0] <= 1]
        if not candidates:
            unmatched.append(row)
            continue
        _, where, i = min(candidates)
        target = sheets[row[0][:4]] if where == "sheet" else pending
        old, target[i] = target[i], combine(target[i], row)  # 換掉後 ok() 不再成立,不會被重複配對
        print(f"合併{'(本次新增的列)' if where == 'pending' else f' {row[0][:4]} 列{i + 2}'}:"
              f"{old[0]} {old[1]} {old[2] or old[5]}({old[4]})← {row[4]} {row[2]}")
        if where == "sheet":
            updates.append((row[0][:4], i + 2, target[i]))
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
        rows, bill, invoices = [], [], []
        # 存款對帳單最後讀:要用到各卡帳單的繳款金額,分辨哪些轉出是繳卡費
        for name, bank in sorted(banks.items(), key=lambda kv: kv[0] == "deposits"):
            if name == "einvoice":
                invoices = in_range(sources.einvoice_rows(ctx, bank), bank)
            elif name == "cathay_card":
                rows += in_range(sources.cathay_notifications(ctx), bank)
                bill = [b for b in sources.cathay_bill_rows(ctx, bank) if b[0][0] >= bank.get("start", "")]
            else:
                rows += in_range(sources.SOURCES[name](ctx, bank), bank)
    finally:
        imap.logout()

    added = write_rows(store, merge(store, rows, invoice_only, onto_invoice, dry_run), dry_run)
    # 通知信先寫入,再用國泰帳單校正(dry-run 時本次的通知信還沒寫入,帳單可能顯示成新增)
    unmatched = reconcile_cathay(store, bill, dry_run)
    added += write_rows(store, merge(store, unmatched, invoice_only, onto_invoice, dry_run), dry_run)
    # 發票最後處理,才配得到本次新增的刷卡紀錄
    write_rows(store, merge(store, invoices, no_invoice, invoice_onto, dry_run, pending=added if dry_run else ()), dry_run)
    if not dry_run:
        for name in analysis.ensure(store, cfg, {r[0][:4] for r in rows + invoices + [b[0] for b in bill]}):
            print(f"建立分析頁 {name}")
        store.save()
    return errors


def in_range(rows, bank):
    """只留設定 start 之後的交易(之前的帳可能已經記在別處)。"""
    return [r for r in rows if r[0] >= bank.get("start", "")]
