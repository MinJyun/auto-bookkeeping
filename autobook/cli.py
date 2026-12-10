"""命令列入口:autobook run [起始日 YYYY-MM-DD] [--dry-run] [--config 路徑]"""
import argparse
import datetime
import sys

from autobook import config
from autobook.run import run


def main(argv=None):
    parser = argparse.ArgumentParser(prog="autobook", description="從 Gmail 的帳單與對帳單自動記帳")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="讀信、解析、寫進記帳檔")
    p.add_argument("since", nargs="?", type=datetime.date.fromisoformat,
                   help="從這天起的信(YYYY-MM-DD),預設 40 天前,涵蓋每月一次的帳單")
    p.add_argument("--dry-run", action="store_true", help="只印出要新增的列,不寫入")
    p.add_argument("--config", help="設定檔路徑,預設依序找 AUTOBOOK_CONFIG、目前目錄、使用者設定目錄")
    args = parser.parse_args(argv)

    cfg = config.load(args.config)
    since = args.since or datetime.date.today() - datetime.timedelta(days=40)
    errors = run(cfg, since, args.dry_run)
    for e in errors:
        print("❌", e)
    sys.exit(1 if errors else 0)
