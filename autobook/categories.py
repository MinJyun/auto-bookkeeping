"""把信用卡交易分到記帳城市沿用的類別(食物、交通、旅遊、3C…)。

規則依序比對,依據是使用者過去在記帳城市的記法:
1. 訂閱服務 → 3C(常是國外刷卡,但不是出國花的)
2. 國外交易 → 旅遊(出國期間的吃住行都記旅遊);國外網購平台例外,照關鍵字分
3. 商店名稱關鍵字(使用者自訂的優先)
4. 國泰通知信自帶的消費類別
都對不上 → 未分類
"""
import unicodedata

UNCLASSIFIED = "未分類"

SUBSCRIPTIONS = ["ANTHROPIC", "SPOTIFY", "APPLE.COM", "NETFLIX", "CANVA", "BLUEHOST", "AMAZON WEB SERVICES"]

ONLINE_SHOPS = ["TAOBAO", "SHEIN", "COUPANG", "AMAZON"]  # 國外刷卡但人在台灣網購,不算旅遊

KEYWORDS = [  # 依序比對,先到先得:「美食商店街大全聯」要先比到全聯,「三明治－台中高鐵店」要先比到三明治
    ("全聯", "消費"), ("COUPANG", "消費"), ("PCHOME", "消費"),
    ("麥當勞", "食物"), ("肯德基", "食物"), ("三明治", "食物"), ("鍋", "食物"), ("餐", "食物"),
    ("丼", "食物"), ("咖啡", "食物"), ("美食", "食物"), ("新光三越", "食物"),
    ("早安美芝城", "食物"), ("料理", "食物"), ("麵", "食物"), ("咖哩", "食物"), ("SUKIYA", "食物"),
    ("POK", "食物"),  # Pok Pok,OCR 常把中間空白讀成問號
    ("統一超商", "食物"), ("7-ELEVEN", "食物"), ("7-11", "食物"), ("全家", "食物"), ("萊爾富", "食物"), ("OK超商", "食物"),  # 便利商店先當食物
    ("WORLDGYM", "運動"), ("WORLD GYM", "運動"),
    ("麻古", "飲品"), ("可不可", "飲品"), ("鐵鹿", "飲品"), ("茶", "飲品"),  # 「茶」放在食物之後
    ("鐵路", "交通"), ("高鐵", "交通"), ("捷運", "交通"), ("聯通", "交通"), ("普客", "交通"),
    ("停車", "交通"), ("加油", "交通"), ("福懋", "交通"), ("UBER", "交通"),
    ("博客來", "學習"),
    ("客路", "旅遊"), ("航空", "旅遊"),
    ("保費", "保費"),
]

ITEM_KEYWORDS = [  # 發票品項用,比對完再比 KEYWORDS。「茶」「烏龍」會誤中食物,食物的例外放前面
    ("卸妝", "藥妝"), ("卸粧", "藥妝"),  # 「茶樹淨化卸粧棉」要先比到卸粧,不是茶
    ("茶葉蛋", "食物"), ("茶碗蒸", "食物"), ("茶香", "食物"), ("茶咖哩", "食物"), ("烏龍麵", "食物"),
    ("飯", "食物"), ("蛋", "食物"), ("包子", "食物"), ("麵包", "食物"), ("湯", "食物"), ("小吃", "食物"),
    ("水費", "居家"), ("電費", "居家"), ("瓦斯", "居家"),
    ("停車", "交通"), ("汽油", "交通"),
    ("茶", "飲品"), ("烏龍", "飲品"), ("咖啡", "飲品"), ("拿鐵", "飲品"), ("那堤", "飲品"), ("飲料", "飲品"),
    ("氣泡", "飲品"), ("水得", "飲品"), ("蜂蜜水", "飲品"), ("天然水", "飲品"), ("礦泉水", "飲品"),
    ("果汁", "飲品"), ("柳橙汁", "飲品"), ("優多", "飲品"), ("豆漿", "飲品"),
]

CATHAY = {
    "餐飲": "食物", "交通∕運輸": "交通", "加油站": "交通", "超市∕量販": "消費",
    "家電∕３Ｃ通訊": "3C", "旅遊": "旅遊", "保險": "保費",
}

# 內建規則會分出的所有類別,分析頁用來預留欄位
ALL = list(dict.fromkeys(["3C", "旅遊", *(c for _, c in KEYWORDS), *(c for _, c in ITEM_KEYWORDS), *CATHAY.values()]))


def normalize(text):
    return unicodedata.normalize("NFKC", text).upper()  # 全形轉半形,例如「ＫＦＣ」→「KFC」


def classify(merchant, foreign=False, bank_category="", custom=None):
    """custom:使用者自訂的 {關鍵字: 類別},比內建關鍵字優先。"""
    name = normalize(merchant)
    if any(s in name for s in SUBSCRIPTIONS):
        return "3C"
    if foreign and not any(s in name for s in ONLINE_SHOPS):
        return "旅遊"
    for keyword, category in [*(custom or {}).items(), *KEYWORDS]:
        if normalize(keyword) in name:
            return category
    return CATHAY.get(bank_category, UNCLASSIFIED)


def classify_items(items, fallback, custom=None):
    """發票:每個品項各自分類,分不出來的算 fallback(依商店判斷的類別),取金額最多的類別。
    例如漢堡套餐裡的紅茶不會讓整筆變飲品;便利商店只買一瓶綠茶就是飲品。items:[(品名, 金額)]。"""
    totals = {}
    for name, amount in items:
        text = normalize(name)
        category = next((c for k, c in [*(custom or {}).items(), *ITEM_KEYWORDS, *KEYWORDS] if normalize(k) in text), fallback)
        totals[category] = totals.get(category, 0) + max(amount, 0)  # 折價券是負的,不算
    if not totals:
        return fallback
    best = max(totals, key=totals.get)
    if best == UNCLASSIFIED and len(totals) > 1:  # 分得出來的品項優先
        best = max((c for c in totals if c != UNCLASSIFIED), key=totals.get)
    return best
