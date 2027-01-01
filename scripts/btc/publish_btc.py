#!/usr/bin/env python3
"""Publish BTC positioning overview + summary to GitHub (macro-outlook-media/btc/) for the LINE /BTC command.
Usage:
  publish_btc.py                 # run positioning_grid.py now, auto summary, upload
  publish_btc.py --image X.png --json posgrid.json [--text summary.txt]
  publish_btc.py --dry-run       # build files, no upload
  MIDLONG_VOICE=0 publish_btc.py --dry-run   # 暫時關掉中長期口語（持久開關見 midlong_voice.json）
Never pushes LINE messages; the Worker only replies."""
import argparse, base64, glob, json, math, os, re, subprocess, sys, time
from datetime import datetime
import requests
from PIL import Image
import btc_cards_switch, hl_whale_data, hl_whale_section
HERE = os.path.dirname(os.path.abspath(__file__))
GHR = "daniel414/macro-outlook-media"  # default media (Daniel 2026-10-29); charts is scripts-only
# Override order: GHR_OVERRIDE env > line_push.py literal > default media
try:
    src = open("/workspace/big-players/line_push.py").read()
    m = re.search(r'GHR="([^"]+)"', src); GHR = m.group(1) if m else GHR
except OSError: pass
GHR = os.environ.get("GHR_OVERRIDE") or GHR
KEEP = 120  # ~1 week (16 runs/day)
def H():
    t = os.environ.get("MEDIA_REPO_TOKEN") or os.environ["GH_CHARTS_TOKEN"]
    return {"Authorization": "Bearer " + t, "Accept": "application/vnd.github+json"}
API = f"https://api.github.com/repos/{GHR}/contents/"
def gh_put(path, data, msg):
    g = None
    for i in range(6):
        g = requests.get(API + path, headers=H(), timeout=60)
        if g.status_code in (200, 404): break
        if g.status_code not in (403, 429, 500, 502, 503): break
        time.sleep(8 * (i + 1))
    body = {"message": msg, "content": base64.b64encode(data).decode(), "branch": "main"}
    if g.status_code == 200: body["sha"] = g.json()["sha"]
    elif g.status_code != 404: raise Exception(f"gh get {g.status_code}")
    for i in range(3):
        r = requests.put(API + path, headers=H(), json=body, timeout=120)
        if r.status_code in (200, 201): return r.json()["commit"]["sha"]
        time.sleep(3)
    raise Exception(f"gh put {r.status_code} {r.text[:150]}")
def check(u, ct="image/jpeg"):
    r = requests.get(u, timeout=60); ok = r.status_code == 200 and r.headers.get("content-type", "").startswith(ct)
    print("check", u, r.status_code, r.headers.get("content-type"), len(r.content), file=sys.stderr); return ok
def pinned(sha, path):
    # Private-repo safe: verify via Contents API with MEDIA_REPO_TOKEN (fallback GH_CHARTS_TOKEN), still write the raw sha URL (Worker rewrites it to a signed /img/ URL).
    raw = f"https://raw.githubusercontent.com/{GHR}/{sha}/{path}"
    if not (os.environ.get("MEDIA_REPO_TOKEN") or os.environ.get("GH_CHARTS_TOKEN")):
        print("WARN pinned: MEDIA_REPO_TOKEN/GH_CHARTS_TOKEN not set, cannot verify " + path + ", using raw URL anyway", file=sys.stderr); return raw
    for _ in range(3):
        try:
            r = requests.get(API + path, params={"ref": sha}, headers=H(), timeout=60)
            if r.status_code == 200 and r.json().get("type") == "file" and r.json().get("size", 0) > 0: return raw
            print("pinned check", path, r.status_code, file=sys.stderr)
        except Exception as e: print("pinned check err", path, e, file=sys.stderr)
        time.sleep(3)
    print("WARN pinned: could not verify " + path + ", using raw URL anyway", file=sys.stderr)
    return raw
def prune(cards=()):
    for pre in ("btc_positioning_", "btc_kol_"): prune_one(pre)
    prune_cards(cards)
def prune_one(pre, ext=".jpg", keep=KEEP, protect=(), then=""):
    """每個前綴只留最近 keep 份；protect（檔名）是 latest.json 正在引用的圖，一律不刪。then：前綴後面必須接著的樣式。"""
    tail = r"(_preview)?" + re.escape(ext) + "$"
    r = requests.get(API + "btc", headers=H(), timeout=60)
    if r.status_code != 200: return
    imgs = sorted([f for f in r.json() if f["name"].startswith(pre) and f["name"].endswith(ext) and re.match(then, f["name"][len(pre):])], key=lambda f: f["name"])
    stamps = sorted({re.sub(tail, "", f["name"]) for f in imgs})
    old = set(stamps[:-keep]) if len(stamps) > keep else set()
    for f in imgs:
        if re.sub(tail, "", f["name"]) in old and f["name"] not in protect:
            d = requests.delete(API + f["path"], headers=H(), json={"message": "prune " + f["name"], "sha": f["sha"], "branch": "main"}, timeout=60)
            print("prune", f["name"], d.status_code, file=sys.stderr)
# ---------- 橫式卡片（btc_cards.py，以腳本執行） ----------
NEW_CARDS = btc_cards_switch.new_cards_on(HERE)   # 新卡組合開關，預設關閉；這次執行只判斷一次，子程序用環境變數沿用
CARD_IDS = btc_cards_switch.NEW_IDS if NEW_CARDS else ("card_whale", "card_sth", "card_flow")
CARD_KEEP = 30   # 每種卡片在 media repo 保留的份數（btc/ 目錄列表一次最多 1000 個檔，不跟舊圖一樣留 120 份）
def make_cards(stamp, out_dir, extra=(), whale=None):
    """whale：load_whale_data() 的資料；None 就不產大戶卡。產生卡片 PNG，回傳 [{id,title,subtitle,image(本機路徑),order}]。任何失敗回 []，不擋發布（Worker 退回舊圖）。"""
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "btc_cards.py"), "--stamp", stamp, "--out-dir", out_dir, *extra, *(["--whale-stdin"] if whale else [])],
                           cwd=HERE, capture_output=True, text=True, timeout=300, input=json.dumps(whale) if whale else "",
                           env={**os.environ, **btc_cards_switch.child_env(NEW_CARDS)})
        if r.stderr: print(r.stderr.rstrip(), file=sys.stderr)
        line = next((ln for ln in r.stdout.splitlines() if ln.startswith("CARDS_JSON ")), "")
        if r.returncode != 0 or not line: raise RuntimeError(f"btc_cards exit {r.returncode}")
        return [dict(c, title=strip_tz(c["title"]), subtitle=strip_tz(c["subtitle"])) for c in json.loads(line[11:])
                if c["id"] in CARD_IDS and os.path.getsize(c["image"]) > 0]
    except Exception as e:
        print("WARN cards skipped:", type(e).__name__, e, file=sys.stderr); return []
def write_cards_dry(cards, out_dir):
    """dry-run 的本機描述檔；image 是相對專案根目錄的本機路徑，不上傳。"""
    with open(os.path.join(out_dir, "cards_dry.json"), "w", encoding="utf-8") as fh:
        json.dump([dict(c, image=os.path.relpath(c["image"], HERE), link_url=CARD_LINKS[c["id"]]) for c in cards], fh, ensure_ascii=False, indent=1)
def upload_cards(cards, stamp, note=""):
    """上傳到 btc/，回傳 image 換成 pinned raw URL 的清單；單張上傳失敗就略過該張，不擋發布。"""
    out = []
    for c in cards:
        try:
            path = "btc/" + os.path.basename(c["image"])
            with open(c["image"], "rb") as fh: data = fh.read()
            out.append(dict(c, image=pinned(gh_put(path, data, f"btc {c['id']} {stamp}{note}"), path)))
        except Exception as e: print("WARN card upload failed:", c.get("id"), type(e).__name__, e, file=sys.stderr)
    return out

CARD_NAMES = {"card_whale": "Hyperliquid 大戶", "card_sth": "短期持有者成本", "card_flow": "合約買賣和未平倉量"}
CARD_KEYS = {"card_whale": "whale", "card_sth": "sth", "card_flow": "flow"}
# 點卡片開的網站圖。None 要寫成 JSON null，不能省略欄位，否則 Worker 會套用預設連結（網站沒有現貨與合約買賣圖，#flow 是交易所淨流入，不能用）
CARD_LINKS = {"card_whale": "https://4dan.app/zh-tw/btc/#hl-whale-btc-net", "card_sth": "https://4dan.app/zh-tw/btc/#sth-cb", "card_flow": None}
if NEW_CARDS:
    CARD_KEYS, CARD_NAMES, CARD_LINKS = ({cid: v[i] for cid, v in btc_cards_switch.NEW_CARDS.items()} for i in range(3))
def write_cards_verify(local, d, stamp, dry, out_dir, run_id=None):
    """新卡開啟時寫 cards_verify.json 供 packs/runner.py 核對本次結果；回傳問題清單。寫檔失敗不擋發布，驗證端會因為讀不到本次的檔而報錯。"""
    run_id = run_id or os.environ.get("BTC_PUBLISH_RUN_ID", "")
    m = btc_cards_switch.manifest(local, d, HERE, stamp, dry, run_id)
    try: btc_cards_switch.write_manifest(out_dir, m)
    except OSError as e: print("WARN cards_verify write failed:", e, file=sys.stderr)
    return btc_cards_switch.verify_manifest(m, HERE, run_id, dry)
def attach_cards(d, cards):
    """寫入 cards，並附上 Worker 讀的 carousel。
    cards 每項：id、order、title（卡片名稱）、headline（圖上結論）、subtitle、image、image_url、link_url。
    大戶卡可以沒有（資料失敗），order 依實際有的卡從 1 起算；其他卡缺一張就都不寫，讓 Worker 退回舊持倉圖。"""
    ids = [c.get("id") for c in cards]
    allowed = (list(CARD_IDS), list(btc_cards_switch.NEW_IDS_NO_WHALE)) if NEW_CARDS else (list(CARD_IDS), list(CARD_IDS[1:]))
    if ids not in allowed:
        if cards:
            print("WARN cards incomplete, omitted:", ids, file=sys.stderr)
        return
    out = []
    for order, c in enumerate(cards, 1):
        url = c["image"]
        out.append({
            "id": c["id"], "order": order,
            "title": CARD_NAMES[c["id"]],
            "headline": c["title"],
            "subtitle": c["subtitle"],
            "image": url, "image_url": url,
            "link_url": CARD_LINKS[c["id"]],
        })
    d["cards"] = out
    d["carousel"] = {"cards": [
        {"key": CARD_KEYS[c["id"]], "title": CARD_NAMES[c["id"]], "image_url": c["image_url"], "link_url": c["link_url"]}
        for c in out
    ]}

def prune_cards(cards=()):
    protect = {c["image"].rsplit("/", 1)[-1] for c in cards}
    # 為避免不同卡片的前綴互相影響，限定前綴後面直接接時間戳，兩種圖各自計數。新卡開啟時繼續清舊 card_sth 圖
    for cid in CARD_IDS + (("card_sth",) if NEW_CARDS else ()): prune_one(f"btc_{cid}_", ".png", CARD_KEEP, protect, r"\d{8}_\d{4}")
def ok_num(v, positive=False):
    """有效數值轉 float；None、NaN、±inf、無法轉換（positive 時連同 <= 0）回 None。資金費率與多空差值的 0、負數有效。"""
    try: x = float(v)
    except (TypeError, ValueError, OverflowError): return None
    return x if math.isfinite(x) and (x > 0 or not positive) else None
def f1(v, d=1, sign=True): return "-" if ok_num(v) is None else (f"{v:+,.{d}f}" if sign else f"{v:,.{d}f}")
def pct(v, d=1): return "-" if ok_num(v) is None else f1(v, d) + "%"
def busd(v): return "-" if ok_num(v) is None else f"${v/1e9:,.2f}B"
DIV = "──────────"
# 公開文字的最後一層防護：只認獨立的無效值字樣（可帶 $、正負號與單位），finance／financial 這類單字與「None of …」這類英文句子不受影響
BAD_VALUE = re.compile(r"(?<![A-Za-z0-9_@.#/\-])[+\-−]?\$?[+\-−]?(?:nan|NaN|NAN|NaT|inf|(?:None|Infinity|null)(?! (?!BTC|USD)[A-Za-z]))(?:[BKMT]|%| ?(?:BTC|USDT?))?(?![A-Za-z0-9_])")
ITEM_LABEL = re.compile(r"^(?:[・•\-] ?)?(?:[^：｜。，\d]{1,12}：|(?:[^\s：｜]+ )?每 \d+h：)?")
SECTION_TITLE = re.compile(r"^【[^】\n]+】(?:[（(][^\n]*)?$")
def _clean_line(ln):
    """一行裡拿掉含無效值的項目；沒有剩餘內容回 None。順序：括號附註 → ｜分隔的項目 → 句子。"""
    ln = re.sub(r"[ \t]*[（(][^（）()\n]*[）)]", lambda m: "" if BAD_VALUE.search(m.group(0)) else m.group(0), ln)
    if not BAD_VALUE.search(ln): return ln
    label = ITEM_LABEL.match(ln).group(0); keep = []; items = ln[len(label):].split("｜")
    if BAD_VALUE.search(items[0]) and any("：" in x for x in items[1:]): label = re.match(r"(?:[・•\-] ?)?", ln).group(0)   # 「方向：nan｜失效：…」：標籤只屬於被拿掉的第一項
    for it in items:
        if BAD_VALUE.search(it): it = "".join(x for x in re.split(r"(?<=。)", it) if x.strip() and not BAD_VALUE.search(x))
        if it.strip(): keep.append(it)
    return label + "｜".join(keep) if keep else None
def clean_public(text):
    """移除公開文字裡的無效值項目，再收掉因此變空的段落、空標籤與孤兒註記。沒有無效值時原文一字不動。"""
    if not text or not BAD_VALUE.search(text): return text
    out, dropped = [], None
    for ln in text.split("\n"):
        if ln in (NOTE_POS, NOTE_ACC, NOTE_BN) and dropped: continue   # 上一行（數據）已拿掉，說明跟著拿掉
        new = _clean_line(ln) if BAD_VALUE.search(ln) else ln
        dropped = new is None
        if dropped: print("PUBLIC_CLEANED", ln[:200], file=sys.stderr)
        else:
            if new != ln: print("PUBLIC_CLEANED", ln[:200], "->", new[:200], file=sys.stderr)
            out.append(new)
    return drop_empty_sections("\n".join(out)) + ("\n" if text.endswith("\n") else "")
def drop_empty_sections(text):
    """拿掉只剩標題（或只剩「・定義：」）的段落，連同它的分隔線與空行。"""
    L, out, i = text.split("\n"), [], 0
    while i < len(L):
        if not SECTION_TITLE.match(L[i]): out.append(L[i]); i += 1; continue
        k = i + 1
        while k < len(L) and L[k] != DIV and not SECTION_TITLE.match(L[k]): k += 1
        if any(x.strip() and not x.startswith("・定義：") for x in L[i + 1:k]): out += L[i:k]
        elif out and out[-1] == DIV: out.pop()
        i = k
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).rstrip()
# /btc 與 /btckol 公開文字不寫任何時區（2026-12-29 起）。TZ_LABEL 與 packs/runner.py、kol_chart.py 的同名常數相同，改一處要一起改
TZ_LABEL = (r"(?:(?<![A-Za-z])(?:UTC|GMT)(?![A-Za-z])(?:[ \t]?[+\-−–＋－][ \t]?\d{1,2}(?::?\d{2})?(?![\d/])|\d{1,2}(?![\d:/]))?"
            r"|(?<![A-Za-z])(?:Asia|America|Europe|Etc)/[A-Za-z_]+"
            r"|(?:[台臺][北灣]|香港|北京|上海|新加坡|東京|日本|韓國|首爾|倫敦|紐約|美[東西中]|美國(?:[東西中]部)?|[東西]部|歐洲|格林威治|世界協調|協調世界|國際標準)(?:標準|夏令|夏季|冬令)?時間"
            r"|東八區|(?<![A-Za-z])(?:Taipei|Taiwan|Hong Kong|Beijing|New York|Eastern|Pacific) (?:Standard |Daylight )?Time(?![A-Za-z])"
            r"|(?<![A-Za-z@])(?-i:EST|EDT|PST|PDT|CST|HKT|JST|KST|SGT|BST|CET|CEST)(?![A-Za-z])"
            r"|(?<=\d:\d\d)[ \t]?\+\d{2}:?\d{2}(?!\d))")
_TZ_ITEM = r"(?:時區[ \t]*[：:]?[ \t]*)?" + TZ_LABEL
_TZ_ANY = r"(?:[（(\[][ \t]*" + _TZ_ITEM + r"(?:[ \t,，、/／]*" + _TZ_ITEM + r")*[ \t]*[）)\]]|" + _TZ_ITEM + ")"
_TZ_STRIP = re.compile(r"[ \t]*" + _TZ_ANY + r"(?:[ \t]*" + _TZ_ANY + r")*[ \t]*", re.I)
def strip_tz(text):
    """拿掉時區標示，時間本身不動。前後接得上時最多留一個空格，不留行尾空白或雙空格；沒有時區時原文一字不動。"""
    def gap(m):
        a, b = m.string[:m.start()][-1:], m.string[m.end():][:1]
        if not (a.isalnum() or a in tuple("）)】%")) or not (b.isalnum() or b in tuple("（(+-−$@")): return ""
        spaced = m.group(0)[0] in " \t" or m.group(0)[-1] in " \t"
        return " " if spaced or (a.isascii() and b.isascii()) else ""
    return _TZ_STRIP.sub(gap, text) if text else text
# /btckol 專用：分析師帳號（@帳號，或含底線的代號）裡剛好有 UTC、EST 這類字樣時不算時區。kol_chart.py 有相同的一份
_KOL_HANDLE = re.compile(r"@[A-Za-z0-9_]+|[A-Za-z0-9]*_[A-Za-z0-9_]*")
def strip_tz_kol(text):
    """strip_tz，但帳號原樣保留。"""
    held = []
    def hold(m):
        if not re.search(TZ_LABEL, m.group(0), re.I): return m.group(0)
        held.append(m.group(0)); return f"@\ue000{len(held) - 1}\ue001"
    t = strip_tz(_KOL_HANDLE.sub(hold, text or ""))
    return re.sub("@\ue000(\\d+)\ue001", lambda m: held[int(m.group(1))], t)
KOL_WHEN = re.compile(r"(?:更新 \d{2}/\d{2}|\d{4}\.\d{2}\.\d{2}) \d{2}:\d{2}(?:｜BTC [\d,]+)?")
def verify_kol(t):
    """/btckol 文字檢查，回傳問題清單。只看時區標示與第二行的時間格式；分析師帳號與內文單獨出現的「時區」二字不擋。"""
    L = t.splitlines()
    tz = sorted({m.group(0).strip() for m in re.finditer(TZ_LABEL, _KOL_HANDLE.sub(lambda m: "@" if re.search(TZ_LABEL, m.group(0), re.I) else m.group(0), t), re.I)})
    return (["不得出現時區 " + "、".join(tz)] if tz else []) + ([] if len(L) > 1 and KOL_WHEN.fullmatch(L[1]) else ["第二行時間格式不對"])
def kol_public(t):
    """/btckol 文字的最後一關，--kol-text、dry-run 與正式發布都經過：拿掉時區再檢查，不合格就不發（保留上一版 kol_latest）。"""
    t = xh(strip_tz_kol(t)); probs = verify_kol(t) + kol_display().public_issues(t)
    if probs: raise RuntimeError("kol text blocked: " + "；".join(probs))
    return t
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]")
def bdate(s):
    m = re.match(r"\d{4}-(\d\d)-(\d\d) (\d\d:\d\d)", s or "")
    return f"{m.group(1)}/{m.group(2)} {m.group(3)}" if m else (s or "?")
CHANGE_FILE = os.path.join(HERE, "out/change_text.txt")
def change_text():
    try:
        if time.time() - os.path.getmtime(CHANGE_FILE) > 3 * 3600: return ""  # stale: skip
        return strip_tz(clean_public(EMOJI.sub("", open(CHANGE_FILE).read()).strip()))
    except Exception:
        return ""
LEAD_FILE = os.path.join(HERE, "out/lead_text.txt")
PRICE = {}   # set by apply_chainlink(): old/new price strings, source label, check details
WHEN_ONLY = re.compile(r"(?:更新 )?(?:\d{4}\.\d{2}\.\d{2}|\d{2}/\d{2}) \d{2}:\d{2}")   # 標題第二行只有時間、沒有現價
def apply_chainlink(text, ref=None):
    """Current price = Chainlink BTC/USD (Daniel 2026-10-27). Sanity: diff vs existing source < 0.5%, updatedAt <= 2h,
    else keep the existing (exchange kline) price. Source label stays in log/json only, not in user-facing text."""
    L = text.splitlines()
    m = re.search(r"｜BTC ([\d,]+(?:\.\d+)?)", L[1]) if len(L) > 1 else None
    # 沒有現價的標題：「YYYY.MM.DD HH:MM」；結尾帶 (UTC+8) 的是 2026-12-29 以前的舊稿格式，保留相容
    if not m and not (len(L) > 1 and (WHEN_ONLY.fullmatch(L[1]) or L[1].endswith("(UTC+8)"))): return text
    old = m.group(1) if m else ""; ref = ok_num(ref, True) or (float(old.replace(",", "")) if m else None)   # 標題沒有現價＝K 線來源全失敗，直接用 Chainlink
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "chainlink_price.py")] + ([str(ref)] if ref else []), cwd=HERE, capture_output=True, text=True, timeout=60)
        c = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception as e:
        c = {"ok": False, "reason": f"chainlink script failed: {type(e).__name__}"}
    PRICE.update(check=c, ref=ref)
    if c.get("ok") and ok_num(c.get("price"), True):
        new = f"{c['price']:,.0f}"; PRICE.update(old=old, new=new, source="Chainlink")
        if old: text = text.replace(old, new)
        else: L[1] += "｜BTC " + new; text = "\n".join(L)
    else:
        PRICE.update(source="交易所 K 線（Chainlink 未通過檢查）")
    print("PRICE_SOURCE", json.dumps({k: v for k, v in PRICE.items()}, ensure_ascii=False), file=sys.stderr)
    return strip_price_source(text)
def strip_price_source(t):
    """Remove user-facing price-source labels. Internal PRICE check is unchanged."""
    t = re.sub(r"｜現價來源：[^\n｜]*", "", t)
    t = re.sub(r"現價來源：[^\n｜]*", "", t)
    t = re.sub(r"｜[ \t]*$", "", t, flags=re.M)
    return t
def add_src(t):
    """Deprecated as an append: user-facing text must not show 現價來源. Still strips leftovers."""
    return strip_price_source(t)
def lead_text():
    try:
        if time.time() - os.path.getmtime(LEAD_FILE) > 3 * 3600: return ""  # stale: skip
        t = strip_hl(EMOJI.sub("", open(LEAD_FILE).read()).strip())
        # Always sync lead price to Chainlink new (not only when lead happens to contain PRICE["old"])
        if PRICE.get("new"):
            t = re.sub(r"BTC [\d,]+(?:\.\d+)?", "BTC " + PRICE["new"], t, count=1)
        elif PRICE.get("old") and PRICE.get("new"):
            t = t.replace(PRICE["old"], PRICE["new"])
        return t[:4900]
    except Exception:
        return ""
def change_section(sec):
    t = change_text()
    lines = t.splitlines()
    if lines and lines[0].strip() == "【持倉變化】": lines = lines[1:]  # header added here; avoid duplicate
    while lines and not lines[0].strip(): lines = lines[1:]
    return sec("【持倉變化】", *lines) if lines else []
def kol_section(sec):
    try:
        d = json.load(open(os.path.join(HERE, "kol/latest_view.json")))
        acc = d["accounts"]
    except Exception:
        return []
    ts = datetime.strptime(d["updated_at"][:16], "%Y-%m-%d %H:%M").strftime("%m/%d %H:%M")
    n = lambda s: sum(1 for a in acc if a.get("stance") == s)
    tally = f"偏多 {n('偏多')}｜中性 {n('中性')}｜偏空 {n('偏空')}｜未談 {n('未談BTC')}"
    lines = [f"【分析師觀點】(更新 {ts})",
             f"・總結：{len(acc)} 個帳號中 {len(acc) - n('未談BTC')} 個談到 BTC" + (f"，{d['summary']}" if d.get("summary") else "") + "：" + tally]
    if d.get("common_levels"): lines.append("・共同價位：" + d["common_levels"])
    if d.get("divergence"): lines.append("・主要分歧：" + d["divergence"])
    return sec(*lines)
KOL_DIV = DIV
def kfmt(t):
    """80.4K -> 80,400; 126K -> 126,000 (thousands separators)."""
    k = lambda x: f"{round(float(x) * 1000):,}"
    t = re.sub(r"(\d+(?:\.\d+)?)\s*[–-]\s*(\d+(?:\.\d+)?)K", lambda m: k(m.group(1)) + "–" + k(m.group(2)), t or "")
    t = re.sub(r"(\d+(?:\.\d+)?)K", lambda m: k(m.group(1)), t)
    return re.sub(r"(?<![\d,.])(\d{5,})(?![\d.])", lambda m: f"{int(m.group(1)):,}", t)
def _tf(seg):
    """Timeframe of an analyst level: short (hours–days) / mid (weeks) / long (cycle). Timeframe cues first, then price distance (>=100K)."""
    if re.search(r"數日|日內|4H|1H|日收|日線|5日", seg): return "short"
    if re.search(r"本輪|下輪|週期|[0-9]+ ?年|202[7-9]|兆|中位數", seg) or re.search(r"(?<![\d.,])1[0-9]{2}(?:\.\d)?K|(?<![\d,])1[0-9]{2},\d{3}", seg): return "long"
    if re.search(r"週|月|區間|HTF|[Ss]top [Hh]unt", seg): return "mid"
    return "short"
def _quiet(a, days=3):
    """No BTC view in ~3 days -> 近期未談 BTC."""
    if a.get("stance") == "未談BTC" or re.search(r"未談\s*BTC", a.get("reason", "")): return True
    try:
        import datetime as _d
        return (_d.date.today() - _d.date.fromisoformat(a.get("latest_post", "")[:10])).days > days
    except Exception: return False
# Analyst names (Daniel 2026-12-31): /btckol 圖片與文字一律用 kol/kol_accounts.json 的 name
_KOL_DISPLAY_CACHE = None
def kol_display():
    global _KOL_DISPLAY_CACHE
    if _KOL_DISPLAY_CACHE is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("kol_display_names", os.path.join(HERE, "kol", "display_names.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _KOL_DISPLAY_CACHE = mod
    return _KOL_DISPLAY_CACHE

def xh_name(h):
    return kol_display().display_name(h)
def xh(text):
    """Replace analyst handles in free text with roster display names."""
    return kol_display().replace_names(text)
def _one(a, cap=46):
    """One short sentence per analyst (Daniel 2026-10-27): core view clipped at a clause boundary, plus up to 2 key levels not already in it."""
    r = xh(kfmt(a.get("reason", ""))).split("；")[0].rstrip("。").strip()
    r = re.sub(r"^YouTube\s*\d+/\d+[：:]\s*", "", r)
    if len(r) > cap:
        parts, out = re.split(r"(?<=[，、])", r), ""
        for x in parts:
            if out and len(out + x) > cap: break
            out += x
        r = out.rstrip("，、 ")
    segs = [kfmt(x.strip()) for x in (a.get("levels") or "").split("｜") if x.strip() and x.strip() != "-" and re.search(r"\d", x)]
    nums = lambda t: set(re.findall(r"\d[\d,]{3,}", t))
    keys = [x for x in segs if len(x) <= 22 and not (nums(x) and nums(x) <= nums(r))][:2] if len(r) < 40 else []
    return r + ("｜關鍵 " + "；".join(keys) if keys else "")
def kol_model():
    """Slim content model from kol_chart.py --slim-json (run as a script). None on failure."""
    try:
        r = subprocess.run([os.path.join(HERE, ".venv/bin/python"), os.path.join(HERE, "kol_chart.py"), "--slim-json"],
                           cwd=HERE, capture_output=True, text=True, timeout=60)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
    except Exception as e:
        print("kol model skipped:", e, file=sys.stderr); return None
KOL_LAB = {"偏多": "看多", "偏空": "看空", "中性": "中性"}
def kol_text_slim(m):
    """Slim /btckol text (2026-11-25): stance tally, <=6 common levels, divergence, one line per analyst who talked BTC.
    No 未談 list, no CryptoQuant block, no disclaimer. Same content model as the 3 images."""
    if m.get("banned_hits"):
        raise RuntimeError("kol slim text blocked: " + "; ".join(m["banned_hits"][:5]))
    ts = datetime.strptime(m["updated_at"], "%Y-%m-%d %H:%M")
    px = ""
    try:   # fresh positioning snapshot (< 2h) first
        pf = os.path.join(HERE, "out/posgrid_now.json")
        if time.time() - os.path.getmtime(pf) < 7200:
            b = ok_num(json.load(open(pf)).get("btc"), True)
            if b: px = f"｜BTC {b:,.0f}"
    except Exception:
        px = ""
    if not px:   # otherwise one Chainlink read (run as a script; ok only if updatedAt <= 2h)
        try:
            r = subprocess.run([sys.executable, os.path.join(HERE, "chainlink_price.py")], cwd=HERE, capture_output=True, text=True, timeout=60)
            c = json.loads(r.stdout.strip().splitlines()[-1])
            if c.get("ok") and ok_num(c.get("price"), True): px = f"｜BTC {c['price']:,.0f}"
            else: print("kol price skipped:", c.get("reason"), file=sys.stderr)
        except Exception as e:
            print("kol price skipped:", type(e).__name__, file=sys.stderr)
    c = m["counts"]
    p1s = bool(m.get("page1_summary"))
    tline = f"更新 {ts:%m/%d} {ts:%H:%M}{px}" if p1s else f"{ts:%Y.%m.%d} {ts:%H:%M}{px}"
    L = ["BTC 分析師觀點", tline, "", KOL_DIV, "【整體立場】",
         f"・看多 {c['偏多']}｜中性 {c['中性']}｜看空 {c['偏空']}，本期 {m['n_talk']} 位談到 BTC"]
    if p1s and m.get("overview"):   # 2026-12-09 新版：共同價位與主要分歧改為整體總結（與第一頁一致）
        # 文字版優先用 overview_text（不含任何數字，價位留在各分析師那一行）；沒有才退回 overview（圖用，含價位）並警告。
        otxt = (m.get("overview_text") or "").strip()
        if otxt and re.search(r"\d", otxt):
            raise RuntimeError("kol slim text blocked: overview_text 含數字，文字版整體總結不可有數字")
        if not otxt:
            print("WARN kol text: overview_text 缺，退回 overview（含數字）", file=sys.stderr)
            otxt = m["overview"]
        L += ["", KOL_DIV, "【整體總結】", "・" + xh(kfmt(otxt)).strip()]
    elif m.get("common_levels"):
        L += ["", KOL_DIV, "【共同關注價位】"]
        for x in m["common_levels"]:
            lvl, _, note = x.partition("｜")
            L.append("・" + kfmt(lvl).strip() + ("｜" + xh(kfmt(note)).strip() if note else ""))
    if m.get("divergence") and not p1s:
        L += ["", KOL_DIV, "【主要分歧】", "・" + xh(kfmt(m["divergence"])).strip().rstrip("。")]
    L += ["", KOL_DIV, "【各分析師】"]
    for r in m["bull"] + m["bear_neutral"]:
        body = "；".join([r["line"]] + r["points"])
        L.append(f"・{xh_name(r['handle'])}｜{KOL_LAB.get(r['stance'], r['stance'])}：" + kfmt(body).rstrip("。"))
    t = EMOJI.sub("", "\n".join(L))
    if len(t) > 4900:   # never cut mid-line: drop whole analyst lines from the end
        keep = t.splitlines()
        while len("\n".join(keep)) > 4900: keep.pop()
        t = "\n".join(keep)
    return t
def kol_text():
    """/btckol text: title+time, ━ blocks: 整體立場 / 共同關注價位 / 主要分歧 / 各分析師 (one line per analyst)."""
    try:
        d = json.load(open(os.path.join(HERE, "kol/latest_view.json"))); acc = d["accounts"]
    except Exception:
        return ""
    m = kol_model()
    if m and m.get("enabled"):
        return kol_public(kol_text_slim(m))
    ts = datetime.strptime(d["updated_at"][:16], "%Y-%m-%d %H:%M").strftime("%Y.%m.%d %H:%M")
    st = lambda a: "未談BTC" if _quiet(a) else a.get("stance")
    n = lambda s: sum(1 for a in acc if st(a) == s)
    px = ""
    try:
        pf = os.path.join(HERE, "out/posgrid_now.json")
        if time.time() - os.path.getmtime(pf) < 7200:
            b = ok_num(json.load(open(pf)).get("btc"), True)
            if b: px = f"｜BTC {b:,.0f}"
    except Exception:
        px = ""
    L = ["BTC 分析師觀點", f"{ts}{px}", "", KOL_DIV, "【整體立場】",
         f"・看多 {n('偏多')}｜中性 {n('中性')}｜看空 {n('偏空')}｜未談 {n('未談BTC')}"]
    if d.get("summary"): L.append("・" + xh(kfmt(d["summary"]).strip()))
    if d.get("common_levels"):
        L += ["", KOL_DIV, "【共同關注價位】"] + ["・" + kfmt(x).strip() for x in d["common_levels"].split("｜") if x.strip()]
    if d.get("divergence"):
        L += ["", KOL_DIV, "【主要分歧】"] + ["・" + xh(kfmt(x).strip()).rstrip("。") for x in re.split(r"[；;]", d["divergence"]) if x.strip()]
    lab = {"偏多": "看多", "偏空": "看空", "中性": "中性", "未談BTC": "未談"}
    order = {"偏多": 0, "中性": 1, "偏空": 2, "未談BTC": 3}
    L += ["", KOL_DIV, "【各分析師】"]
    quiet = []
    for a in sorted(acc, key=lambda a: order.get(st(a), 9)):
        if st(a) == "未談BTC": quiet.append(xh_name(a["handle"])); continue
        L.append(f"・{xh_name(a['handle'])}｜{lab.get(a.get('stance'), a.get('stance', '-'))}" + (f"（{a['latest_post'][5:].replace('-', '/')}）" if a.get("latest_post") else "") + (f"：{_one(a)}" if _one(a) else ""))
    if quiet: L.append("・近期未談 BTC：" + "、".join(quiet))
    try:   # CryptoQuant top-5 BTC analysts (cq_consensus.py --kol, run as a script, reads the daily cache); optional
        if summary_opts().get("omit_cq"): raise RuntimeError("omit_cq")
        cq = subprocess.run([sys.executable, os.path.join(HERE, "cq_consensus.py"), "--kol"], cwd=HERE, capture_output=True, text=True, timeout=90).stdout.strip()
        if cq.startswith("【CryptoQuant"): L += ["", KOL_DIV] + cq.splitlines()
    except Exception as e: print("cq kol skipped:", e, file=sys.stderr)
    L += ["", "僅整理公開觀點，非投資建議"]
    return kol_public(EMOJI.sub("", "\n".join(L)))[:4900]
def summary_opts():
    """Persistent switches for /btc 持倉摘要. Defaults follow the 11/17 cuts; file can flip a flag back."""
    d = {"omit_retail": True, "omit_bitfinex": True, "omit_consensus": True,
         "omit_binance_block": True, "omit_structure": True, "omit_price_source_text": True,
         "omit_okx": True, "omit_cq": False}   # omit_okx／omit_cq：授權移除開關（2026-11-26），預設關
    path = os.path.join(HERE, "btc_summary.json")
    try:
        if os.path.isfile(path):
            raw = json.loads(open(path, encoding="utf-8").read())
            if isinstance(raw, dict):
                d.update({k: bool(raw[k]) for k in d if k in raw})
    except Exception as e:
        print("summary_opts:", e, file=sys.stderr)
    for k, env in (("omit_okx", "BTC_OMIT_OKX"), ("omit_cq", "BTC_OMIT_CQ")):
        v = os.environ.get(env)
        if v not in (None, ""): d[k] = v.strip().lower() in ("1", "true", "yes", "on")
    d["omit_okx"] = True   # 2027-01-01：OKX 已永久移除
    return d

def _drop_section(text, title_pat):
    return re.sub(r"\n*" + re.escape(DIV) + r"\n" + title_pat + r".*?(?=\n\n" + re.escape(DIV) + r"\n|\Z)", "", text, flags=re.S).rstrip()

def report_when_line(when, px):
    """2026.11.17 07:31｜BTC 65,197（台北時間，2026-12-29 起不寫時區）。px 空＝沒有有效現價，只寫時間。"""
    return when.strftime("%Y.%m.%d %H:%M") + (f"｜{px}" if px else "")

def sync_forecast_header(fc, text):
    """Copy the summary time/price line onto the forecast header.
    短線段不再重複現價與時間，預測文只剩標題有時間，所以寫成 MM/DD HH:MM，不寫時區（packs/runner.py verify_btc 會檢查這個格式）。
    摘要標題維持 YYYY.MM.DD，Worker 的更新時間從那裡解析。"""
    if not fc or not text: return fc
    Lsum, Lfc = text.splitlines(), fc.splitlines()
    if len(Lsum) > 1 and len(Lfc) > 1:
        Lfc[1] = re.sub(r"^\d{4}\.(\d{2})\.(\d{2}) ", r"\1/\2 ", Lsum[1])
        return "\n".join(Lfc)
    return fc

OI_KEYS = (("Binance", "binance_未平倉_usd"), ("Gate", "未平倉_gate_usd"), ("OKX", "未平倉_okx_usd"))
FUND_KEYS = (("OKX", "資金費率_okx_8h_pct"), ("Gate", "資金費率_gate_pct"))
WHALE_EMPTY = []   # 本次【大戶】沒有任何有效數據而移除時，add_rvw 記在這裡
def summary_gaps(j):
    """這次的數據裡，哪些摘要段落完全沒有有效值（所以刻意不發）。只供內部狀態。"""
    if not j: return list(WHALE_EMPTY)   # 沒有這次的數據（只給 --text／--image），無從判斷
    no_okx = summary_opts().get("omit_okx")
    has = lambda keys, pos: any(ok_num(j.get(k), pos) is not None for n, k in keys if not (no_okx and n == "OKX"))
    return (list(WHALE_EMPTY) + ([] if has(OI_KEYS, True) else ["未平倉量"]) + ([] if has(FUND_KEYS, False) else ["資金費率"]))
SUMMARY_SECS = ("大戶", "未平倉量", "資金費率")
def summary_titles(text): return [s for s in SUMMARY_SECS if f"【{s}】" in (text or "")]
def summary(j, when):
    g = j.get
    px = f"BTC {g('btc'):,.0f}" if ok_num(g("btc"), True) else ""
    def sec(*lines): return ["", DIV, *lines]
    L = ["BTC 持倉數據", report_when_line(when, px)]
    # Lead sections, in order: 1 分析師觀點, 2 持倉變化; then the positioning sections.
    for lead in (change_section,):   # analyst views moved to /analyst (btc/kol_latest.json)
        L += lead(sec)
    # 【大戶】 skeleton (add_rvw fills 大戶持倉／大戶帳戶). 散戶／全體帳戶／巨鯨散戶差已關。
    L += sec("【大戶】",
             "・大戶持倉：",
             "・大戶帳戶：",
             "・定義：Binance 保證金前 20%；Gate/Bitget 未公開。" if summary_opts().get("omit_okx")
             else "・定義：Binance 保證金前 20%；OKX 持倉前 5%；Gate/Bitget 未公開。")
    # 各段只列有效值；整段沒有有效值就不發（標題、內容、分隔線都不放），原因由 summary_gaps 記進內部狀態
    def oi(name, k):
        c = g(k.replace("_usd", "_24h_pct"))
        return f"{name} {busd(g(k))}" + (f" ({pct(c)} 24h)" if ok_num(c) is not None else "")
    def rate(name, k): return f"{name} {pct(g(k), 4)}"
    no_okx = summary_opts().get("omit_okx")
    oi_parts = [oi(n, k) for n, k in OI_KEYS if ok_num(g(k), True) is not None and not (no_okx and n == "OKX")]
    if oi_parts: L += sec("【未平倉量】", "・" + "｜".join(oi_parts))
    if no_okx:
        if ok_num(g("資金費率_gate_pct")) is not None:
            L += sec("【資金費率】", f"・Gate 每 8h {pct(g('資金費率_gate_pct'),4)}")
    else:
        fr = [rate(n, k) for n, k in FUND_KEYS if ok_num(g(k)) is not None]
        if fr: L += sec("【資金費率】", "・每 8h：" + "｜".join(fr))
    opt = summary_opts()
    if not opt.get("omit_bitfinex"):
        bl, bs = ok_num(g("bitfinex_多_btc"), True), ok_num(g("bitfinex_空_btc"), True)
        bf = ([pct(g("多空差值_bitfinex_pct"), 2)] if ok_num(g("多空差值_bitfinex_pct")) is not None else []) + ([f"多 {bl:,.0f}／空 {bs:,.0f} BTC"] if bl and bs else [])
        if bf: L += sec("【Bitfinex 槓桿】", "・" + "｜".join(bf))
    if not summary_opts().get("omit_binance_block"):
        bn = [f"{n} {pct(g(k))}" for n, k in (("全部", "binance_多空差值_全部"), ("大戶持倉", "binance_多空差值_大戶持倉")) if ok_num(g(k)) is not None]
        rows = (["・" + "｜".join(bn)] if bn else []) + ([f"・巨鯨vs散戶 {f1(g('binance_巨鯨散戶差'),2)}"] if ok_num(g("binance_巨鯨散戶差")) is not None else [])
        if rows: L += sec("【Binance】", *rows)
    t = EMOJI.sub("", "\n".join(L))[:4900]
    assert not EMOJI.search(t)
    return t
def publish_kol_dry(when, stamp, out_dir):
    """--kol-only --dry-run: same render + JPEG/preview + kol_text as publish_kol, written to out_dir only.
    No GitHub upload, no kol_latest.json change, no LINE."""
    txt_checked = kol_text()   # 文字不合格就不輸出
    os.makedirs(out_dir, exist_ok=True)
    r = subprocess.run([os.path.join(HERE, ".venv/bin/python"), os.path.join(HERE, "kol_chart.py"),
                        "--out-prefix", os.path.join(out_dir, f"btc_kol_{stamp}")],
                       cwd=HERE, capture_output=True, text=True, timeout=180)
    if r.stderr: print(r.stderr.rstrip(), file=sys.stderr)
    if r.returncode != 0:
        raise RuntimeError(f"kol_chart exit {r.returncode}")
    paths = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().endswith(".png")]
    imgs = []
    for i, png in enumerate(paths, 1):
        ki = Image.open(png).convert("RGB")
        kb = os.path.join(out_dir, f"p{i}.jpg"); ki.save(kb, "JPEG", quality=90, optimize=True)
        kq = ki.copy(); kq.thumbnail((1024, 1024)); kpv = os.path.join(out_dir, f"p{i}_preview.jpg"); kq.save(kpv, "JPEG", quality=85, optimize=True)
        ph = ki.copy(); ph = ph.resize((1080, round(ki.size[1] * 1080 / ki.size[0])), Image.Resampling.LANCZOS)
        kph = os.path.join(out_dir, f"p{i}_phone.jpg"); ph.save(kph, "JPEG", quality=88, optimize=True)
        imgs.append({"page": i, "image": kb, "preview": kpv, "phone": kph})
    txt = txt_checked
    open(os.path.join(out_dir, "kol_text.txt"), "w", encoding="utf-8").write(txt)
    k = {"date": when.strftime("%Y-%m-%d %H:%M"), "kol_text": txt, "kol_images": imgs, "dry_run": True}
    open(os.path.join(out_dir, "kol_latest.preview.json"), "w", encoding="utf-8").write(json.dumps(k, ensure_ascii=False, indent=1))
    print("KOL_DRY_RUN", len(imgs), out_dir, file=sys.stderr)
    return imgs
def publish_kol(when, stamp, require=False):
    """Analyst image(s) + btc/kol_latest.json only. Never touches btc/latest.json.
    Phone layout may yield 2 PNGs. Worker still reads kol_image_url/kol_preview_url (page 1).
    Extra pages go to kol_image_url_2 / kol_images (forward-compatible). On render/layout/overlap
    failure: do not upload; keep previous kol_latest. If require=True ( --kol-only ), re-raise/exit."""
    os.makedirs(os.path.join(HERE, "out/publish"), exist_ok=True)
    try:
        txt_checked = kol_text()   # 上傳任何圖片前先檢查文字
        r = subprocess.run([os.path.join(HERE, ".venv/bin/python"), os.path.join(HERE, "kol_chart.py")],
                           cwd=HERE, capture_output=True, text=True, timeout=180)
        if r.stderr:
            print(r.stderr.rstrip(), file=sys.stderr)
        if r.returncode != 0:
            raise RuntimeError(f"kol_chart exit {r.returncode} (layout/overlap failed; kept previous kol_latest)")
        paths = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().endswith(".png")]
        if not paths:
            raise RuntimeError("kol_chart produced no PNG paths")
        uploaded = []
        for i, png in enumerate(paths, 1):
            ki = Image.open(png).convert("RGB")
            tag = f"_p{i}" if len(paths) > 1 else ""
            kb = os.path.join(HERE, f"out/publish/btc_kol_{stamp}{tag}.jpg")
            ki.save(kb, "JPEG", quality=90, optimize=True)
            kq = ki.copy(); kq.thumbnail((1024, 1024))
            kpv = kb[:-4] + "_preview.jpg"; kq.save(kpv, "JPEG", quality=85, optimize=True)
            m1 = "btc/" + os.path.basename(kb); m2 = "btc/" + os.path.basename(kpv)
            u1 = pinned(gh_put(m1, open(kb, "rb").read(), "btc kol " + stamp + tag), m1)
            u2 = pinned(gh_put(m2, open(kpv, "rb").read(), "btc kol preview " + stamp + tag), m2)
            uploaded.append({"page": i, "image_url": u1, "preview_url": u2, "local_jpg": kb, "local_png": png})
        # Worker-compatible primary fields = page 1; extras for multi-image clients
        k = {"date": when.strftime("%Y-%m-%d %H:%M"), "kol_text": txt_checked,
             "kol_image_url": uploaded[0]["image_url"],
             "kol_preview_url": uploaded[0]["preview_url"],
             "kol_images": [{"image_url": u["image_url"], "preview_url": u["preview_url"], "page": u["page"]} for u in uploaded]}
        if len(uploaded) > 1:
            k["kol_image_url_2"] = uploaded[1]["image_url"]
            k["kol_preview_url_2"] = uploaded[1]["preview_url"]
        gh_put("btc/kol_latest.json", json.dumps(k, ensure_ascii=False, indent=1).encode(), "btc kol latest " + stamp)
        print("KOL_IMAGES", len(uploaded), *[u["local_jpg"] for u in uploaded], file=sys.stderr)
        return uploaded
    except Exception as e:
        print("kol image skipped:", e, file=sys.stderr)
        if require:
            raise
        return None
def add_structure(text):
    """Insert the objective structure section (btc_structure.py, run as a script) before 【Binance…】, else at the end.
    If omit_structure, drop any existing block and do not insert.
    Title 【技術結構】 (old title 【技術結構（客觀數據，非投資建議）】 also recognised): any existing structure block is
    replaced by the fresh one, so it never appears twice. On any failure/timeout the text is returned unchanged."""
    if summary_opts().get("omit_structure"):
        return _drop_section(text, r"【技術結構(?:】|（客觀數據，非投資建議）】)")
    try:
        m = re.search(r"｜BTC ([\d,]+(?:\.\d+)?)", "\n".join(text.splitlines()[:3]))
        cmd = [sys.executable, os.path.join(HERE, "btc_structure.py")] + (["--price", m.group(1).replace(",", "")] if m else [])
        sec = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=45).stdout.strip()
        if not sec.startswith("【技術結構") or len(sec.splitlines()) != 2: return text
        old = re.compile(r"\n*" + re.escape(DIV) + r"\n【技術結構(?:】|（客觀數據，非投資建議）】)\n(?:・[^\n]*(?:\n|$))*")
        t = old.sub("\n", text).rstrip()   # drop any existing structure block (new or old title)
        blk = "\n\n" + DIV + "\n" + sec
        i = t.find("\n\n" + DIV + "\n【Binance")
        return (t[:i] + blk + t[i:] if i >= 0 else t + blk)[:4900]
    except Exception as e:
        print("structure skipped:", e, file=sys.stderr); return text
def add_range(text):
    """Append the range_body.py (run as a script) consolidation line inside 【技術結構】, once. Unchanged on failure / no active range."""
    try:
        ln = subprocess.run([os.path.join(HERE, ".venv/bin/python"), os.path.join(HERE, "range_body.py"), "--line"], cwd=HERE, capture_output=True, text=True, timeout=60).stdout.strip()
        if not ln.startswith("盤整區 ") or "\n" in ln: return text
        t = re.sub(r"\n・盤整區 [^\n]*", "", text)
        m = re.search(r"【技術結構】\n(?:・[^\n]*(?:\n|$))*", t)
        if not m: return text
        blk = m.group(0).rstrip("\n")
        return (t[:m.start()] + blk + "\n・" + ln + t[m.start() + len(blk):])[:4900]
    except Exception as e:
        print("range skipped:", e, file=sys.stderr); return text
def add_consensus(text):
    """Insert 【分析師共識】 (cq_consensus.py --line, run as a script; CryptoQuant σ as a contrarian gauge, cache refreshed daily)
    right before 【技術結構】 (else before 【Binance…】, else at the end). Replaced if present, so it appears once. Unchanged on failure."""
    if summary_opts().get("omit_consensus") or summary_opts().get("omit_cq"):
        return _drop_section(text, r"【分析師共識】")
    try:
        sec = subprocess.run([sys.executable, os.path.join(HERE, "cq_consensus.py"), "--line"], cwd=HERE, capture_output=True, text=True, timeout=90).stdout.strip()
        if not sec.startswith("【分析師共識】"): return text
        t = re.sub(r"\n*" + re.escape(DIV) + r"\n【分析師共識】.*?(?=\n\n" + re.escape(DIV) + r"\n|\Z)", "", text, flags=re.S).rstrip()
        i = t.find("\n\n" + DIV + "\n【技術結構")
        if i < 0: i = t.find("\n\n" + DIV + "\n【Binance")
        blk = "\n\n" + DIV + "\n" + sec
        return (t[:i] + blk + t[i:] if i >= 0 else t + blk)[:4900]
    except Exception as e:
        print("consensus skipped:", e, file=sys.stderr); return text
def add_fengge(text):
    """Insert 【短線交易模型】 (fengge_section.py, run as a script; Daniel 2026-10-24) after 【技術結構】, before 【Binance…】
    (else at the end). Replaced if present. Reference only, does not replace the main model. Unchanged on failure."""
    try:
        m = re.search(r"｜BTC ([\d,]+(?:\.\d+)?)", "\n".join(text.splitlines()[:3]))
        cmd = [sys.executable, os.path.join(HERE, "fengge_section.py")] + (["--price", m.group(1).replace(",", "")] if m else [])
        sec = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=60).stdout.strip()
        if not sec.startswith(("【交易模型】", "【短線交易模型】")): return text
        t = re.sub(r"\n*" + re.escape(DIV) + r"\n【(?:短線)?交易模型】.*?(?=\n\n" + re.escape(DIV) + r"\n|\Z)", "", text, flags=re.S).rstrip()
        i = t.find("\n\n" + DIV + "\n【Binance")
        blk = "\n\n" + DIV + "\n" + sec
        return (t[:i] + blk + t[i:] if i >= 0 else t + blk)[:4900]
    except Exception as e:
        print("fengge skipped:", e, file=sys.stderr); return text
def _short_model_script():
    for rel in ("short_model.py", os.path.join("scripts", "short_model.py")):
        path = os.path.join(HERE, rel)
        if os.path.isfile(path):
            return path
    return None

def _short_model_out():
    return os.path.join(HERE, "out", "short_model")

def _short_model_state():
    """短線狀態檔目錄：不放 out/（換機時 out、build、dist 會被清掉）。2026-11-30 R93 起。"""
    return os.path.join(HERE, "state", "short_model")

# 這次執行兩個模型的結果。ok=False 時該段這次不發布（不沿用舊檔，也不留 fengge 的同名段落），原因寫 log 與內部狀態
SHORT_RUN = {"ok": None, "reason": "", "warns": [], "levels_ok": False}
MIDLONG_RUN = {"ok": None, "reason": ""}
SHORT_FALLBACK_LOG = os.path.join(HERE, "logs", "short_fallback.log")
def _short_fail(reason):
    SHORT_RUN.update(ok=False, reason=(reason or "").strip()[-300:])
def _midlong_fail(reason):
    MIDLONG_RUN.update(ok=False, reason=(reason or "").strip()[-300:])
def _mtime(path):
    try: return os.stat(path).st_mtime_ns
    except OSError: return None
def fresh_section(path, before, title):
    """模型輸出檔在這次執行有重寫，且以 title 開頭、後面有內容，才算本次產出。before＝執行前的 _mtime。"""
    if _mtime(path) in (None, before): return False
    try: t = open(path, encoding="utf-8").read().strip()
    except (OSError, UnicodeDecodeError): return False
    return t.startswith(title) and bool(t[len(title):].strip())
def report_short_status(stamp, dry):
    """把短線 WARN 與這次不發布的段落印到 stdout 並寫 log；沒事就不輸出。
    SHORT_FALLBACK 這個標記沿用舊名（packs、quality_mech、routine 都認它），意思已改成「短線段這次不發布」。"""
    lines = [f"SHORT_WARN {w}" for w in SHORT_RUN["warns"]]
    if SHORT_RUN["ok"] is False:
        lines.append(f"SHORT_FALLBACK 短線模型這次失敗，不發布【短線】段；原因：{SHORT_RUN['reason'] or '未知'}")
    if MIDLONG_RUN["ok"] is False:
        lines.append(f"MIDLONG_MISSING 中長期模型這次失敗，不發布【中期】【長期】段；原因：{MIDLONG_RUN['reason'] or '未知'}")
    if not lines:
        return
    for ln in lines:
        print(ln)
        print(ln, file=sys.stderr)
    try:
        os.makedirs(os.path.dirname(SHORT_FALLBACK_LOG), exist_ok=True)
        with open(SHORT_FALLBACK_LOG, "a", encoding="utf-8") as fh:
            for ln in lines:
                fh.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M')} stamp={stamp}{' dry-run' if dry else ''} {ln}\n")
    except OSError as e:
        print("short_fallback log failed:", e, file=sys.stderr)
def run_short_model(price=None, when=None):
    """Run short_model.py as a script (never import). Returns the output dir or None.
    price／when 為發布標題的統一現價與時間，傳給 --price／--when，不再讓短線自己抓價。"""
    script = _short_model_script()
    if not script:
        print("short_model skipped: script not found", file=sys.stderr)
        _short_fail("找不到 short_model.py")
        return None
    out = _short_model_out()
    os.makedirs(out, exist_ok=True)
    cmd = [sys.executable, script, "--out", out, "--state-dir", _short_model_state()]
    if price is not None:
        cmd += ["--price", str(price)]
    if when is not None:
        ts = when.strftime("%Y-%m-%d %H:%M") if hasattr(when, "strftime") else str(when)
        cmd += ["--when", ts]
    fp, lp = os.path.join(out, "forecast_short.txt"), os.path.join(out, "levels.json")
    before, lv_before = _mtime(fp), _mtime(lp)
    try:
        r = subprocess.run(cmd, cwd=HERE,
                           capture_output=True, text=True, timeout=90)
        if r.stderr:
            print(r.stderr.rstrip(), file=sys.stderr)
        SHORT_RUN["warns"] = [ln.split("WARN short_model:", 1)[1].strip() for ln in (r.stderr or "").splitlines() if "WARN short_model:" in ln]
        if r.returncode != 0:
            print("short_model failed:", (r.stderr or r.stdout or "")[-500:], file=sys.stderr)
            _short_fail(f"exit {r.returncode}：" + " ".join(ln for ln in (r.stderr or r.stdout or "").splitlines() if "WARN short_model:" not in ln)[-250:])
            return None
        if not fresh_section(fp, before, "【短線】"):
            print("short_model failed: no forecast_short.txt from this run", file=sys.stderr)
            _short_fail("exit 0，但沒有本次的 forecast_short.txt")
            return None
        SHORT_RUN.update(ok=True, reason="", levels_ok=_mtime(lp) not in (None, lv_before))
        return out
    except Exception as e:
        print("short_model skipped:", e, file=sys.stderr)
        _short_fail(f"{type(e).__name__}: {e}")
        return None


def _midlong_voice_config_path():
    """和 publish_btc.py 同目錄的 midlong_voice.json（上線持久開關）；其次才看 data/。"""
    for rel in ("midlong_voice.json", os.path.join("data", "midlong_voice.json")):
        path = os.path.join(HERE, rel)
        if os.path.isfile(path):
            return path
    return os.path.join(HERE, "midlong_voice.json")

def midlong_voice_on():
    """是否用 midlong_model.py 取代【中期】【長期】。
    持久設定讀 midlong_voice.json 的 enabled。環境變數 MIDLONG_VOICE 若有設，暫時覆蓋。"""
    env = os.environ.get("MIDLONG_VOICE")
    if env is not None and str(env).strip() != "":
        return str(env).strip().lower() in ("1", "true", "yes", "on")
    path = _midlong_voice_config_path()
    try:
        d = json.loads(open(path, encoding="utf-8").read())
        return bool(d.get("enabled"))
    except Exception:
        return False

def _midlong_model_script():
    for rel in (os.path.join("scripts", "midlong_model.py"), "midlong_model.py"):
        path = os.path.join(HERE, rel)
        if os.path.isfile(path):
            return path
    return None

def _midlong_model_out():
    return os.path.join(HERE, "out", "midlong")

def run_midlong_model(price=None):
    """Run midlong_model.py as a script (never import). Returns the output dir or None.
    price 為發布標題的統一現價，傳給 --price，不用 K 線快取裡的現價。"""
    script = _midlong_model_script()
    if not script:
        print("midlong_model skipped: script not found", file=sys.stderr)
        _midlong_fail("找不到 midlong_model.py")
        return None
    out = _midlong_model_out()
    os.makedirs(out, exist_ok=True)
    cmd = [sys.executable, script, "--out", out]
    if price is not None:
        cmd += ["--price", str(price)]
    fp = os.path.join(out, "forecast_midlong.txt"); before = _mtime(fp)
    try:
        r = subprocess.run(cmd, cwd=HERE,
                           capture_output=True, text=True, timeout=90)
        if r.stderr:
            print(r.stderr.rstrip(), file=sys.stderr)
        if r.returncode != 0:
            print("midlong_model failed:", (r.stderr or r.stdout or "")[-500:], file=sys.stderr)
            _midlong_fail(f"exit {r.returncode}：" + " ".join((r.stderr or r.stdout or "").splitlines())[-250:])
            return None
        if not fresh_section(fp, before, "【中期】"):
            print("midlong_model failed: no forecast_midlong.txt from this run", file=sys.stderr)
            _midlong_fail("exit 0，但沒有本次的 forecast_midlong.txt")
            return None
        MIDLONG_RUN.update(ok=True, reason="")
        return out
    except Exception as e:
        print("midlong_model skipped:", e, file=sys.stderr)
        _midlong_fail(f"{type(e).__name__}: {e}")
        return None

def fetch_levels(price=None, when=None, reuse=False):
    """short_model.py --levels first (script, never import); fall back to fengge_section.py --levels.
    reuse=True：直接讀剛剛 run_short_model 寫好的 levels.json，不再重跑。
    levels.json 會進摘要與短文的短線方向、支撐壓力，所以只用本次產出的；短線模型這次失敗就不讀舊檔、也不重跑，改用 fengge 這次現算的價位。"""
    outdir = _short_model_out()
    lv_path = os.path.join(outdir, "levels.json")
    if reuse and SHORT_RUN["ok"] and SHORT_RUN["levels_ok"]:
        try:
            return json.loads(open(lv_path, encoding="utf-8").read())
        except Exception:
            pass
    try:
        script = _short_model_script()
        if script and SHORT_RUN["ok"] is not False:
            cmd = [sys.executable, script, "--levels", "--out", outdir, "--state-dir", _short_model_state()]
            if price is not None:
                cmd += ["--price", str(price)]
            if when is not None:
                ts = when.strftime("%Y-%m-%d %H:%M") if hasattr(when, "strftime") else str(when)
                cmd += ["--when", ts]
            out = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=90)
            if out.stderr:
                print(out.stderr.rstrip(), file=sys.stderr)
            text = (out.stdout or "").strip() if out.returncode == 0 else ""
            for ln in reversed(text.splitlines()):
                if ln.startswith("{"):
                    return json.loads(ln)
    except Exception as e:
        print("short_model levels skipped:", e, file=sys.stderr)
    try:
        cmd = [sys.executable, os.path.join(HERE, "fengge_section.py"), "--levels"]
        if price is not None: cmd += ["--price", str(int(float(str(price).replace(",", ""))))]
        out = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=60).stdout.strip()
        for ln in reversed(out.splitlines()):
            if ln.startswith("{"): return json.loads(ln)
    except Exception as e:
        print("levels skipped:", e, file=sys.stderr)
    return None
def align_levels(text, lv):
    """Patch 摘要短線方向 + 解讀 short-term clause + 支撐｜壓力 so they match short_bias (lv from fetch_levels)."""
    if not text or not lv: return text
    bias = lv.get("bias") or ""
    watch = lv.get("watch") or ""
    sp = lv.get("support_pressure") or ""
    # 摘要 first line: BTC X，短線震盪/偏多/偏空 → same bias as forecast
    if bias:
        text = re.sub(r"(BTC [\d,]+(?:\.\d+)?，)短線(?:震盪|偏多|偏空|觀望)", r"\1短線" + bias, text, count=1)
        text = re.sub(r"(BTC [\d,]+(?:\.\d+)?，[^\n]*?)走勢偏[多空]", r"\1短線" + bias, text, count=1)
    if watch:
        def _jiedu(m):
            pre = m.group(1).rstrip("；。，、 \t")
            body = (pre + "；" if pre else "") + watch
            if not body.endswith("。"): body += "。"
            return "解讀：" + body
        # Match 短線仍偏 / 短線偏 / 短線傾向偏 (agent prose varies)
        text = re.sub(r"解讀：(.*?)短線(?:仍|傾向)?(?:偏[^\n]*|觀望[^\n]*)", _jiedu, text)
    if sp:
        text = re.sub(r"(?m)^(?:支撐\s+[^\n]*｜壓力\s+[^\n]*|壓力\s+[^\n]*｜支撐\s+[^\n]*)$", sp, text)
    return text
def align_forecast(fc, lv):
    """Force forecast 【短線】失效 line to lv['forecast_invalid'] (same short_bias as 摘要/數據)."""
    if not fc or not lv or not lv.get("forecast_invalid"): return fc
    return re.sub(
        r"(【短線】(?:數天)?\n方向：偏[多空]｜目標 [^｜\n]+｜失效：)[^\n]+",
        lambda m: m.group(1) + lv["forecast_invalid"],
        fc, count=1)
SUMMARY_SEND = os.path.join(HERE, "out/publish/summary_send.txt")
LEAD_SEND = os.path.join(HERE, "out/publish/lead_send.txt")
FORECAST_IN_SUMMARY = False   # Worker sends forecast_parts as separate messages (2026-10-24 17:44)
FORECAST_FILE = os.path.join(HERE, "out/publish/forecast_send.txt")

MODEL_RE = r"\n*" + re.escape(DIV) + r"\n【(?:短線)?交易模型】.*?(?=\n\n" + re.escape(DIV) + r"\n|\Z)"
def strip_model(text):
    """Drop 【交易模型】 from the data message (it now lives in forecast_text)."""
    return re.sub(MODEL_RE, "", text, flags=re.S).rstrip()
FORECAST_STATUS_FILE = os.path.join(HERE, "out/publish/forecast_status.json")
# 本次預測各段的內部狀態（不進公開文字）：ok＝模型本次產出；missing＝模型失敗，該段已移除；midlong=off＝MIDLONG_VOICE 刻意關閉。run_id 由 packs/runner.py 以環境變數傳入，用來確認狀態檔是同一次執行寫的
# summary_removed＝這次沒有任何有效數據而刻意不發的摘要段落（預期的降級）；packs/runner.py 與 sched/quality_mech.py 只認這裡有記錄的缺段
FORECAST_STATUS = {"fengge": "missing", "fengge_error": "", "spot_kline": {}, "short": "missing", "midlong": "missing", "summary_removed": []}
def write_forecast_status(stamp, dry, fc):
    st = dict(FORECAST_STATUS, run_id=os.environ.get("BTC_PUBLISH_RUN_ID", ""), stamp=stamp, dry_run=bool(dry),
              written_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), short_error=SHORT_RUN["reason"], midlong_error=MIDLONG_RUN["reason"],
              result="failed" if not fc else "partial" if "missing" in [FORECAST_STATUS[k] for k in ("fengge", "short", "midlong")] else "ok")
    try:
        tmp = FORECAST_STATUS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh: json.dump(st, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, FORECAST_STATUS_FILE)
    except OSError as e: print("WARN forecast_status write failed:", e, file=sys.stderr)
    print("FORECAST_STATUS", json.dumps(st, ensure_ascii=False), file=sys.stderr)
    return st
PARTIAL_MSG = "預測部分缺漏：fengge 交易模型沒有產出，已用短線與中長期模型照常發布"
def partial_msgs(st):
    """每個缺漏的部分各一則告警。告警以訊息全文去重，所以不同段落的缺漏會分開留存，不會互相蓋掉。"""
    out = []
    if st.get("short") == "missing": out.append("預測部分缺漏：短線模型失敗，這次沒有發布【短線】段")
    if st.get("midlong") == "missing": out.append("預測部分缺漏：中長期模型失敗，這次沒有發布【中期】【長期】段")
    if st.get("fengge") == "missing": out.append("預測部分缺漏：fengge 交易模型沒有產出" if out else PARTIAL_MSG)
    return out
def removed_msgs(st): return [f"摘要部分缺漏：這次沒有任何有效數據，沒有發布【{s}】段" for s in st.get("summary_removed") or []]
def alert_partial(st, dry, alerts_path=None, flag_path=None):
    """部分缺漏寫進 state/mech_alerts.json（沿用 sched/mech_jobs.py add_alert）；dry-run 只印 stderr。任何失敗都不擋發布。"""
    msgs = (partial_msgs(st) if st.get("result") == "partial" else []) + removed_msgs(st)
    if not msgs: return
    detail = {k: st.get(k) for k in ("stamp", "fengge", "fengge_error", "short", "short_error", "midlong", "midlong_error", "summary_removed")}
    if dry:
        for msg in msgs: print("ALERT_DRY_RUN [btc_forecast]", msg, json.dumps(detail, ensure_ascii=False), file=sys.stderr)
        return
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("mech_jobs", os.path.join(HERE, "sched", "mech_jobs.py"))
        mj = importlib.util.module_from_spec(sp); sp.loader.exec_module(mj)
        # 明確給路徑：mech_jobs 的預設路徑寫死正式目錄
        for msg in msgs:
            mj.add_alert("btc_forecast", msg, detail, alerts_path or os.path.join(HERE, "state", "mech_alerts.json"),
                         flag_path or os.path.join(HERE, "state", "mech_alerts.flag"))
            print("ALERT_WRITTEN [btc_forecast]", msg, file=sys.stderr)
    except Exception as e: print("WARN partial alert failed:", type(e).__name__, e, file=sys.stderr)
def run_fengge_forecast(price_txt):
    """fengge_section.py --forecast-compact；失敗回 ""，原因與 K 線來源記進 FORECAST_STATUS。"""
    try:
        cmd = [sys.executable, os.path.join(HERE, "fengge_section.py"), "--forecast-compact"] + (["--price", price_txt] if price_txt else [])
        r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=90)
    except Exception as e:
        print("fengge forecast failed:", e, file=sys.stderr)
        FORECAST_STATUS["fengge_error"] = f"{type(e).__name__}: {e}"[-300:]; return ""
    if r.stderr:   # fengge 失敗時仍 exit 0、stdout 空，原因只在 stderr（BA-27）
        print(r.stderr.rstrip(), file=sys.stderr)
    FORECAST_STATUS["spot_kline"] = {iv: s for s, iv in re.findall(r"^SPOT_KLINE source=(\S+) interval=(\S+)", r.stderr or "", re.M)}
    fc = r.stdout.strip()
    if fc.startswith("BTC 走勢預測"):
        FORECAST_STATUS["fengge"] = "ok"; return fc
    FORECAST_STATUS["fengge_error"] = ((r.stderr or "").strip().splitlines() or [f"exit {r.returncode}, empty output"])[-1][-300:]
    return ""
def build_forecast(text, price=None, when=None):
    """BTC 走勢預測＝標題兩行＋本次由模型產出的段落。標題取自 fengge_section.py；fengge 失敗時用同格式的標題，內部狀態記 missing。
    【短線】只用 short_model.py、【中期】【長期】只用 midlong_model.py 這次的輸出；哪個模型失敗，那一段連標題都不放（不沿用舊檔，也不用 fengge 的段落代替）。
    中長期模型被 midlong_voice.json（enabled）或 MIDLONG_VOICE=0 關閉時，維持用 fengge 的【中期】【長期】。三段都沒有就回 ""。
    The time line reuses the summary's timestamp so the Worker footer time is identical.
    price／when 傳給 midlong（與已寫好的 short 段），與標題現價同一份。"""
    try:
        m = re.search(r"｜BTC ([\d,]+(?:\.\d+)?)", "\n".join(text.splitlines()[:3]))
        fengge = run_fengge_forecast(m.group(1).replace(",", "") if m else None)
        px = m.group(1) if m else f"{price:,.0f}" if ok_num(price, True) else ""
        head = "\n".join(fengge.splitlines()[:2]) if fengge else "BTC 走勢預測\n" + report_when_line(when or datetime.now(), "BTC " + px if px else "")
        ts = re.search(r"\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}", text)
        if ts: head = re.sub(r"\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}", ts.group(0), head, count=1)
        secs = []
        if SHORT_RUN["ok"] is None: run_short_model(price=price, when=when)
        if SHORT_RUN["ok"]:
            secs.append(open(os.path.join(_short_model_out(), "forecast_short.txt"), encoding="utf-8").read().strip())
            FORECAST_STATUS["short"] = "ok"
        if midlong_voice_on():
            ml_out = run_midlong_model(price=price)
            if ml_out:
                secs.append(open(os.path.join(ml_out, "forecast_midlong.txt"), encoding="utf-8").read().strip())
                FORECAST_STATUS["midlong"] = "ok"
        else:
            FORECAST_STATUS["midlong"] = "off"
            kept = re.search(r"【中期】.*", fengge, flags=re.S)
            if kept: secs.append(kept.group(0).strip())
        if not secs:
            print("forecast skipped: 短線、中長期這次都沒有可用段落", file=sys.stderr); return ""
        return "\n\n".join([head] + secs) + "\n"   # no truncation: split into parts instead (Daniel 2026-10-24 17:38)
    except Exception as e:
        print("forecast skipped:", e, file=sys.stderr); return ""
LINE_MAX = 4950
def split_parts(t, lim=LINE_MAX):
    """Split on section boundaries (blank line + DIV); oversize sections fall back to line breaks. Each part <= lim chars."""
    secs = re.split(r"\n\n(?=" + re.escape(DIV) + r"\n)", t.strip()) if t else []
    units = []
    for x in secs:
        if len(x) <= lim: units.append(x); continue
        cur = ""
        for ln in x.split("\n"):
            while len(ln) > lim: units.append(ln[:lim]); ln = ln[lim:]
            if cur and len(cur) + 1 + len(ln) > lim: units.append(cur); cur = ln
            else: cur = cur + "\n" + ln if cur else ln
        if cur: units.append(cur)
    parts, cur = [], ""
    for u in units:
        if cur and len(cur) + 2 + len(u) > lim: parts.append(cur); cur = u
        else: cur = cur + "\n\n" + u if cur else u
    if cur: parts.append(cur)
    return parts
def write_forecast_parts(fc):
    """out/publish/forecast_send.txt = full forecast; forecast_part1.txt, part2... each <= 4950 chars (for chat push / future Worker)."""
    for f in glob.glob(os.path.join(HERE, "out/publish/forecast_part*.txt")): os.remove(f)
    parts = split_parts(fc)
    for i, x in enumerate(parts, 1):
        with open(os.path.join(HERE, f"out/publish/forecast_part{i}.txt"), "w") as fh: fh.write(x)
    return parts
def merge_summary(fc, data):
    """Forecast prepended while the merged text fits one LINE message; otherwise summary_text = data only and
    the forecast goes out as separate parts (forecast_send.txt / forecast_part*.txt / forecast_parts). Nothing dropped."""
    if not (FORECAST_IN_SUMMARY and fc): return data
    m = fc + "\n\n" + DIV + "\n\n" + data
    return m if len(m) <= LINE_MAX else data
BN_FRESH = 2 * 3600
def bn_latest():
    import sqlite3
    try:
        c = sqlite3.connect(f"file:{os.path.join(HERE, 'data/positioning2.db')}?mode=ro", uri=True, timeout=20)
        r = c.execute("select ts,global_account,top_position from binance where global_account is not null and top_position is not null order by ts desc limit 1").fetchone(); c.close()
        return r
    except Exception:
        return None
def bn_header(r=None):
    """【Binance】 when the newest binance row is live (www.binance.com, <=2h old); else 【Binance（截至 MM/DD HH:MM）】 (daily-dump fallback)."""
    r = r or bn_latest(); ts = r[0] if r else None
    if ts and time.time() - ts <= BN_FRESH: return "【Binance】"
    return f"【Binance（截至 {datetime.fromtimestamp(ts).strftime('%m/%d %H:%M')}）】" if ts else "【Binance】"
def add_binance(text):
    """Rebuild the 【Binance…】 block from positioning2.db (same formulas as positioning_grid.py), so title and numbers match."""
    if summary_opts().get("omit_binance_block"):
        return _drop_section(text, r"【Binance[^\n]*】")
    r = bn_latest()
    if not r: return text
    if any(ok_num(x) is None for x in r[1:3]): return text
    d = lambda x: (x - 1) / (x + 1) * 100
    blk = [bn_header(r), f"・全部 {pct(d(r[1]))}｜大戶持倉 {pct(d(r[2]))}", f"・巨鯨vs散戶 {f1(r[2] - r[1], 2)}"]
    t = re.sub(r"\n*" + re.escape(DIV) + r"\n【Binance[^\n]*】.*?(?=\n\n" + re.escape(DIV) + r"\n|\Z)", "", text, flags=re.S).rstrip()
    return (t + "\n\n" + DIV + "\n" + "\n".join(blk))[:4900]   # last section, after 【技術結構】
def strip_hl(text):
    """Hyperliquid removed 2026-10-20 (Daniel): drop HL from any supplied text (OI item, 1h funding line)."""
    t = re.sub(r"｜HL \$[^｜\n]*", "", text)
    t = re.sub(r"\n・每 1h：HL [^\n]*", "", t)
    return re.sub(r"\n[^\n]*(?:Hyperliquid|HL\*\*)[^\n]*", "", t)
def load_whale_data():
    """大戶淨部位（網站公開 JSON）抓一次，卡片與文字段共用。回傳 (資料, 文字段)；失敗寫 PARTIAL 並回 (None, "")，其他照常發布。"""
    data, sec, reason = hl_whale_data.load()
    if reason: print("PARTIAL 大戶資料失敗，這次不發大戶卡與大戶段：" + reason, file=sys.stderr)
    return data, sec
def drop_whale_section(text):
    """拿掉外部稿（通常以上一次草稿為底）裡的大戶段。要在 strip_hl 之前做，否則會留下孤兒分隔線；新的一段由 add_whale_section 放回。"""
    return _drop_section(text, re.escape(hl_whale_section.TITLE)) if hl_whale_section.TITLE in text else text
def add_whale_section(text, sec):
    """把大戶段放在【大戶】之後、【未平倉量】之前；sec 是空的或找不到位置就原文不變。"""
    try: return hl_whale_section.insert_hl_whale_section(text, sec)
    except ValueError as e:
        print("PARTIAL 大戶段沒有插入：", e, file=sys.stderr); return text
NOTE_POS = "（看金額：大戶多單減空單部位差）"
NOTE_ACC = "（看人數：大戶多空帳戶數差）"
NOTE_BN = "（大戶持倉看金額：保證金前 20%）"
def add_notes(text):
    """One-line plain-language note under each 大戶持倉/大戶帳戶 % line (diff = long% - short%) and the Binance line. Idempotent."""
    out = []; L = text.splitlines()
    for i, ln in enumerate(L):
        out.append(ln)
        nx = L[i + 1] if i + 1 < len(L) else ""
        note = NOTE_POS if ln.startswith("・大戶持倉：") else NOTE_ACC if ln.startswith("・大戶帳戶：") else NOTE_BN if (ln.startswith("・全部 ") and "大戶持倉" in ln) else None
        if note and not ("看金額" in nx or "看人數" in nx): out.append(note)
    return "\n".join(out)[:4900]
def add_longshort(text):
    """Insert 【多空比】 (ls_section.py, run as a script) right before 【未平倉量】 (i.e. after 【散戶 vs 大戶】).
    Any existing 【多空比】 block is replaced, so it appears once. On failure the text is returned unchanged.
    If omit_retail, drop the section (大戶百分比已在【大戶】，不再寫一份比值)."""
    if summary_opts().get("omit_retail"):
        return _drop_section(text, r"【多空比】")
    try:
        sec = subprocess.run([sys.executable, os.path.join(HERE, "ls_section.py")], cwd=HERE, capture_output=True, text=True, timeout=45).stdout.strip()
        if not sec.startswith("【多空比】"): return text
        t = re.sub(r"\n*" + re.escape(DIV) + r"\n【多空比】.*?(?=\n\n" + re.escape(DIV) + r"\n|\Z)", "", text, flags=re.S).rstrip()
        i = t.find("\n\n" + DIV + "\n【未平倉量】")
        if i < 0: return text
        return (t[:i] + "\n\n" + DIV + "\n" + sec + t[i:])[:4900]
    except Exception as e:
        print("longshort skipped:", e, file=sys.stderr); return text
RVW_KEYS = ("・全體帳戶：", "・OKX 全體", "・全體：", "・大戶持倉：", "・大戶帳戶：", "・巨鯨散戶差")
def add_rvw(text):
    """Rewrite the data bullets inside 【散戶 vs 大戶】 with every exchange in positioning2.db (ls_section.py --rvw, run as a script),
    same OI order as 【多空比】. Prose lines (散戶：/大戶：/解讀：) are kept. On any failure only empty labels are dropped (fill_whale)."""
    return fill_whale(_add_rvw(text))
def fill_whale(text):
    """【大戶】收尾：沒有數據的「・大戶持倉：」「・大戶帳戶：」空標籤整行拿掉；兩行都沒有就整段不發並記進 WHALE_EMPTY；定義只留仍有列出的交易所。"""
    m = re.search(r"\n\n" + re.escape(DIV) + r"\n【大戶】\n(.*?)(?=\n\n" + re.escape(DIV) + r"\n|\Z)", text, re.S)
    if not m: return text
    empty = ("・大戶持倉：", "・大戶帳戶："); src = m.group(1).split("\n")
    L = [ln for i, ln in enumerate(src) if ln.strip() not in empty and not (ln in (NOTE_POS, NOTE_ACC) and i and src[i - 1].strip() in empty)]
    data = "\n".join(ln for ln in L if ln.startswith(("・大戶持倉：", "・大戶帳戶：")))
    if not data:
        if [ln for ln in L if ln.strip() and not ln.startswith("・定義：")]: return text   # 外部稿的散文段落，不動
        WHALE_EMPTY[:] = ["大戶"]
        return text[:m.start()] + text[m.end():]
    std = summary_opts().get("omit_okx") and "・定義：Binance 保證金前 20%；Gate/Bitget 未公開。" in L
    if std:
        und = "/".join(n for n in ("Gate", "Bitget") if n + " " in data)
        L[L.index("・定義：Binance 保證金前 20%；Gate/Bitget 未公開。")] = "・定義：" + "；".join((["Binance 保證金前 20%"] if "Binance" in data else []) + ([und + " 未公開"] if und else [])) + "。"
    return text[:m.start(1)] + "\n".join(L) + text[m.end(1):]
def _add_rvw(text):
    try:
        out = subprocess.run([sys.executable, os.path.join(HERE, "ls_section.py"), "--rvw"], cwd=HERE, capture_output=True, text=True, timeout=45).stdout.strip()
        new = {}
        for ln in out.splitlines():
            keys = ("・大戶持倉：", "・大戶帳戶：") if summary_opts().get("omit_retail") else ("・全體帳戶：", "・大戶持倉：", "・大戶帳戶：", "・巨鯨散戶差：")
            for k in keys:
                if ln.startswith(k): new[k] = ln
        if not new: WHALE_EMPTY[:] = ["大戶"]; return text
        L = text.splitlines(); inblk = False; res = []
        for ln in L:
            if ln.startswith("【"): inblk = ln.startswith("【散戶 vs 大戶】") or ln.startswith("【大戶】")
            if inblk and ln.startswith(RVW_KEYS):
                if summary_opts().get("omit_retail") and ln.startswith(("・全體帳戶：", "・OKX 全體", "・全體：", "・巨鯨散戶差")):
                    continue
                k = "・全體帳戶：" if ln.startswith(("・全體帳戶：", "・OKX 全體", "・全體：")) else "・巨鯨散戶差：" if ln.startswith("・巨鯨散戶差") else ln[:6]
                if k in new:
                    m = re.search(r"（[^）]*）\s*$", ln) if k == "・巨鯨散戶差：" else None
                    res.append(new.pop(k) + (m.group(0) if m else "")); continue
            res.append(ln)
        return "\n".join(res)[:4900]
    except Exception as e:
        print("rvw skipped:", e, file=sys.stderr); return text
def main():
    a = argparse.ArgumentParser(); a.add_argument("--image"); a.add_argument("--json"); a.add_argument("--text"); a.add_argument("--dry-run", action="store_true"); a.add_argument("--kol-text", action="store_true", help="print /btckol text only"); a.add_argument("--kol-only", action="store_true", help="only analyst image + btc/kol_latest.json"); a.add_argument("--out-dir", help="with --kol-only --dry-run: local output folder"); a = a.parse_args()
    if a.kol_text: print(kol_text()); return   # print /btckol text only, no upload
    if a.kol_only and a.dry_run:   # local trial: render + text only, no upload
        now = datetime.now(); stamp = now.strftime("%Y%m%d_%H%M")
        publish_kol_dry(now, stamp, a.out_dir or os.path.join(HERE, "out/kol_dry")); return
    if a.kol_only:
        now = datetime.now(); stamp = now.strftime("%Y%m%d_%H%M")
        uploaded = publish_kol(now, stamp, require=True)
        if not uploaded:
            sys.exit("kol publish failed; previous kol_latest kept")
        try: prune_one("btc_kol_")
        except Exception as e: print("prune fail", e, file=sys.stderr)
        print("KOL_PUBLISHED", file=sys.stderr); return
    j = {}
    if a.json: j = json.load(open(a.json))
    if not a.image and not a.json:
        pr = subprocess.run([os.path.join(HERE, ".venv/bin/python"), os.path.join(HERE, "positioning_grid.py")], cwd=HERE, capture_output=True, text=True, timeout=600)
        out = pr.stdout
        if pr.stderr: print(pr.stderr.rstrip(), file=sys.stderr)   # 哪個來源、哪一格失敗只寫 stderr
        for line in out.splitlines():
            if line.startswith("POSGRID_JSON "): j = json.loads(line[13:])
            elif line.strip().endswith(".png"): a.image = line.strip()
        if not j or not a.image: sys.exit("positioning_grid.py failed")
    if not a.image:
        a.image = max(glob.glob(os.path.join(HERE, "out/positioning/btc_positioning_overview_*.png")), key=os.path.getmtime)
    mt = re.search(r"(\d{8})_(\d{4,6})", os.path.basename(a.image))
    when = datetime.strptime(mt.group(1) + mt.group(2)[:4], "%Y%m%d%H%M") if mt else datetime.now()
    if a.text: text = strip_tz(drop_whale_section(_drop_section(open(a.text).read().strip(), "【Ahr999】")))[:4900]   # 外部稿若仍帶這段（2026-12-29 起不發）或時區，拿掉；大戶段等下重新產生
    elif j: text = summary(j, when)
    else: sys.exit("need --text or --json (or run without args)")
    text = strip_price_source(apply_chainlink(text, j.get("btc") if j else None))
    text = add_notes(strip_hl(add_binance(add_fengge(add_consensus(add_longshort(add_rvw(add_range(add_structure(text)))))))))
    # 統一現價：標題（Chainlink 檢查後）的那一個數字與時間，傳給短線／中長期
    _pm = re.search(r"｜BTC ([\d,]+(?:\.\d+)?)", "\n".join(text.splitlines()[:3]))
    spot = None
    if PRICE.get("new"):
        try:
            spot = float(str(PRICE["new"]).replace(",", ""))
        except ValueError:
            spot = None
    if spot is None and _pm:
        spot = float(_pm.group(1).replace(",", ""))
    if spot is None: spot = ok_num(j.get("btc"), True)
    run_short_model(price=spot, when=when)
    lv = fetch_levels(spot, when=when, reuse=True)
    if lv: print("LEVELS", json.dumps({k: lv[k] for k in ("bias","targets","inv","nxt","forecast_invalid","support_pressure") if k in lv}, ensure_ascii=False), file=sys.stderr)
    text = align_levels(text, lv)
    fc = build_forecast(text, price=spot, when=when)
    if fc: fc = align_forecast(fc, lv)
    # 短線改版後不在預測文加「現價來源」，避免出現來源名字
    if fc:
        fc = strip_price_source(sync_forecast_header(fc, text))
    if fc: text = strip_model(text)
    whale, whale_sec = load_whale_data()
    text = add_whale_section(text, whale_sec)   # 要在 strip_hl 之後
    # 最後一層防護：dry-run 與正式發布同一條路。因此變空而移除的段落也記進內部狀態
    had, had_fc = summary_titles(text), [s for s in ("短線", "中期", "長期") if f"【{s}】" in (fc or "")]
    text, fc = strip_tz(clean_public(text)), strip_tz(clean_public(fc))
    now_t = summary_titles(text)
    FORECAST_STATUS["summary_removed"] = [s for s in SUMMARY_SECS if s not in now_t and (s in had or s in summary_gaps(j))]
    cut = [s for s in had_fc if f"【{s}】" not in fc]
    if "短線" in cut: FORECAST_STATUS["short"] = "missing"; _short_fail("輸出只有無效值，已移除")
    if {"中期", "長期"} & set(cut):   # 內部狀態把中長期當一個單位：缺一段就兩段都不發
        FORECAST_STATUS["midlong"] = "missing"; _midlong_fail("輸出只有無效值，已移除")
        fc = re.sub(r"\n*【(?:中期|長期)】.*?(?=\n\n【|\Z)", "", fc.rstrip(), flags=re.S) + "\n"
    if had_fc and not any(f"【{s}】" in fc for s in had_fc): fc = ""
    lead = strip_tz(clean_public(align_levels(lead_text(), lv)))
    stamp = when.strftime("%Y%m%d_%H%M")
    os.makedirs(os.path.join(HERE, "out/publish"), exist_ok=True)
    big = os.path.join(HERE, f"out/publish/btc_positioning_{stamp}.jpg"); pre = big[:-4] + "_preview.jpg"
    im = Image.open(a.image).convert("RGB")
    if im.width > 4000: im.thumbnail((4000, 4000))
    q = 90
    while True:
        im.save(big, "JPEG", quality=q, optimize=True)
        if os.path.getsize(big) < 9.5e6 or q < 50: break
        q -= 5
    p = im.copy(); p.thumbnail((1024, 1024)); q = 85
    while True:
        p.save(pre, "JPEG", quality=q, optimize=True)
        if os.path.getsize(pre) < 0.95e6 or q < 40: break
        q -= 10
    print("built", big, os.path.getsize(big), pre, os.path.getsize(pre), file=sys.stderr)
    # Always overwrite send files (Daniel batch 2026-10-30) — even on --dry-run so trials can inspect
    with open(FORECAST_FILE, "w") as fh: fh.write(fc)
    with open(SUMMARY_SEND, "w") as fh: fh.write(text)
    with open(LEAD_SEND, "w") as fh: fh.write(lead)
    alert_partial(write_forecast_status(stamp, a.dry_run, fc), a.dry_run)
    fparts = write_forecast_parts(fc)
    merged = merge_summary(fc, text) != text
    print(text)
    report_short_status(stamp, a.dry_run)
    print("FORECAST_FILE", FORECAST_FILE, len(fc), "parts", [len(x) for x in fparts], "merged_into_summary", merged, file=sys.stderr)
    print("SEND_FILES", SUMMARY_SEND, LEAD_SEND, FORECAST_FILE, file=sys.stderr)
    pub = os.path.join(HERE, "out/publish")
    cards = make_cards(stamp, pub, whale=whale)
    made = cards   # 本機產生的卡片；下面上傳後 image 會換成網址
    if a.dry_run:
        write_cards_dry(cards, pub)
        if NEW_CARDS:
            trial = {}; attach_cards(trial, cards); write_cards_verify(made, trial, stamp, True, pub)
        return
    n1 = "btc/" + os.path.basename(big); n2 = "btc/" + os.path.basename(pre)
    u1 = pinned(gh_put(n1, open(big, "rb").read(), "btc chart " + stamp), n1)
    u2 = pinned(gh_put(n2, open(pre, "rb").read(), "btc preview " + stamp), n2)
    d = {"date": when.strftime("%Y-%m-%d %H:%M"), "summary_text": merge_summary(fc, text), "forecast_text": fc, "forecast_parts": fparts, "forecast_merged": merged, "change_text": change_text(), "lead_text": lead, "image_url": u1, "preview_url": u2, "price_source": PRICE.get("source", "")}
    cards = upload_cards(cards, stamp)
    attach_cards(d, cards)   # 大戶卡以外都上傳成功才寫 cards／carousel，否則 Worker 退回 image_url
    publish_kol(when, stamp)
    gh_put("btc/latest.json", json.dumps(d, ensure_ascii=False, indent=1).encode(), "btc latest " + stamp)
    if NEW_CARDS: write_cards_verify(made, d, stamp, False, pub)
    print("PUBLISHED", u1, u2, "GHR", GHR, file=sys.stderr)
    try: prune(cards)
    except Exception as e: print("prune fail", e, file=sys.stderr)
if __name__ == "__main__": main()
