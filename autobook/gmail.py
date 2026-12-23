"""用 IMAP + 應用程式密碼讀 Gmail。"""
import email
import imaplib
import re
from email.utils import getaddresses


def connect(cfg):
    """登入並以唯讀選取「所有郵件」(資料夾名稱依語言而不同,用 \\All 旗標找)。"""
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    imap.login(cfg["gmail"]["user"], cfg["gmail"]["app_password"])
    _, boxes = imap.list()
    all_mail = next(re.search(rb'"([^"]+)"$', b).group(1).decode() for b in boxes if rb"\All" in b)
    imap.select(f'"{all_mail}"', readonly=True)
    imap.verify_sender = cfg["gmail"].get("verify_sender", True)
    return imap


def org_domain(domain):
    """寄件網域的組織網域:bill.example.com.tw → example.com.tw、mail.example.com → example.com。"""
    labels = domain.lower().strip(".").split(".")
    return ".".join(labels[-3:] if labels[-1] == "tw" and labels[-2:-1] in (["com"], ["org"], ["net"], ["gov"], ["edu"])
                    else labels[-2:])


def auth_results(message):
    """Gmail 收信時的驗證結果 [(方法, 結果, {屬性: 值})]。
    只看最上面那個 Authentication-Results:它由 Gmail 加上,更下面的可能是寄件者自己塞的。"""
    header = re.sub(r"\s+", " ", str(message.get("Authentication-Results", "")))
    header = re.sub(r'"(?:\\.|[^"\\])*"', "", header)  # 引號、括號裡可能有寄件者能控制的字,先拿掉
    while (stripped := re.sub(r"\([^()]*\)", "", header)) != header:
        header = stripped
    server, *parts = header.split(";")
    if server.strip().lower() != "mx.google.com":
        return []
    results = []
    for part in parts:
        pairs = [tok.partition("=")[::2] for tok in part.split() if "=" in tok]
        if pairs:
            results.append((pairs[0][0].lower(), pairs[0][1].lower(), {k.lower(): v.lower() for k, v in pairs[1:]}))
    return results


def is_genuine(message, sender):
    """From 位址正好是 sender,而且 Gmail 驗過真的是那個網域寄的。
    有 DMARC 結果就以它為準;網域沒設 DMARC 時,要有同組織網域的 SPF 或 DKIM 通過。"""
    froms = getaddresses([str(v) for v in message.get_all("From", [])])
    if len(froms) != 1 or froms[0][1].lower() != sender.lower():  # IMAP 的 FROM 連顯示名稱都比對,不能只靠它
        return False
    domain = sender.rpartition("@")[2].lower()
    results = auth_results(message)
    dmarc = [(result, props) for method, result, props in results if method == "dmarc"]
    if dmarc:
        # 子網域沿用上層的 DMARC 設定時,Gmail 的 header.from 寫的是組織網域
        return all(result == "pass" and org_domain(props.get("header.from", "")) == org_domain(domain)
                   for result, props in dmarc)
    for method, result, props in results:
        signer = {"spf": props.get("smtp.mailfrom"), "dkim": props.get("header.i") or props.get("header.d")}.get(method)
        if result == "pass" and signer and org_domain(signer.rpartition("@")[2]) == org_domain(domain):
            return True
    return False


def load(imap, nums, sender, errors):
    """下載信件,略過寄件者驗證不過的(偽造的帳單會記進假交易),並記進 errors。"""
    messages = []
    for num in nums:
        _, fetched = imap.fetch(num, "(RFC822)")
        message = email.message_from_bytes(fetched[0][1])
        if not getattr(imap, "verify_sender", True) or is_genuine(message, sender):
            messages.append(message)
            continue
        error = (f"{sender} {message['Date']} 的信沒通過寄件者驗證,可能是偽造的,已略過"
                 "(確認是真的可在設定 [gmail] 加 verify_sender = false)")
        if error not in errors:  # 同一封信可能被不同來源各讀一次
            errors.append(error)
    return messages


def search(imap, sender, since, errors):
    """回傳寄件者為 sender、日期 >= since(datetime.date)的信件(email.message.Message)。"""
    _, data = imap.search(None, "FROM", f'"{sender}"', "SINCE", since.strftime("%d-%b-%Y"))
    return load(imap, data[0].split(), sender, errors)


def html_body(message):
    part = next(p for p in message.walk() if p.get_content_type() == "text/html")
    return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8")
