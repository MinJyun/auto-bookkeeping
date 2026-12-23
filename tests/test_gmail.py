"""寄件者驗證:只收位址相符、Gmail 驗證通過的信。網域都是假的。"""
import datetime
import email

import pytest

from autobook import gmail

SENDER = "bill@mail.bank.com.tw"
DMARC_PASS = "dmarc=pass (p=REJECT sp=NONE dis=NONE) header.from=mail.bank.com.tw"


def raw(sender=SENDER, auth=None, server="mx.google.com", extra=""):
    head = f"Authentication-Results: {server};\r\n       {auth}\r\n" if auth else ""
    return f"{head}{extra}From: {sender}\r\nDate: Thu, 1 Oct 2026 10:00:00 +0800\r\nSubject: x\r\n\r\nhi".encode()


def genuine(*args, **kwargs):
    return gmail.is_genuine(email.message_from_bytes(raw(*args, **kwargs)), SENDER)


@pytest.mark.parametrize("sender, auth", [
    (f"=?utf-8?B?6YqA6KGM?= <{SENDER.upper()}>", DMARC_PASS),
    (SENDER, "dmarc=pass (p=REJECT) header.from=bank.com.tw"),
    (SENDER, "dkim=pass header.i=@bank.com.tw header.s=s1 header.b=ab/c=;\r\n       spf=fail smtp.mailfrom=x@other.com"),
    (SENDER, "spf=pass (google.com: domain of x@mail.bank.com.tw designates 192.0.2.1 as permitted sender)"
             " smtp.mailfrom=bounce@send.bank.com.tw"),
])
def test_accepts_authenticated_sender(sender, auth):
    assert genuine(sender, auth)


@pytest.mark.parametrize("sender, auth", [
    (f'"{SENDER}" <a@evil.com>', "dmarc=pass header.from=evil.com"),  # 位址只出現在顯示名稱
    (f"{SENDER}.evil.com", "dmarc=pass header.from=mail.bank.com.tw.evil.com"),
    (f"a@evil.com, {SENDER}", DMARC_PASS),
    (SENDER, None),
    (SENDER, "dmarc=fail header.from=mail.bank.com.tw; spf=pass smtp.mailfrom=bank.com.tw"),
    (SENDER, "spf=pass smtp.mailfrom=a@evil.com.tw; dkim=pass header.i=@evil.com.tw"),  # 不能只比 .com.tw
    (SENDER, "spf=softfail smtp.mailfrom=bill@mail.bank.com.tw"),
    (SENDER, f'spf=pass (domain of "x; {DMARC_PASS} "@evil.com) smtp.mailfrom="x; {DMARC_PASS} "@evil.com'),
])
def test_rejects_spoofed_sender(sender, auth):
    assert not genuine(sender, auth)


def test_only_trusts_topmost_gmail_result():
    assert not genuine(auth=DMARC_PASS, server="mx.evil.com")
    forged = f"Authentication-Results: mx.google.com; {DMARC_PASS}\r\n"
    assert not genuine(auth="spf=none smtp.mailfrom=a@evil.com", extra=forged)


class FakeImap:
    def __init__(self, *messages):
        self.messages = messages

    def search(self, *_):
        return "OK", [b" ".join(b"%d" % i for i in range(len(self.messages)))]

    def fetch(self, num, _):
        return "OK", [(b"", self.messages[int(num)])]


def test_search_skips_and_reports_spoofed():
    imap, errors = FakeImap(raw(auth=DMARC_PASS), raw()), []
    since = datetime.date(2026, 10, 1)
    assert len(gmail.search(imap, SENDER, since, errors)) == 1
    assert len(gmail.search(imap, SENDER, since, errors)) == 1
    assert len(errors) == 1 and SENDER in errors[0]
    imap.verify_sender = False
    assert len(gmail.search(imap, SENDER, since, [])) == 2
