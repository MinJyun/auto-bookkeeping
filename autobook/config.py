"""讀設定檔 config.toml。

找設定檔的順序:--config 指定的路徑 → 環境變數 AUTOBOOK_CONFIG → 目前目錄的 config.toml → 使用者設定目錄
(macOS ~/Library/Application Support/autobook/、Windows %APPDATA%\\autobook\\、其他 ~/.config/autobook/)。
設定裡的相對路徑以設定檔所在目錄為準。格式見 config.example.toml。
"""
import os
import sys
import tomllib
from pathlib import Path

BANKS = {"taishin_card", "cathay_card", "ctbc_card", "ctbc_loan", "chb", "einvoice", "deposits", "ubot_card"}


def user_dir():
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "autobook"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / "autobook"
    return Path.home() / ".config" / "autobook"


def find(path=None):
    candidates = [path, os.environ.get("AUTOBOOK_CONFIG"), "config.toml", user_dir() / "config.toml"]
    for c in candidates:
        if c and Path(c).expanduser().is_file():
            return Path(c).expanduser().resolve()
    raise SystemExit(f"找不到設定檔 config.toml(找過目前目錄與 {user_dir()}),請照 config.example.toml 建一份")


def load(path=None):
    file = find(path)
    cfg = tomllib.loads(file.read_text(encoding="utf-8"))
    cfg["_dir"] = file.parent
    for section, key in [("gmail", "user"), ("gmail", "app_password"), ("output", "type")]:
        if not cfg.get(section, {}).get(key):
            raise SystemExit(f"設定檔 {file} 缺少 [{section}] {key}")
    unknown = set(cfg.get("banks", {})) - BANKS
    if unknown:
        raise SystemExit(f"設定檔 {file} 有不認得的銀行:{'、'.join(sorted(unknown))}(支援:{'、'.join(sorted(BANKS))})")
    return cfg


def path(cfg, value):
    """設定裡的路徑:展開 ~,相對路徑以設定檔目錄為準。"""
    p = Path(value).expanduser()
    return p if p.is_absolute() else cfg["_dir"] / p
