"""autobook init 的問答與設定檔產生、autobook schedule 的排程內容。"""
import plistlib
from pathlib import Path

import pytest

from autobook import config, schedule, setup


def scripted(answers):
    it = iter(answers)
    return lambda prompt="": next(it)


def test_init_writes_loadable_config(tmp_path):
    read = scripted([
        "me@example.com",      # Gmail 帳號
        "n",                   # 不用 Google 試算表
        "",                    # Excel 路徑用預設
        "y", "",               # 台新:讀,不設起始日
        "n",                   # 國泰
        "y", "2026-10-27",     # 中信卡:讀,有起始日
        "n", "n", "n",         # 聯邦卡、中信房貸、彰銀
        "y", "taishin, cathay", "", "",  # 存款帳戶:台新和國泰,國泰資料夾用預設,不設起始日
        "y", "2027-06-01", "",  # 發票:讀,金鑰到期日,不設起始日
    ])
    secret = scripted(["abcd efgh ijkl mnop", 'pw"with\\quote', "中信密碼", "A123456789", "inv_fake"])  # 應用程式密碼、台新、中信、存款、發票
    cfg = setup.collect(read=read, secret=secret)

    file = tmp_path / "config.toml"
    file.write_text(setup.to_toml(cfg), encoding="utf-8")
    loaded = config.load(file)
    assert loaded["gmail"] == {"user": "me@example.com", "app_password": "abcdefghijklmnop"}  # 空白拿掉
    assert loaded["output"] == {"type": "excel", "path": "~/Documents/記帳.xlsx"}
    assert loaded["banks"] == {"taishin_card": {"pdf_password": 'pw"with\\quote'},  # 特殊字元照原樣
                               "ctbc_card": {"pdf_password": "中信密碼", "start": "2026-10-27"},
                               "deposits": {"pdf_password": "A123456789", "banks": ["taishin", "cathay"],
                                            "cathay_dir": "~/Documents/國泰對帳單"},
                               "einvoice": {"api_key": "inv_fake", "expires": "2027-06-01"}}


def test_init_rejects_bad_date():
    read = scripted(["me@example.com", "n", "", "y", "2026/10/27"])
    with pytest.raises(ValueError):
        setup.collect(read=read, secret=scripted(["x", "x"]))


def test_launchd_plist():
    cfg = Path("/cfg/config.toml")
    plist = plistlib.loads(schedule.launchd_plist("/bin/autobook", cfg, 22, 5))
    assert plist["ProgramArguments"] == ["/bin/autobook", "run", "--config", str(cfg)]
    assert plist["StartCalendarInterval"] == {"Hour": 22, "Minute": 5}
    assert "/opt/homebrew/bin" in plist["EnvironmentVariables"]["PATH"]  # 找得到 pdftotext


def test_windows_cmd_quotes_paths():
    cmd = schedule.windows_cmd(r"C:\Users\王 小明\autobook.exe", Path(r"C:\設定\config.toml"))
    assert r'"C:\Users\王 小明\autobook.exe" run --config "' in cmd  # 路徑有空白也能跑
    assert cmd.endswith("2>&1\r\n")
