"""/btc 新卡組合的開關、卡片定義與驗證（只用標準函式庫，不連網、不 import 發布程式）。

btc_cards.py、publish_btc.py、packs/runner.py、fallback_btc.py 共用，同一次執行的開關狀態才會一致。
持久開關：同目錄的 btc_cards_switch.json，{"new_cards": true|false}；主程式與備援各一份，上線時一起改。
環境變數 BTC_NEW_CARDS=1 強制開啟、=0 強制關閉；未設定或空字串時讀設定檔。其他值、設定檔損壞：寫 stderr 並視為關閉。
"""
import json, os, struct, sys
from datetime import datetime

ENV = "BTC_NEW_CARDS"
CONFIG = "btc_cards_switch.json"
MANIFEST = "cards_verify.json"
SIZE = (1920, 1080)
BTC_PAGE = "https://4dan.app/zh-tw/btc/"
# 開啟時的卡片，依顯示順序：id -> (carousel key, 名稱, link_url)。大戶卡可以缺，其他缺一不可
NEW_CARDS = {
    "card_bull_support": ("bull_support", "牛市支撐帶", BTC_PAGE + "#bmsb"),
    "card_onchain_levels": ("onchain_levels", "鏈上關鍵價位", BTC_PAGE + "#key-price-levels"),
    "card_whale": ("whale", "Hyperliquid 大戶", BTC_PAGE + "#hl-whale-btc-net"),
    "card_flow": ("flow", "合約買賣和未平倉量", None),
}
NEW_IDS = tuple(NEW_CARDS)
NEW_IDS_NO_WHALE = tuple(i for i in NEW_IDS if i != "card_whale")


def new_cards_on(base):
    """base：實際執行的 publish_btc.py 所在目錄（備援 repo 裡的 packs/runner.py 執行的是 ROOT 的發布程式，要傳 ROOT）。"""
    env = os.environ.get(ENV, "").strip()
    if env:
        if env not in ("0", "1"):
            print(f"WARN {ENV}={env!r} 不認得，只接受 0 或 1，視為關閉", file=sys.stderr)
        return env == "1"
    path = os.path.join(str(base), CONFIG)
    try:
        with open(path, encoding="utf-8") as fh:
            v = json.load(fh)["new_cards"]
        if not isinstance(v, bool):
            raise ValueError("new_cards 必須是 true 或 false")
        return v
    except FileNotFoundError:
        return False
    except Exception as e:
        print(f"WARN {CONFIG} 無法使用，新卡視為關閉：{type(e).__name__}: {e}", file=sys.stderr)
        return False


def child_env(on):
    """傳給子程序的環境變數，把這次執行的開關狀態固定下來。"""
    return {ENV: "1" if on else "0"}


def png_size(path):
    """PNG 的 (寬, 高)；不存在或不是 PNG 回 None。"""
    try:
        with open(path, "rb") as fh:
            h = fh.read(24)
    except OSError:
        return None
    return struct.unpack(">II", h[16:24]) if len(h) == 24 and h[:8] == b"\x89PNG\r\n\x1a\n" and h[12:16] == b"IHDR" else None


def manifest(local, d, base, stamp, dry, run_id):
    """local：本機產生的卡片清單；d：attach_cards 寫過的資料（正式發布時是實際上傳後的 latest.json 內容）。"""
    return {"run_id": run_id, "stamp": stamp, "dry_run": bool(dry), "written_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "files": [{"id": c["id"], "image": os.path.relpath(c["image"], base), "no_data": bool(c.get("no_data"))} for c in local],
            "cards": d.get("cards"), "carousel": d.get("carousel")}


def write_manifest(out_dir, m):
    path = os.path.join(out_dir, MANIFEST)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(m, fh, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def verify_manifest(m, base, run_id, dry):
    """檢查本次的卡片組合、順序、order、link_url、carousel 與本機圖片，回傳問題清單。"""
    if not isinstance(m, dict) or not run_id or m.get("run_id") != run_id:
        return ["新卡驗證檔不是本次執行寫的"]
    probs = []
    if m.get("dry_run") is not bool(dry):
        probs.append("新卡驗證檔的執行模式不符")
    files = {f["id"]: f for f in m.get("files") or []}
    for cid, f in files.items():
        if f["no_data"]:
            probs.append(f"{cid} 這次是暫無資料")
    cards, car = m.get("cards"), (m.get("carousel") or {}).get("cards")
    if not cards or not car:
        return probs + ["新卡組合不完整，沒有寫入 cards／carousel；本次產生：" + ("、".join(files) or "無")]
    ids = [c.get("id") for c in cards]
    if ids not in (list(NEW_IDS), list(NEW_IDS_NO_WHALE)):
        return probs + ["新卡組合或順序不對：" + "、".join(map(str, ids))]
    if [c.get("key") for c in car] != [NEW_CARDS[i][0] for i in ids]:
        return probs + ["carousel 的組合或順序不對：" + "、".join(str(c.get("key")) for c in car)]
    for n, (c, k) in enumerate(zip(cards, car), 1):
        cid = c["id"]
        _, name, link = NEW_CARDS[cid]
        if c.get("order") != n:
            probs.append(f"{cid} 的 order 應為 {n}，實際 {c.get('order')}")
        for where, x in (("cards", c), ("carousel", k)):
            if "link_url" not in x:
                probs.append(f"{cid} 的 {where} 缺 link_url 欄位")
            elif x["link_url"] != link:
                probs.append(f"{cid} 的 {where} link_url 不對：{x['link_url']}")
            if x.get("title") != name:
                probs.append(f"{cid} 的 {where} 標題不對：{x.get('title')}")
        if not c.get("headline"):
            probs.append(f"{cid} 沒有結論")
        want = f"btc_{cid}_{m.get('stamp')}.png"
        urls = {c.get("image"), c.get("image_url"), k.get("image_url")}
        url = str(c.get("image_url"))
        if len(urls) != 1 or os.path.basename(url) != want or (not dry and not url.startswith("https://")):
            probs.append(f"{cid} 的圖片不是本次的圖：{url}")
        f = files.get(cid)
        size = png_size(os.path.join(str(base), f["image"])) if f and os.path.basename(f["image"]) == want else None
        if size != SIZE:
            probs.append(f"{cid} 的本機圖片" + (f"尺寸是 {size[0]}×{size[1]}，應為 {SIZE[0]}×{SIZE[1]}" if size else "不存在或不是 PNG"))
    return probs


def verify_file(out_dir, base, run_id, dry):
    try:
        with open(os.path.join(out_dir, MANIFEST), encoding="utf-8") as fh:
            m = json.load(fh)
    except (OSError, ValueError) as e:
        return [f"讀不到新卡驗證檔：{type(e).__name__}"]
    return verify_manifest(m, base, run_id, dry)
