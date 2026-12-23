"""解析中國信託信用卡電子帳單 PDF。

PDF 的中文是 Type 3 字型,文字層抽不出中文,所以:
- 日期、金額、卡號、消費地從文字層讀(pdftotext,準確)
- 商店名稱用 macOS Vision OCR 從頁面圖片讀,依「每一列的日期位置」對齊到文字層的列
  (需要 pyobjc-framework-Vision、pyobjc-framework-Quartz;不是 macOS 時商店名稱留空)
- 「國外交易手續費」那列(只有金額、卡號)併進前一筆
- 驗算:所有消費明細(含手續費)合計 = 摘要列的「本期帳款」

用法: python -m autobook.banks.ctbc_card <CTBC_card_Estatement_YYYMM.pdf>
"""
import getpass
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from autobook.pdf import pdf_text, roc_to_iso

ROC = r"\d{3}/\d{2}/\d{2}"
CHARGE = re.compile(rf"^\s*({ROC})\s+({ROC})\s+(?:(.+?)\s{{2,}})?(-?[\d,]+)\s+(\d{{4}})"
                    r"(?:\s+([A-Z]{2}))?(?:\s+([A-Z]{3})\s+([\d,.]+))?\s*$")
PAYMENT = re.compile(rf"^\s*({ROC})\s+(-[\d,]+)\s*$")  # 繳款列只有入帳日
SUMMARY = re.compile(rf"^\s*({ROC})\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+(-?[\d,]+)\s+([+-]?[\d,]+)\s*$")
DATE_ONLY = re.compile(rf"^{ROC}$")


def number(text):
    return int(text.replace(",", "").replace("+", ""))


def ocr(png):
    """回傳 [(y 由上往下 0–1, x 0–1, 文字)]。"""
    import Quartz
    import Vision
    from Foundation import NSURL

    src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(str(png)), None)
    image = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLanguages_(["zh-Hant", "en-US"])
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(False)
    Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, None).performRequests_error_([request], None)
    out = []
    for o in request.results():
        box = o.boundingBox()
        out.append((1 - box.origin.y - box.size.height / 2, box.origin.x, o.topCandidates_(1)[0].string()))
    return out


def ocr_merchants(pdf_path, password):
    """每一列明細(由上往下、跨頁)的 (這列 OCR 到的日期集合, 商店名稱)。列 = 左邊兩欄有日期的那一橫排。"""
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        # 密碼只能走命令列參數,限制同 autobook/pdf.py 的 pdf_text
        subprocess.run(["pdftoppm", "-r", "200", "-png", "-upw", password, str(pdf_path), f"{tmp}/p"],
                       capture_output=True, check=False)
        for png in sorted(Path(tmp).glob("p-*.png"), key=lambda p: int(p.stem.split("-")[1])):
            obs = ocr(png)
            head = {t: (y, x) for y, x, t in obs if t in ("消費暨收費摘要表", "台幣金額")}
            if len(head) < 2:
                continue
            top, left, right = head["消費暨收費摘要表"][0], head["消費暨收費摘要表"][1] - 0.01, head["台幣金額"][1] - 0.01
            anchors = sorted((y, t.strip()) for y, x, t in obs if y > top and x < left and DATE_ONLY.match(t.strip()))
            lines = []  # [(y, {日期})],同一列的兩個日期併在一起
            for y, date in anchors:
                if lines and y - lines[-1][0] < 0.005:
                    lines[-1][1].add(date)
                else:
                    lines.append((y, {date}))
            for y, dates in lines:
                parts = sorted((x, t) for oy, x, t in obs if left <= x < right and abs(oy - y) < 0.005)
                rows.append((dates, "".join(t for _, t in parts).strip()))
    return rows


def parse(text, merchants):
    """回傳 (消費列表, 摘要)。merchants 是 ocr_merchants 的結果,用日期依序對齊;對不到的列商店名稱留空。"""
    summary = next(m for m in map(SUMMARY.match, text.splitlines()) if m)
    info = {"closing": roc_to_iso(summary.group(1)), "previous": number(summary.group(2)),
            "new": number(summary.group(3)), "paid": number(summary.group(5)), "due": number(summary.group(7))}

    lines = []
    for line in text.splitlines():
        if m := CHARGE.match(line):
            lines.append({"date": roc_to_iso(m.group(1)), "post_date": roc_to_iso(m.group(2)), "merchant": "",
                          "roc": {m.group(1), m.group(2)},
                          "amount": number(m.group(4)), "card": m.group(5), "country": m.group(6) or "",
                          "currency": m.group(7) or "", "foreign_amount": m.group(8) or "", "fee": 0})
        elif m := PAYMENT.match(line):
            lines.append({"date": roc_to_iso(m.group(1)), "post_date": roc_to_iso(m.group(1)), "merchant": "繳款",
                          "roc": {m.group(1)}, "amount": number(m.group(2)), "card": "", "country": "", "currency": "",
                          "foreign_amount": "", "fee": 0, "payment": True})
    j = 0
    for row in lines:  # OCR 偶爾漏一列(例如手續費),所以往後找 3 列內日期相同的
        hit = next((k for k in range(j, min(j + 3, len(merchants))) if row["roc"] <= merchants[k][0]), None)
        if hit is not None:
            if not row.get("payment"):
                row["merchant"] = merchants[hit][1]
            j = hit + 1
    for row in lines:
        del row["roc"]

    charges = []
    for row in lines:
        if row.get("payment"):
            continue
        if not row["country"] and charges and charges[-1]["card"] == row["card"] and "手續費" in (row["merchant"] or "手續費"):
            charges[-1]["amount"] += row["amount"]  # 國外交易手續費
            charges[-1]["fee"] += row["amount"]
        else:
            charges.append(row)
    info["payments"] = [r for r in lines if r.get("payment")]
    info["unnamed"] = [r for r in charges if not r["merchant"]]
    return charges, info


def read(pdf_path, password):
    # OCR 用 macOS Vision,其他系統先不讀商店名稱(留空,分類成未分類)
    merchants = ocr_merchants(pdf_path, password) if sys.platform == "darwin" else []
    return parse(pdf_text(pdf_path, password), merchants)


if __name__ == "__main__":
    txns, info = read(sys.argv[1], getpass.getpass("PDF 密碼:"))
    for t in txns:
        print("\t".join(str(v) for v in t.values()))
    total = sum(t["amount"] for t in txns)
    print(f"\n{len(txns)} 筆,合計 {total},帳單本期帳款 {info['new']}", "✅ 相符" if total == info["new"] else "❌ 不符",
          f"| 商店名稱沒對到 {len(info['unnamed'])} 筆")
