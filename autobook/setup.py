"""autobook init:問答式建立 config.toml。

每一題都可以直接按 Enter 用預設值;密碼輸入時不會顯示。寫完會試著登入 Gmail,確認帳號密碼正確。
"""
import datetime
import getpass
import json
from pathlib import Path

from autobook import config, gmail
from autobook.sources import DEPOSIT_BANKS

BANK_NAMES = {  # 設定檔名稱 → 問答時顯示的說明(順序即問答順序)
    "taishin_card": "台新信用卡帳單",
    "cathay_card": "國泰世華信用卡(消費通知信 + 帳單)",
    "ctbc_card": "中國信託信用卡帳單",
    "ubot_card": "聯邦銀行信用卡帳單",
    "ctbc_loan": "中國信託對帳單裡的房貸還款",
    "chb": "彰化銀行綜合對帳單(薪水、利息、繳費)",
    "deposits": "存款帳戶對帳單(薪水、利息、轉帳、繳費)",
    "einvoice": "電子發票(要有「發票存摺」App)",
}


def ask(prompt, default="", read=input):
    suffix = f" [{default}]" if default else ""
    return read(f"{prompt}{suffix}:").strip() or default


def yes(prompt, default=False, read=input):
    answer = read(f"{prompt} [{'Y/n' if default else 'y/N'}]:").strip().lower()
    return default if not answer else answer.startswith("y")


def to_toml(cfg):
    """只處理本檔產生的結構:section → {key: 字串},banks 底下多一層。字串用 JSON 跳脫,和 TOML 基本字串相容。"""
    lines = []
    for section, body in cfg.items():
        if section == "banks":
            for bank, values in body.items():
                lines += ["", f"[banks.{bank}]", *[f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in values.items()]]
        else:
            lines += ["", f"[{section}]", *[f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in body.items()]]
    return "# autobook 設定檔(含密碼,不要分享或放進 git)。說明見 config.example.toml。\n" + "\n".join(lines) + "\n"


def collect(read=input, secret=getpass.getpass):
    """問答,回傳設定 dict。read、secret 可換掉,方便測試。"""
    def ask_(prompt, default="", hidden=False):
        if hidden:
            return secret(f"{prompt}:").strip()
        return ask(prompt, default, read=read)

    print("== Gmail ==")
    print("需要 Gmail 應用程式密碼(Google 帳戶 → 安全性 → 兩步驟驗證 → 應用程式密碼),不是登入密碼。")
    cfg = {"gmail": {"user": ask_("Gmail 帳號"), "app_password": ask_("應用程式密碼(16 碼)", hidden=True).replace(" ", "")}}

    print("\n== 記帳結果寫到哪裡 ==")
    if yes("寫進 Google 試算表?(要先建服務帳戶,見 README;選否就寫本機 Excel)", read=read):
        cfg["output"] = {"type": "google_sheet", "sheet_id": ask_("試算表 ID(網址 /d/ 後面那段)"),
                         "service_account": ask_("服務帳戶金鑰檔路徑", "service_account.json")}
    else:
        cfg["output"] = {"type": "excel", "path": ask_("Excel 檔案路徑", "~/Documents/記帳.xlsx")}

    print("\n== 要讀的銀行 ==")
    print("PDF 密碼是帳單附件的開啟密碼,規則寫在銀行寄的帳單通知信裡。")
    cfg["banks"] = {}
    for name, label in BANK_NAMES.items():
        if not yes(f"讀{label}?", read=read):
            continue
        if name == "einvoice":
            print("  金鑰在發票存摺 App:個人設定 → 隱私與通知 → 我的金鑰")
            bank = {"api_key": ask_("  發票存摺金鑰(inv_ 開頭)", hidden=True)}
            expires = ask_("  金鑰到期日(YYYY-MM-DD,到期前會提醒,直接 Enter 跳過)")
            if expires:
                datetime.date.fromisoformat(expires)
                bank["expires"] = expires
        elif name == "deposits":
            codes = "、".join(f"{c}({v[0]})" for c, v in DEPOSIT_BANKS.items())
            banks = [c.strip() for c in ask_(f"  要讀哪幾家,用逗號分開。可用:{codes}").split(",") if c.strip()]
            if unknown := [c for c in banks if c not in DEPOSIT_BANKS]:
                raise ValueError(f"不認得的銀行:{', '.join(unknown)}")
            bank = {"pdf_password": ask_("  對帳單 PDF 密碼(各家通常是身分證字號,英文大寫)", hidden=True), "banks": banks}
            if "cathay" in banks:
                print("  國泰不寄對帳單附件,要自己從 CUBE 網銀下載 PDF 放進資料夾")
                bank["cathay_dir"] = ask_("  國泰對帳單資料夾", "~/Documents/國泰對帳單")
        else:
            bank = {"pdf_password": ask_(f"  {label} PDF 密碼", hidden=True)}
        start = ask_("  從哪天開始記(YYYY-MM-DD,之前的帳已經記在別處才要填,直接 Enter 跳過)")
        if start:
            datetime.date.fromisoformat(start)  # 格式錯就直接報錯,不寫進設定
            bank["start"] = start
        cfg["banks"][name] = bank
    return cfg


def check_gmail(cfg):
    try:
        gmail.connect(cfg).logout()
        return True
    except Exception as e:  # 登入失敗的例外種類很多(帳密錯、沒開 IMAP、網路),都只要顯示訊息
        print(f"⚠️ Gmail 登入失敗:{e}")
        return False


def main(path=None):
    target = Path(path).expanduser() if path else config.user_dir() / "config.toml"
    if target.exists() and not yes(f"{target} 已經存在,要覆蓋嗎?"):
        print("沒有變更。")
        return
    cfg = collect()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(to_toml(cfg), encoding="utf-8")
    target.chmod(0o600)  # 含密碼,只有自己能讀
    print(f"\n已寫入 {target}")
    cfg["_dir"] = target.parent
    if check_gmail(cfg):
        print("✅ Gmail 登入成功。先試跑:autobook run --dry-run")
    else:
        print(f"請確認帳號、應用程式密碼,以及 Gmail 已開啟 IMAP,再修改 {target}")
