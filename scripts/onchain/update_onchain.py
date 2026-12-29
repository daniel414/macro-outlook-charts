#!/usr/bin/env python3
"""LINE /btccheckonchain 正式入口（2026-11-17 起改用自有圖：onchain_six）。
資料只讀自家網站鏈上頁的公開免費資料檔，不再抓外部圖表 CDN；舊版（外部圖表＋訊號回測段）備份於
data/backups/onchain_launch_20261117/golive_1128/update_onchain.py。
產出：onchain_text.txt、onchain_summary.png（兩排總覽）、charts/（單張圖）、onchain_state.json（midlong 讀）、
<ROOT>/out/onchain_alert_state.json（內部通知用，不推播 LINE），並發布 btc/onchain_latest.json + jpg 到媒體 repo（保留最近 60 份）。
另有 charts/cards/ 的 9 張卡片，發布時寫進 onchain_latest.json 的 cards；卡片失敗不擋發布。
本次卡片的中繼資料另存 charts/cards/cards.json（dry-run 也寫），給 packs/runner.py 驗證。
不 import publish_btc.py / short_model.py / midlong_model.py。
用法：update_onchain.py [--dry-run]"""
import argparse, base64, json, os, re, shutil, sys, time
from datetime import datetime
import requests
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
KEEP = 60
GHR = "daniel414/macro-outlook-charts"
try:
    m = re.search(r'GHR="([^"]+)"', open("/workspace/big-players/line_push.py").read()); GHR = m.group(1) if m else GHR
except Exception: pass
GHR = os.environ.get("GHR_OVERRIDE") or GHR
API = f"https://api.github.com/repos/{GHR}/contents/"
def H():
    t = os.environ.get("MEDIA_REPO_TOKEN") or os.environ["GH_CHARTS_TOKEN"]
    return {"Authorization": "Bearer " + t, "Accept": "application/vnd.github+json"}

def _api_err(kind, r):
    # 只留狀態與短訊息，避免把回應裡可能出現的敏感內容整段印出
    try:
        msg = r.json().get("message") or ""
    except Exception:
        msg = (r.text or "").strip().splitlines()[0] if r.text else ""
    msg = "".join(ch for ch in msg[:180] if ch.isprintable())
    return f"{kind} {r.status_code}" + (f": {msg}" if msg else "")

def gh_put(path, data, msg):
    g = requests.get(API + path, headers=H(), timeout=60)
    body = {"message": msg, "content": base64.b64encode(data).decode(), "branch": "main"}
    if g.status_code == 200: body["sha"] = g.json()["sha"]
    elif g.status_code != 404: raise Exception(_api_err("gh get", g))
    r = None
    for _ in range(3):
        r = requests.put(API + path, headers=H(), json=body, timeout=120)
        if r.status_code in (200, 201): return r.json()["commit"]["sha"]
        time.sleep(3)
    raise Exception(_api_err("gh put", r))
def pinned(sha, path):
    # 私有 repo：用 Contents API 驗證，寫入 raw sha 網址（Worker 會改寫成簽名 /img/ 網址）。
    raw = f"https://raw.githubusercontent.com/{GHR}/{sha}/{path}"
    for _ in range(3):
        try:
            r = requests.get(API + path, params={"ref": sha}, headers=H(), timeout=60)
            if r.status_code == 200 and r.json().get("type") == "file" and r.json().get("size", 0) > 0: return raw
            print("pinned check", path, r.status_code, file=sys.stderr)
        except Exception as e: print("pinned check err", path, e, file=sys.stderr)
        time.sleep(3)
    print("WARN pinned: could not verify " + path + ", using raw URL anyway", file=sys.stderr)
    return raw
CARD_PRE = "btc_onchain_card_"
CARD_RE = re.compile(r"^btc_onchain_card_\d\d_[a-z][a-z0-9_]*_(\d{8}_\d{4})(_preview)?\.jpg$")
CARD_COUNT, CARD_BUDGET = 9, 300   # 超過這個秒數就不再上傳下一張，避免拖到備援的 900 秒逾時
CARD_KEYS = ("id", "order", "title", "headline", "subtitle", "data_date", "link_url", "link_anchor_planned")
CARDS_META = os.path.join(HERE, "charts", "cards", "cards.json")

def write_cards_meta(cards, mode):
    """把本次卡片的中繼資料寫到 CARDS_META。run_id 讓 runner 分辨是不是這次執行寫的；寫不進去只警告，不擋發布。"""
    try:
        keep = CARD_KEYS + ("image_url", "preview_url")
        j = {"run_id": os.environ.get("BTC_PUBLISH_RUN_ID"), "mode": mode, "generated": datetime.now().isoformat(timespec="seconds"),
             "cards": [{k: c[k] for k in keep if k in c} for c in cards]}
        os.makedirs(os.path.dirname(CARDS_META), exist_ok=True); tmp = CARDS_META + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f: json.dump(j, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CARDS_META)
    except Exception as e: print(f"WARN 卡片中繼資料寫入失敗：{type(e).__name__}: {e}", file=sys.stderr)

def publish_cards(cards, stamp, outdir):
    """9 張卡片轉 JPEG 並上傳，回傳 onchain_latest.json 的 cards；任何問題都回傳空清單，不擋發布。"""
    if len(cards) != CARD_COUNT:
        print(f"WARN 卡片只有 {len(cards)} 張，本次不發布卡片", file=sys.stderr); return []
    try:
        from PIL import Image
        files = []
        for c in sorted(cards, key=lambda c: c["order"]):   # 先全部轉檔再上傳
            big = os.path.join(outdir, f"{CARD_PRE}{c['order']:02d}_{c['id']}_{stamp}.jpg"); small = big[:-4] + "_preview.jpg"
            im = Image.open(c["path"]).convert("RGB"); im.save(big, "JPEG", quality=90, optimize=True)
            im.thumbnail((1024, 1024)); im.save(small, "JPEG", quality=85, optimize=True)
            if os.path.getsize(big) > 10_000_000 or os.path.getsize(small) > 1_000_000: raise ValueError("圖檔超過 LINE 大小上限：" + c["id"])
            files.append((c, big, small))
        t0 = time.monotonic(); out = []
        def up(f):
            if time.monotonic() - t0 > CARD_BUDGET: raise TimeoutError("卡片上傳逾時")
            path = "btc/onchain_cards/" + os.path.basename(f)
            with open(f, "rb") as fh: data = fh.read()
            return pinned(gh_put(path, data, "btc onchain card " + os.path.basename(f)), path)
        for c, big, small in files:
            out.append({**{k: c[k] for k in CARD_KEYS}, "image_url": up(big), "preview_url": up(small)})
        return out
    except Exception as e:
        print(f"WARN 卡片發布失敗，本次不附卡片：{type(e).__name__}: {e}", file=sys.stderr); return []

def prune_cards():
    """只清卡片檔：依 stamp 分組，保留最近 KEEP 個 stamp。"""
    r = requests.get(API + "btc/onchain_cards", headers=H(), timeout=60)
    if r.status_code != 200: return
    imgs = [(m.group(1), f) for f in r.json() if (m := CARD_RE.match(f["name"]))]
    old = set(sorted({s for s, _ in imgs})[:-KEEP])
    for s, f in imgs:
        if s in old:
            requests.delete(API + f["path"], headers=H(), json={"message": "prune " + f["name"], "sha": f["sha"], "branch": "main"}, timeout=60)

def prune(pre="btc_onchain_"):
    r = requests.get(API + "btc", headers=H(), timeout=60)
    if r.status_code != 200: return
    imgs = [f for f in r.json() if f["name"].startswith(pre) and not f["name"].startswith(CARD_PRE) and f["name"].endswith(".jpg")]
    stamps = sorted({re.sub(r"(_preview)?\.jpg$", "", f["name"]) for f in imgs}); old = set(stamps[:-KEEP])
    for f in imgs:
        if re.sub(r"(_preview)?\.jpg$", "", f["name"]) in old:
            requests.delete(API + f["path"], headers=H(), json={"message": "prune " + f["name"], "sha": f["sha"], "branch": "main"}, timeout=60)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); a = ap.parse_args()
    import onchain_six as O
    R = O.produce(os.path.join(HERE, "charts")); T = R["T"]
    if R["errs"]:
        print(T); sys.exit("self-check FAIL, not writing/publishing: " + "; ".join(R["errs"]))
    open(os.path.join(HERE, "onchain_text.txt"), "w").write(T)
    png = os.path.join(HERE, "onchain_summary.png"); shutil.copyfile(R["overview"], png)
    json.dump(R["state"], open(os.path.join(HERE, "onchain_state.json"), "w"), ensure_ascii=False, indent=1, default=str)
    od = os.path.join(O.ROOT, "out"); os.makedirs(od, exist_ok=True)
    json.dump(R["alert"], open(os.path.join(od, "onchain_alert_state.json"), "w"), ensure_ascii=False, indent=1)
    print(T); print("fresh:", R["fresh"], "data date:", R["state"]["data_date"], "alert cross:", R["alert"]["crossed"], file=sys.stderr)
    if a.dry_run: write_cards_meta(R["cards"], "dry-run"); return
    from PIL import Image
    now = R["now"]; stamp = now.strftime("%Y%m%d_%H%M"); pd_ = os.path.join(HERE, "publish"); os.makedirs(pd_, exist_ok=True)
    im = Image.open(png).convert("RGB"); jb = os.path.join(pd_, f"btc_onchain_{stamp}.jpg"); im.save(jb, "JPEG", quality=92, optimize=True)
    q = im.copy(); q.thumbnail((1024, 1024)); jp = jb[:-4] + "_preview.jpg"; q.save(jp, "JPEG", quality=85, optimize=True)
    assert os.path.getsize(jb) <= 10_000_000 and os.path.getsize(jp) <= 1_000_000, "LINE image size limit"
    m1, m2 = "btc/" + os.path.basename(jb), "btc/" + os.path.basename(jp)
    j = {"date": now.strftime("%Y-%m-%d %H:%M"), "data_date": R["state"]["data_date"], "fresh": R["fresh"], "text": T,
         "image_url": pinned(gh_put(m1, open(jb, "rb").read(), "btc onchain " + stamp), m1),
         "preview_url": pinned(gh_put(m2, open(jp, "rb").read(), "btc onchain preview " + stamp), m2)}
    j["levels"] = {k: R["state"][k] for k in ("data_date", "cycle", "sth", "tmm", "realized", "lth", "bb_overheated", "bb_heated", "bb_cool", "bb_over",
                                               "cycle_low", "cycle_low_date", "ath", "ath_date", "stood_sth", "stood_sth_date", "sth_bbz")}
    j["watch"] = R["watch"]
    cards = publish_cards(R["cards"], stamp, pd_)
    if cards: j["cards"], j["cards_data_date"] = cards, R["state"]["data_date"]
    sha = gh_put("btc/onchain_latest.json", json.dumps(j, ensure_ascii=False, indent=1).encode(), "btc onchain latest " + stamp)
    write_cards_meta(cards, "publish")   # 記的是實際發布出去的卡片，卡片沒發成就是空清單
    try:
        import watch_notify
        watch_notify.after_publish(j, sha)
    except Exception as e:
        print("onchain watch：發布後檢查失敗：" + type(e).__name__, file=sys.stderr)
    try: prune_cards()
    except Exception as e: print("WARN 清理舊卡片失敗：" + type(e).__name__, file=sys.stderr)
    prune(); print("published", sha, j["image_url"], file=sys.stderr)
if __name__ == "__main__": main()
