"""用 IMAP + 應用程式密碼讀 Gmail。"""
import email
import imaplib
import re

from taishin import load_env



def connect():
    """登入並以唯讀選取「所有郵件」(資料夾名稱是中文編碼,用 \\All 旗標找)。"""
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    env = load_env()
    imap.login(env["GMAIL_USER"], env["GMAIL_APP_PASSWORD"])
    _, boxes = imap.list()
    all_mail = next(re.search(rb'"([^"]+)"$', b).group(1).decode() for b in boxes if rb"\All" in b)
    imap.select(f'"{all_mail}"', readonly=True)
    return imap


def search(imap, sender, since):
    """回傳寄件者為 sender、日期 >= since(datetime.date)的信件(email.message.Message)。"""
    _, data = imap.search(None, "FROM", f'"{sender}"', "SINCE", since.strftime("%d-%b-%Y"))
    messages = []
    for num in data[0].split():
        _, fetched = imap.fetch(num, "(RFC822)")
        messages.append(email.message_from_bytes(fetched[0][1]))
    return messages


def html_body(message):
    part = next(p for p in message.walk() if p.get_content_type() == "text/html")
    return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8")
