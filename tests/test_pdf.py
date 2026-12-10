"""PDF 轉文字:用程式現做的最小 PDF 跑真的 pdftotext(沒裝 poppler 就跳過)。"""
import shutil
from pathlib import Path

import pytest

from autobook.pdf import pdf_text, with_temp_pdf

needs_poppler = pytest.mark.skipif(not shutil.which("pdftotext"), reason="沒有安裝 poppler")


def tiny_pdf(text):
    """一頁、Helvetica、一行 ASCII 文字的 PDF,xref 位移照實際位置算。"""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return out


def test_temp_pdf_is_readable_by_path():
    # Windows 上開著的暫存檔不能用路徑再開,這裡確認交給 fn 時檔案已關閉
    assert with_temp_pdf(b"%PDF-1.4 test", lambda p: Path(p).read_bytes()) == b"%PDF-1.4 test"


@needs_poppler
def test_pdf_text_through_temp_file():
    text = with_temp_pdf(tiny_pdf("Statement total 1,234"), lambda p: pdf_text(p, ""))
    assert "Statement total 1,234" in text


@needs_poppler
def test_pdf_text_error_hides_password(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    with pytest.raises(RuntimeError) as e:
        pdf_text(bad, "secret-password")
    assert "secret-password" not in str(e.value)
