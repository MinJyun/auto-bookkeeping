"""PDF 轉文字(需要系統有 poppler 的 pdftotext、pdftoppm)與信件附件處理。"""
import subprocess
import tempfile
from email.header import decode_header, make_header
from pathlib import Path


def pdf_text(pdf_path, password):
    # 已知限制:poppler 只能從命令列參數收密碼(沒有 stdin、環境變數或檔案的選項),
    # 執行的瞬間同一台電腦的其他程式用 ps 看得到。說明見 README「不洩漏機密」。
    # 明確指定 UTF-8:Windows 預設用系統語系(cp950)解碼,中文會亂掉
    result = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", "-upw", password, str(pdf_path), "-"],
                            capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:  # 不用 check=True:CalledProcessError 的訊息會印出整行指令,包含密碼
        raise RuntimeError(f"pdftotext 解不開 {pdf_path}:{result.stderr.strip()}")
    return result.stdout


def roc_to_iso(roc):
    year, month, day = roc.split("/")
    return f"{int(year) + 1911}-{month}-{day}"


def attachments(message, prefix):
    """信件裡檔名以 prefix 開頭的附件內容(bytes)。"""
    return [part.get_payload(decode=True) for part in message.walk()
            if str(make_header(decode_header(part.get_filename() or ""))).startswith(prefix)]


def with_temp_pdf(data, fn):
    """把 PDF bytes 寫進暫存檔,呼叫 fn(路徑)。
    檔案先關閉再交給 fn:Windows 上開著的暫存檔不能被 pdftotext 等其他程式讀取。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "statement.pdf")
        path.write_bytes(data)
        return fn(str(path))


def pdf_attachments(message, password, prefix):
    """信件裡檔名以 prefix 開頭的 PDF 附件解密後的文字。"""
    return [with_temp_pdf(data, lambda path: pdf_text(path, password)) for data in attachments(message, prefix)]
