"""autobook schedule:每天定時執行 autobook run。

- macOS:launchd(~/Library/LaunchAgents/autobook.daily.plist),電腦睡著錯過的時間醒來後會補跑
- Windows:工作排程器(工作名稱 autobook),透過設定目錄裡的 autobook-daily.cmd 執行並把輸出寫進 log
- 其他系統:印出 crontab 的寫法

錯過一天沒關係:每次都讀最近 40 天的信,ID 已存在的不會重寫。
"""
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from autobook import config

LABEL = "autobook.daily"
TASK = "autobook"


def executable():
    """排程要執行的 autobook。優先用正在執行的這個(剛安裝時 uv 的 bin 目錄常常還不在 PATH 裡)。"""
    running = Path(sys.argv[0])
    if running.stem == "autobook" and running.is_file():
        return str(running.absolute())
    exe = shutil.which("autobook")
    if not exe:
        raise SystemExit("找不到 autobook 指令,請先用 uv tool install 安裝")
    return str(Path(exe).absolute())


def log_path():
    return config.user_dir() / "autobook.log"


def launchd_plist(exe, cfg_path, hour, minute):
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [exe, "run", "--config", str(cfg_path)],
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        # launchd 的 PATH 很短,補上 Homebrew 的位置才找得到 pdftotext
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
        "WorkingDirectory": str(cfg_path.parent),
        "StandardOutPath": str(log_path()),
        "StandardErrorPath": str(log_path()),
    })


def windows_cmd(exe, cfg_path):
    return (f'@echo off\r\nset PYTHONUTF8=1\r\n'
            f'echo === %date% %time% >> "{log_path()}"\r\n'
            f'"{exe}" run --config "{cfg_path}" >> "{log_path()}" 2>&1\r\n')


def install(cfg_path, hour, minute, dry_run):
    exe = executable()
    if sys.platform == "darwin":
        target = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        content = launchd_plist(exe, cfg_path, hour, minute)
        if dry_run:
            print(f"會寫入 {target}:\n{content.decode()}")
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        log_path().parent.mkdir(parents=True, exist_ok=True)
        domain = f"gui/{os.getuid()}"
        subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)  # 舊的先卸載,沒有也沒關係
        target.write_bytes(content)
        subprocess.run(["launchctl", "bootstrap", domain, str(target)], check=True)
    elif sys.platform == "win32":
        wrapper = config.user_dir() / "autobook-daily.cmd"
        command = ["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", f"{hour:02d}:{minute:02d}",
                   "/TN", TASK, "/TR", f'"{wrapper}"']
        if dry_run:
            print(f"會寫入 {wrapper}:\n{windows_cmd(exe, cfg_path)}\n會執行:{' '.join(command)}")
            return
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_text(windows_cmd(exe, cfg_path), encoding="mbcs")  # cmd 檔要用系統語系編碼,路徑才不會亂碼
        subprocess.run(command, check=True)
    else:
        print("這個系統請自己加進 crontab(crontab -e):")
        print(f"{minute} {hour} * * * {exe} run --config {cfg_path} >> {log_path()} 2>&1")
        return
    print(f"✅ 每天 {hour:02d}:{minute:02d} 執行 autobook run,輸出寫到 {log_path()}")


def remove():
    if sys.platform == "darwin":
        target = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
        target.unlink(missing_ok=True)
    elif sys.platform == "win32":
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], capture_output=True)
        (config.user_dir() / "autobook-daily.cmd").unlink(missing_ok=True)
    else:
        print("請用 crontab -e 刪掉 autobook 那一行")
        return
    print("已取消每日排程")
