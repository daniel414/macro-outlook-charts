#!/usr/bin/env python3
"""btc-3 前置檢查：沒有新的 BTC 相關貼文就安靜結束。

步驟（routine）：
  1) python3 kol/precheck_new_posts.py plan
       列出每個帳號的 id 與 since_id，照 kol/README.md 的參數用 X 工具抓，結果存成 kol/fetch_results/pre_<username>.txt
  2) python3 kol/precheck_new_posts.py scan --dir kol/fetch_results --prefix pre_
       不改任何正式檔。輸出第一行：
         NO_NEW            沒有新貼文，或新貼文都明顯與 BTC 無關 -> 直接結束，不 ingest、不重畫、不發布、不回報
         NEED_JUDGEMENT n  有 n 個帳號出現可能與 BTC 相關的新貼文；接著輸出精簡包 JSON（只含這些帳號的新貼文，
                           以及該帳號在 latest_view.json 的 stance、stance_note、price_levels、latest_post）
         FETCH_INCOMPLETE  有帳號沒抓到結果檔或結果無法解析 -> 照舊流程處理，不可當成 NO_NEW
  3) 判讀完、發布成功後：python3 kol/precheck_new_posts.py commit --dir ... --prefix pre_
       等同 ingest.py：把新貼文寫進 raw/posts.jsonl 並更新 since_id。NO_NEW 但有新的非 BTC 貼文時也要 commit，避免下次重抓。
       scan 結果裡的 nonbtc_new 列出這類貼文數。
判斷原則：只把「明顯無關」的貼文排除（純表情／純提及／純網址、或只談個股且沒提到 BTC）；其餘一律交給判讀，寧可多判不漏判。
"""
import argparse, json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ACC = os.path.join(HERE, "kol_accounts.json")
VIEW = os.path.join(HERE, "latest_view.json")

BTC = re.compile(r"(?i)(\bbtc\b|bitcoin|比特幣|比特币|大餅|大饼|\$btc|sats\b|satoshi|減半|减半|鏈上|链上|mvrv|nupl)")
STOCK = re.compile(r"(?i)(\bnvda|nvidia|英偉達|英伟达|輝達|\baapl\b|蘋果|apple|\btsla\b|特斯拉|tesla|\bmstr\b|hype\b|nasdaq|納指|s&p|spx|美股|股票|個股|个股|fed\b|fomc.*股|ai\b)")
NOISE = re.compile(r"(@\w{1,15}|https?://\S+|\s+)")

def accounts():
    acc = json.load(open(ACC)); out = []
    for a in acc:
        out.append((a["username"], a, a["username"]))
        for al in a.get("aliases") or []:
            if isinstance(al, dict) and al.get("id"):
                out.append((al["username"], al, a["username"]))
    return out

def parse(path):
    t = open(path, encoding="utf-8").read()
    m = re.search(r"^(\{.*\})$", t, re.M)
    if not m:
        try: return json.loads(t)
        except Exception: return None
    return json.loads(m.group(1))

def classify(p):
    text = ((p.get("note_tweet") or {}).get("text")) or p.get("text") or ""
    core = NOISE.sub("", text)
    if BTC.search(text): return "btc"
    if len(core) <= 3: return "noise"            # 純表情、純提及、純網址
    if STOCK.search(text): return "nonbtc"
    if p.get("attachments", {}).get("media_keys"): return "maybe"   # 有圖，標的不明
    return "maybe"

def plan():
    for u, a, owner in accounts():
        print(json.dumps({"username": u, "id": a.get("id"), "since_id": a.get("since_id"), "owner": owner}, ensure_ascii=False))

def gather(d, prefix):
    res = {}; missing = []
    for u, a, owner in accounts():
        cands = [os.path.join(d, f"{prefix}{u}.txt"), os.path.join(d, f"{prefix}{u}.json")]
        f = next((c for c in cands if os.path.exists(c)), None)
        if not f:
            missing.append(u); continue
        j = parse(f)
        if j is None or (j.get("errors") and not j.get("data") and j.get("meta", {}).get("result_count") is None):
            missing.append(u); continue
        since = a.get("since_id")
        posts = [p for p in (j.get("data") or []) if not since or int(p["id"]) > int(since)]
        res[u] = {"owner": owner, "posts": posts, "newest_id": (j.get("meta") or {}).get("newest_id")}
    return res, missing

def scan(d, prefix, out_path=None):
    res, missing = gather(d, prefix)
    if missing:
        print("FETCH_INCOMPLETE " + ",".join(missing)); return 2
    view = json.load(open(VIEW)); V = {a["handle"]: a for a in view["accounts"]}
    pack = {}; nonbtc = 0; total_new = 0
    for u, r in res.items():
        total_new += len(r["posts"])
        keep = []
        for p in r["posts"]:
            c = classify(p)
            if c in ("btc", "maybe"):
                keep.append({"id": p["id"], "created_at": p.get("created_at"), "hint": c,
                             "is_reply": any(x.get("type") == "replied_to" for x in p.get("referenced_tweets") or []),
                             "text": (((p.get("note_tweet") or {}).get("text")) or p.get("text") or "")[:1200]})
            else:
                nonbtc += 1
        if keep:
            o = r["owner"]; v = V.get(o, {})
            e = pack.setdefault(o, {"handle": o, "stance": v.get("stance"), "stance_note": v.get("stance_note"),
                                    "price_levels": v.get("price_levels"), "latest_post": v.get("latest_post"),
                                    "in_latest_view": o in V, "new_posts": []})
            e["new_posts"].extend(keep)
    summary = {"total_new_posts": total_new, "nonbtc_or_noise_posts": nonbtc, "accounts_to_judge": sorted(pack),
               "unchanged_accounts_keep_previous": sorted(set(a["username"] for a in json.load(open(ACC))) - set(pack))}
    if not pack:
        print("NO_NEW"); print(json.dumps(summary, ensure_ascii=False)); return 0
    print(f"NEED_JUDGEMENT {len(pack)}")
    body = json.dumps({"summary": summary, "accounts": list(pack.values())}, ensure_ascii=False, indent=1)
    if out_path: open(out_path, "w").write(body)
    print(body); return 0

def commit(d, prefix):
    import subprocess
    args = []
    for u, a, owner in accounts():
        for ext in (".txt", ".json"):
            f = os.path.join(d, f"{prefix}{u}{ext}")
            if os.path.exists(f): args += [u, f]; break
    r = subprocess.run([sys.executable, os.path.join(HERE, "ingest.py")] + args, cwd=HERE, capture_output=True, text=True)
    print(r.stdout.strip()); return r.returncode

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["plan", "scan", "commit"])
    ap.add_argument("--dir", default=os.path.join(HERE, "fetch_results")); ap.add_argument("--prefix", default="pre_"); ap.add_argument("--out")
    a = ap.parse_args()
    if a.cmd == "plan": plan()
    elif a.cmd == "scan": sys.exit(scan(a.dir, a.prefix, a.out))
    else: sys.exit(commit(a.dir, a.prefix))
