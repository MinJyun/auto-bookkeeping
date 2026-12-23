"""讀「發票存摺」App 的電子發票(手機條碼歸戶的發票)。

透過發票存摺官方的 MCP 服務(https://github.com/mdata-group/invoice-mcp)直接用 HTTP 呼叫,不經過 AI。
金鑰在 App 的「個人設定 › 隱私與通知 › 我的金鑰」建立,唯讀,最長 180 天到期。

發票是兩個月一期,期別是「民國年 + 雙數月」,例如 11510 = 2026 年 9–10 月。
同一張發票可能被回傳不只一次(內部 id 不同,內容相同),一律以發票號碼去重。
"""
import datetime
import json

import requests

URL = "https://mdata-mcp.invos.com.tw/invoice/mcp"
TIMEOUT = (10, 60)  # 秒:(連線, 等回應),服務沒回應時不要讓每日排程卡住


def periods(since, today):
    """since 到 today 涵蓋的期別,例如 2026-09-15 ~ 2026-12-13 → ['11510', '11512']。"""
    result = []
    y, m = since.year, since.month + since.month % 2  # 奇數月併入下一個雙數月
    while (y, m - 1) <= (today.year, today.month):
        result.append(f"{y - 1911}{m:02d}")
        y, m = (y + 1, 2) if m == 12 else (y, m + 2)
    return result


class Client:
    def __init__(self, api_key):
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {api_key}",
                                     "Accept": "application/json, text/event-stream"})
        self.next_id = 0
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "autobook", "version": "1"}})
        if init.get("session_id"):
            self.session.headers["Mcp-Session-Id"] = init["session_id"]
        self.session.post(URL, json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                          timeout=TIMEOUT)

    def rpc(self, method, params):
        self.next_id += 1
        resp = self.session.post(URL, json={"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params},
                                 timeout=TIMEOUT)
        if resp.status_code == 401:
            raise RuntimeError("發票存摺金鑰無效或已過期,請在 App 重新建立後更新設定檔")
        resp.raise_for_status()
        text = resp.text
        if resp.headers.get("content-type", "").startswith("text/event-stream"):  # 規格允許用 SSE 回傳
            text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
        body = json.loads(text)
        if "error" in body:
            raise RuntimeError(f"發票存摺 {method} 失敗:{body['error'].get('message')}")
        result = body["result"]
        if method == "initialize":
            result["session_id"] = resp.headers.get("mcp-session-id")
        return result

    def tool(self, name, arguments):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise RuntimeError(f"發票存摺 {name} 失敗:{result['content'][0]['text']}")
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def invoices(self, period):
        page, out = 1, []
        while True:
            data = self.tool("list_invoices", {"period": period, "page": page})
            out += data["invoices"]
            if page >= data["paging"]["total_pages"]:
                return out
            page += 1


def fetch(api_key, since, today=None):
    """since(datetime.date)以後的發票,依發票號碼去重。"""
    client = Client(api_key)
    found = {}
    for period in periods(since, today or datetime.date.today()):
        for inv in client.invoices(period):
            if inv["invoice_datetime"][:10] >= since.isoformat():
                found.setdefault(inv["invoice_number"], inv)
    return list(found.values())
