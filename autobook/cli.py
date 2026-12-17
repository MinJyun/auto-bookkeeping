"""命令列入口:autobook init | run | schedule | analysis,用 autobook <指令> -h 看參數。"""
import argparse
import datetime
import sys

from autobook import analysis, config, schedule, setup
from autobook.store import open_store
from autobook.run import run


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # 輸出導到檔案時 Windows 預設用 cp950,印 ⚠️ 會出錯
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="autobook", description="從 Gmail 的帳單與對帳單自動記帳")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="讀信、解析、寫進記帳檔")
    p.add_argument("since", nargs="?", type=datetime.date.fromisoformat,
                   help="從這天起的信(YYYY-MM-DD),預設 40 天前,涵蓋每月一次的帳單")
    p.add_argument("--dry-run", action="store_true", help="只印出要新增的列,不寫入")
    p.add_argument("--config", help="設定檔路徑,預設依序找 AUTOBOOK_CONFIG、目前目錄、使用者設定目錄")
    p = sub.add_parser("init", help="問答式建立設定檔")
    p.add_argument("--config", help=f"設定檔要寫到哪裡,預設 {config.user_dir() / 'config.toml'}")
    p = sub.add_parser("schedule", help="設定每天自動執行(macOS launchd、Windows 工作排程器)")
    p.add_argument("--time", default="22:00", help="每天幾點跑(HH:MM),預設 22:00")
    p.add_argument("--remove", action="store_true", help="取消每日排程")
    p.add_argument("--dry-run", action="store_true", help="只印出會建立的排程,不安裝")
    p.add_argument("--config", help="排程要用的設定檔,預設同 run 的找法")
    p = sub.add_parser("analysis", help="重建分析頁(類別欄位有變、或分析頁被改亂時用)")
    p.add_argument("years", nargs="*", help="要重建的年份,預設今年")
    p.add_argument("--config", help="設定檔路徑,預設同 run 的找法")
    args = parser.parse_args(argv)

    if args.command == "init":
        setup.main(args.config)
        return
    if args.command == "schedule":
        if args.remove:
            schedule.remove()
        else:
            hour, minute = map(int, args.time.split(":"))
            config.load(args.config)  # 先確認設定檔讀得到、格式正確
            schedule.install(config.find(args.config), hour, minute, args.dry_run)
        return

    cfg = config.load(args.config)
    if args.command == "analysis":
        store = open_store(cfg)
        years = args.years or [str(datetime.date.today().year)]
        made = analysis.ensure(store, cfg, years, rebuild=True)
        store.save()
        for name in made:
            print(f"已重建 {name}")
        for year in sorted(set(years) - {n[:4] for n in made}):
            print(f"沒有 {year} 的記帳表,略過")
        return
    since = args.since or datetime.date.today() - datetime.timedelta(days=40)
    errors = run(cfg, since, args.dry_run)
    for e in errors:
        print("❌", e)
    sys.exit(1 if errors else 0)
