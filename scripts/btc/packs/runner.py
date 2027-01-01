#!/usr/bin/env python3
"""/btc、鏈上、晨報 BTC 段的固定流程 runner（省額度改造 2026-12-14）。
把機械步驟包起來，routine 只做三件事：prepare -> 讀資料包與 prompt 寫文字 -> publish。

  runner.py prepare btc|onchain|btc2 [--scratch DIR]
      selfheal、boot-check、抓資料／跑模型、產生草稿、檢查，寫出一個資料包 DIR/pack_<job>.json 與 DIR/pack_<job>.txt。
      --scratch：所有輸出寫到 DIR，short_model 狀態用 DIR 內的副本（--state-dir），不動正式 state、不發布。
  runner.py publish btc|onchain|btc2 [--scratch DIR] [--text FILE]
      發布與驗證（scratch 時只做 dry-run／寫到 DIR）。
  runner.py alerts      等同 sched/mech_jobs.py check：沒有異常只印 NO_ALERT。
不 import publish_btc.py、short_model.py、midlong_model.py，一律以腳本執行。不推 LINE。
"""
import argparse, json, os, re, shutil, subprocess, sys, time, uuid, datetime as dt
ROOT = "/workspace/btc-sentiment"
PY_ = os.path.join(ROOT, ".venv/bin/python")
MR = "/home/box/shared/morning-report/btc.md"
os.environ["TZ"] = "Asia/Taipei"; time.tzset()
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hl_whale_section import mask_hl_whale_section   # 只用標準函式庫，不連網
import btc_cards_switch   # 同上

def sh(cmd, timeout=900, cwd=ROOT, env=None):
    e = dict(os.environ); e.update(env or {})
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=e)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"

def rd(p):
    try: return open(p, encoding="utf-8").read()
    except Exception: return ""

def jl(p):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return None

def workdir(job, scratch):
    d = scratch or os.path.join(ROOT, "out/packs", job)
    os.makedirs(d, exist_ok=True); return d

def common_checks():
    out = {}
    rc, so, se = sh(["bash", os.path.join(ROOT, "selfheal.sh")], timeout=300)
    out["selfheal"] = [l for l in (so + se).splitlines() if l.startswith(("SELFHEAL", "WARN"))][:6]
    bc = "/home/box/shared/boot-check/boot_check.sh"
    if os.path.exists(bc):
        rc, so, se = sh(["bash", bc], timeout=600, cwd="/home/box/shared/boot-check")
        out["boot_check"] = [l for l in (so + se).splitlines() if "boot-check" in l or l.startswith("WARN")][:6]
    rc, so, se = sh([PY_, os.path.join(ROOT, "sched/mech_jobs.py"), "check"])
    out["mech_alerts"] = so.strip().splitlines()[:8]
    bp = os.path.join(ROOT, "state/range_breakout_pending.json")
    out["range_breakout_pending"] = jl(bp)
    return out

BANNED = ["OKX", "CryptoQuant", "CQ", "Hyperliquid", "已移除", "現價來源", "台北時間", "數天", "數週", "鋒哥", "街哥"]

# /btc 公開文字不寫任何時區（2026-12-29 起）。與 publish_btc.py 的同名常數相同，改一邊要一起改（這裡不能 import 它）
TZ_LABEL = (r"(?:(?<![A-Za-z])(?:UTC|GMT)(?![A-Za-z])(?:[ \t]?[+\-−–＋－][ \t]?\d{1,2}(?::?\d{2})?(?![\d/])|\d{1,2}(?![\d:/]))?"
            r"|(?<![A-Za-z])(?:Asia|America|Europe|Etc)/[A-Za-z_]+"
            r"|(?:[台臺][北灣]|香港|北京|上海|新加坡|東京|日本|韓國|首爾|倫敦|紐約|美[東西中]|美國(?:[東西中]部)?|[東西]部|歐洲|格林威治|世界協調|協調世界|國際標準)(?:標準|夏令|夏季|冬令)?時間"
            r"|東八區|(?<![A-Za-z])(?:Taipei|Taiwan|Hong Kong|Beijing|New York|Eastern|Pacific) (?:Standard |Daylight )?Time(?![A-Za-z])"
            r"|(?<![A-Za-z@])(?-i:EST|EDT|PST|PDT|CST|HKT|JST|KST|SGT|BST|CET|CEST)(?![A-Za-z])"
            r"|(?<=\d:\d\d)[ \t]?\+\d{2}:?\d{2}(?!\d))")

def tz_hits(t):
    """文字裡的時區標示（含「時區」二字），去重後列出。"""
    return sorted({m.group(0).strip() for m in re.finditer(TZ_LABEL + "|時區", t, re.I)})

def text_checks(t, btc=False, kind=""):
    """kind="summary"（/btc 摘要）：【Hyperliquid 大戶 BTC 淨部位】段的「Hyperliquid 大戶」不算禁用字，其他 Hyperliquid 照算。
    btc=True（/btc 與晨報 BTC 段）：另外列出時區標示，(UTC+8) 也照一般括號註記列出。onchain 用預設值，結果不變。"""
    res = {"banned_hits": [b for b in BANNED if b in mask_hl_whale_section(t, kind)]}
    if btc: res["timezone_hits"] = tz_hits(t)
    body = "\n".join(l for l in t.splitlines() if "UTC+8" not in l or True)
    nums = re.findall(r"\d[\d,]*(?:\.\d+)?", t)
    seen = {}; dups = []
    for n in nums:
        k = n.replace(",", "")
        if len(k.replace(".", "")) >= 3:
            seen[k] = seen.get(k, 0) + 1
    dups = sorted(k for k, v in seen.items() if v > 1)
    res["numbers_appearing_more_than_once"] = dups[:20]
    res["bracket_notes"] = re.findall(r"[（(\[][^）)\]]{1,30}[）)\]]", t if btc else t.replace("(UTC+8)", ""))[:10]
    res["chars"] = len(t)
    return res

def prev_published():
    """上一版 /btc：優先 out/repo_state 或 out/remote_latest_*.json（只讀本機副本，不再抓）。"""
    cands = [os.path.join(ROOT, "out/repo_state/btc_latest.json")] + sorted(
        [os.path.join(ROOT, "out", f) for f in os.listdir(os.path.join(ROOT, "out")) if f.startswith("remote_latest_")], reverse=True)
    for c in cands:
        j = jl(c)
        if j and "summary_text" in j: return {"file": os.path.basename(c), "date": j.get("date"), "source": j.get("source"), "summary_text": j.get("summary_text"), "forecast_text": j.get("forecast_text")}
    return None

def snapshot_state(d):
    src = os.path.join(ROOT, "state/short_model")
    dst = os.path.join(d, "short_state")
    if not os.path.isdir(dst):
        shutil.copytree(src, dst)
    return dst

def prepare_btc(d, scratch):
    pk = {"job": "btc", "generated": dt.datetime.now().strftime("%m/%d %H:%M (UTC+8)"), "scratch": bool(scratch)}
    pk["checks_before"] = common_checks()
    st = snapshot_state(d) if scratch else None
    env = {}
    pub_dir = os.path.join(ROOT, "out/publish")
    rc, so, se = sh([PY_, "publish_btc.py", "--dry-run"], timeout=900)
    pk["draft_rc"] = rc
    pk["draft_summary"] = rd(os.path.join(pub_dir, "summary_send.txt"))
    pk["draft_forecast"] = rd(os.path.join(pub_dir, "forecast_send.txt"))
    open(os.path.join(d, "draft_summary.txt"), "w").write(pk["draft_summary"])
    pk["draft_log"] = [l for l in se.splitlines() if l.startswith(("LEVELS", "MIDLONG", "SHORT", "WARN", "PARTIAL", "PRICE_SOURCE"))][:8]
    m = re.search(r"LEVELS (\{.*\})", se); pk["levels"] = json.loads(m.group(1)) if m else None
    if scratch:
        # dry-run 會更新 short_model 正式狀態的 updated_at；scratch 模式跑完立即還原
        pass
    pk["previous_published"] = prev_published()
    sm = jl(os.path.join(ROOT, "short_model.json"))
    pk["short_model_state"] = jl(os.path.join(st or os.path.join(ROOT, "state/short_model"), "short_model_state.json"))
    pk["onchain_state"] = jl(os.path.join(ROOT, "onchain/onchain_state.json"))
    pk["checks_draft"] = {"summary": text_checks(pk["draft_summary"], btc=True, kind="summary"), "forecast": text_checks(pk["draft_forecast"], btc=True)}
    return pk

CARDS_DIR = os.path.join(ROOT, "onchain/charts/cards")

def onchain_targets(cards=True):
    """鏈上 dry-run 會改寫的檔：onchain/ 與 charts/ 頂層檔；cards=True 再加上 charts/cards/ 裡的卡片與中繼資料。"""
    out = []
    for d in (os.path.join(ROOT, "onchain"), os.path.join(ROOT, "onchain/charts")) + ((CARDS_DIR,) if cards else ()):
        if os.path.isdir(d): out += [os.path.join(d, f) for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))]
    return out

def restore_files(saved, cards=True):
    """scratch 跑完還原 saved 的檔；cards=True 時，charts/cards/ 裡這次才產生的卡片與中繼資料一併移除，不和還原的舊卡混在一起。"""
    for t, (b, mt) in saved.items():
        open(t, "wb").write(b); os.utime(t, (mt, mt))
    if cards and os.path.isdir(CARDS_DIR):
        for f in os.listdir(CARDS_DIR):
            p = os.path.join(CARDS_DIR, f)
            if p not in saved and re.fullmatch(r"card_\d\d_[a-z][a-z0-9_]*\.png|cards\.json", f): os.remove(p)

def prepare_onchain(d, scratch):
    pk = {"job": "onchain", "generated": dt.datetime.now().strftime("%m/%d %H:%M (UTC+8)"), "scratch": bool(scratch)}
    pk["checks_before"] = common_checks()
    before_txt = rd(os.path.join(ROOT, "onchain/onchain_text.txt"))
    # dry-run 不發布，但會改寫 onchain_text/state/alert/圖檔；scratch 模式先整批備份，跑完還原
    saved = {}
    targets = onchain_targets() + [os.path.join(ROOT, "out/onchain_alert_state.json")]
    if scratch:
        for t in targets:
            if os.path.exists(t): saved[t] = (open(t, "rb").read(), os.stat(t).st_mtime)
    try:
        if not scratch:
            rc0, so0, se0 = sh([PY_, "onchain/sync_site_data.py"], timeout=300)
            pk["sync_site_data_rc"] = rc0
        rc, so, se = sh([PY_, "onchain/update_onchain.py", "--dry-run"], timeout=900)
        pk["draft_text"] = rd(os.path.join(ROOT, "onchain/onchain_text.txt")); pk["state"] = jl(os.path.join(ROOT, "onchain/onchain_state.json"))
        pk["alert_state"] = jl(os.path.join(ROOT, "out/onchain_alert_state.json"))
    finally:
        if scratch: restore_files(saved)
    pk["draft_rc"] = rc
    pk["draft_log"] = [l for l in se.splitlines() if l.strip()][-6:]
    pk["previous_text"] = before_txt
    pk["checks_draft"] = text_checks(pk["draft_text"] or "")
    return pk

def prepare_btc2(d, scratch):
    pk = {"job": "btc2", "generated": dt.datetime.now().strftime("%m/%d %H:%M (UTC+8)"), "scratch": bool(scratch)}
    pk["checks_before"] = common_checks()
    out = os.path.join(d, "short_out"); os.makedirs(out, exist_ok=True)
    st = snapshot_state(d) if scratch else os.path.join(ROOT, "state/short_model")
    before = jl(os.path.join(st, "short_model_state.json"))
    pk["main_range_before"] = (before or {}).get("main_range", {}) and {k: before["main_range"].get(k) for k in ("low", "high")}
    rc, so, se = sh([PY_, "short_model.py", "--out", out, "--state-dir", st], timeout=600)
    pk["short_model_rc"] = rc; pk["short_model_log"] = (so + se).strip().splitlines()[-6:]
    after = jl(os.path.join(st, "short_model_state.json"))
    pk["main_range_after"] = (after or {}).get("main_range", {}) and {k: after["main_range"].get(k) for k in ("low", "high")}
    for f in ("report_slim.txt", "report_btc.txt", "btc_short.txt", "forecast_short.txt", "levels.json", "short_model.json"):
        p = os.path.join(out, f)
        # out 目錄每天重複使用：模型這次失敗時裡面是舊檔，不放進資料包
        pk[f] = None if rc != 0 else jl(p) if f.endswith(".json") else rd(p)
    rc2, so2, se2 = sh([PY_, "scripts/midlong_model.py", "--forecast"], timeout=600)
    pk["midlong_rc"] = rc2; pk["midlong_forecast"] = so2.strip()
    rc3, so3, se3 = sh([PY_, "publish_btc.py", "--dry-run"], timeout=900)
    pk["btc_summary_draft"] = rd(os.path.join(ROOT, "out/publish/summary_send.txt"))
    pk["btc_forecast_draft"] = rd(os.path.join(ROOT, "out/publish/forecast_send.txt"))
    drafts = {"report_slim": pk["report_slim.txt"], "report_btc": pk["report_btc.txt"], "midlong": pk["midlong_forecast"],
              "summary": pk["btc_summary_draft"], "forecast": pk["btc_forecast_draft"]}
    pk["checks_draft"] = {k: text_checks(v, btc=True, kind=k) for k, v in drafts.items() if v}
    pk["previous_btc_md"] = rd(MR)
    pk["onchain_state"] = jl(os.path.join(ROOT, "onchain/onchain_state.json"))
    return pk

def to_txt(pk):
    L = [f"# pack {pk['job']}  generated {pk['generated']}  scratch={pk['scratch']}"]
    def sec(title, val):
        if val in (None, "", [], {}): return
        L.append(f"\n===== {title} =====")
        L.append(val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, indent=1))
    for k, v in pk.items():
        if k in ("job", "generated", "scratch"): continue
        sec(k, v)
    return "\n".join(L) + "\n"

BREAKOUT_PENDING = os.path.join(ROOT, "state/range_breakout_pending.json")

def breakout_line():
    """盤整突破事件 -> 發布文字裡的一行；沒有事件回 ""。"""
    ev = jl(BREAKOUT_PENDING)
    if not ev or ev.get("event", "none") == "none": return ""
    lo, hi = ev.get("lo"), ev.get("hi")
    rng = f"{lo:,.0f}～{hi:,.0f}" if lo and hi else ""
    d = ev.get("date", ""); md = f"{d[5:7]}/{d[8:10]}" if len(d) == 10 else d
    e = ev["event"]
    if e == "breakout_up": return f"・盤整區 {rng} 在 {md} 日線收盤向上突破，連續收盤站穩才算有效，短線常有假突破"
    if e == "breakout_down": return f"・盤整區 {rng} 在 {md} 日線收盤向下跌破，連續收盤站穩才算有效，短線常有假突破"
    if e == "back_inside": return f"・盤整區 {rng} 突破後在 {md} 日線收盤又回到區間內，先前的突破可能是假突破"
    return ""

SUMMARY_SECS = ("大戶", "未平倉量", "資金費率")
BAD_VALUE = re.compile(r"(?<![A-Za-z0-9_@.#/])(?:nan|NaN|NAN|NaT|inf|(?:None|Infinity|null)(?! (?!BTC|USD)[A-Za-z]))(?:[BKMT]|%)?(?![A-Za-z0-9_])")

def verify_btc(text_summary, text_fc, gone=(), gone_summary=()):
    """gone：本次內部狀態確認為模型失敗而移除的預測段落（removed_sections），缺了不算錯，還在反而是錯。
    gone_summary：本次內部狀態記錄為沒有任何有效數據而不發的摘要段落（removed_summary），同樣處理；沒有記錄卻缺段照舊報錯。"""
    probs = []
    for sec in SUMMARY_SECS:
        here = f"【{sec}】" in text_summary
        if not here and sec not in gone_summary: probs.append(f"摘要缺【{sec}】")
        if here and sec in gone_summary: probs.append(f"【{sec}】這次沒有有效數據，摘要卻仍有這段")
    for sec in ("短線", "中期", "長期"):
        here = f"【{sec}】" in text_fc
        if not here and sec not in gone: probs.append(f"預測缺【{sec}】")
        if here and sec in gone: probs.append(f"【{sec}】模型這次失敗，預測卻仍有這段")
    allt = mask_hl_whale_section(text_summary) + text_fc   # 只放行合格的大戶段，其他 Hyperliquid 照算錯
    for b in ("OKX", "CryptoQuant", "Hyperliquid", "已移除", "現價來源", "台北時間"):
        if b in allt: probs.append(f"出現禁用字 {b}")
    bad = sorted(set(BAD_VALUE.findall(allt)))
    if bad: probs.append("出現無效值 " + "、".join(bad))
    if not re.search(r"(?<![\d/])\d{2}/\d{2} \d{2}:\d{2}(?![\d:])", allt): probs.append("時間格式不是 MM/DD HH:MM")
    tz = tz_hits(text_summary + "\n" + text_fc)
    if tz: probs.append("不得出現時區 " + "、".join(tz))
    return probs

def forecast_state(run_id):
    """讀 publish_btc.py 寫的內部狀態檔，只認 run_id 相同（同一次執行）的。回傳 (部分缺漏說明或 "", 問題清單)。
    還有至少一段是這次產出的就算部分缺漏；三段都沒有（result=failed）或狀態值不認得都是問題。midlong=off 是刻意關閉，中長期由 fengge 供稿。"""
    st = jl(os.path.join(ROOT, "out/publish/forecast_status.json")) or {}
    if not run_id or st.get("run_id") != run_id: return "", ["預測內部狀態檔不是本次執行寫的"]
    fengge, short, mid = (st.get(k) for k in ("fengge", "short", "midlong"))
    desc = f"fengge={fengge} short={short} midlong={mid}"
    known = fengge in ("ok", "missing") and short in ("ok", "missing") and mid in ("ok", "missing", "off")
    if known and st.get("result") == "ok" and "missing" not in (fengge, short, mid): return "", []
    if known and st.get("result") == "partial" and ("ok" in (short, mid) or (mid == "off" and fengge == "ok")): return desc, []
    return "", ["預測段落不齊 " + desc]

def removed_sections(run_id):
    """本次狀態檔確認為模型失敗而移除的預測段落；不是本次的狀態檔就回空的，缺段照樣算錯。"""
    st = jl(os.path.join(ROOT, "out/publish/forecast_status.json")) or {}
    if not run_id or st.get("run_id") != run_id or st.get("result") != "partial": return ()
    return (("短線",) if st.get("short") == "missing" else ()) + (("中期", "長期") if st.get("midlong") == "missing" else ())

def removed_summary(run_id):
    """本次狀態檔記錄的、因為沒有任何有效數據而刻意不發的摘要段落；不是本次的狀態檔就回空的，缺段照樣算錯。"""
    st = jl(os.path.join(ROOT, "out/publish/forecast_status.json")) or {}
    if not run_id or st.get("run_id") != run_id: return ()
    return tuple(s for s in SUMMARY_SECS if s in (st.get("summary_removed") or []))

ONCHAIN_CARDS = ("hist_risk", "cost", "puell", "mvrv", "mvrvz", "fees", "terminal", "mctc", "mctc_minor")
CARD_LINK = re.compile(r"https://4dan\.app/zh-tw/btc/#[A-Za-z0-9_-]+")

def verify_cards(cards):
    """9 張卡、順序與 id 固定；link_url 是 null 或網站 BTC 頁的錨點，link_url 與 link_anchor_planned 兩個欄位都要有。"""
    if not isinstance(cards, list) or not all(isinstance(c, dict) for c in cards): return ["卡片中繼資料格式不對"]
    if len(cards) != len(ONCHAIN_CARDS): return [f"卡片應為 {len(ONCHAIN_CARDS)} 張，實際 {len(cards)} 張"]
    probs = []
    for i, (c, want) in enumerate(zip(cards, ONCHAIN_CARDS), 1):
        if c.get("order") != i or c.get("id") != want: probs.append(f"第 {i} 張卡應為 {want}，實際 order={c.get('order')} id={c.get('id')}")
        miss = [k for k in ("link_url", "link_anchor_planned") if k not in c]
        if miss: probs.append(f"卡片 {want} 缺欄位 " + "、".join(miss))
        u = c.get("link_url")
        if u is not None and not (isinstance(u, str) and CARD_LINK.fullmatch(u)): probs.append(f"卡片 {want} 的 link_url 不合規則：{u}")
    return probs

def cards_meta(run_id):
    """update_onchain.py 寫的卡片中繼資料，只認 run_id 相同（同一次執行）的。回傳 (卡片清單, 問題清單)。"""
    j = jl(os.path.join(CARDS_DIR, "cards.json"))
    if not isinstance(j, dict) or not run_id or j.get("run_id") != run_id: return None, ["卡片中繼資料不是本次執行寫的"]
    return j.get("cards") or [], []

def verify_onchain(t, cards=None):
    """cards：本次卡片的中繼資料；None 表示不檢查卡片。"""
    probs = [] if cards is None else verify_cards(cards)
    if not t.strip(): probs.append("鏈上文字是空的")
    for b in ("現價來源", "台北時間", "已移除"):
        if b in t: probs.append(f"出現禁用字 {b}")
    if re.search(r"UTC|GMT|台北時間|時區", t): probs.append("不得出現時區")
    return probs

def charts_sync(scratch):
    """把 onchain/site_data 同步到 charts repo 並 commit＋一般 push（scratch 只列出差異，不 commit、不 push）。"""
    repo = "/workspace/charts-sync"
    rc, so, se = sh(["git", "-C", repo, "pull", "--ff-only", "-q"], timeout=120)
    src = os.path.join(ROOT, "onchain/site_data"); dst = os.path.join(repo, "scripts/onchain/site_data")
    if not os.path.isdir(src): return ["charts sync：本機沒有 onchain/site_data"]
    changed = []
    for f in sorted(os.listdir(src)):
        a, b = os.path.join(src, f), os.path.join(dst, f)
        if not os.path.exists(b) or open(a, "rb").read() != open(b, "rb").read(): changed.append(f)
    if scratch:
        print(f"CHARTS_SYNC dry-run changed={len(changed)}"); return []
    if not changed:
        print("CHARTS_SYNC no change"); return []
    for f in changed: shutil.copy2(os.path.join(src, f), os.path.join(dst, f))
    sh(["git", "-C", repo, "add", "scripts/onchain/site_data"])
    sh(["git", "-C", repo, "-c", "user.name=Bitcoin Analysis", "-c", "user.email=bitcoin-analysis@local", "commit", "-q", "-m", "onchain: refresh site_data " + dt.datetime.now().strftime("%Y-%m-%d")])
    rc, so, se = sh([PY_, os.path.join(ROOT, "onchain/push_charts_sync.py")], timeout=180)
    ok = "PUSH_OK" in (so + se)
    print("CHARTS_SYNC", "pushed" if ok else "push failed")
    return [] if ok else ["charts sync push 失敗"]

def publish(job, d, scratch, text):
    bl = breakout_line() if job == "btc" else ""
    if bl: print("BREAKOUT " + bl)
    if job == "btc":
        if bl and not text:
            # 以草稿摘要為底，把盤整突破事件寫進【技術結構】；沒有該段就附在最後
            base = rd(os.path.join(d, "draft_summary.txt")) or rd(os.path.join(ROOT, "out/publish/summary_send.txt"))
            if bl not in base:
                m = re.search(r"【技術結構】\n(?:・[^\n]*\n?)*", base)
                base = (base[:m.end()].rstrip("\n") + "\n" + bl + "\n" + base[m.end():]) if m else base.rstrip("\n") + "\n\n" + bl + "\n"
            text = os.path.join(d, "summary_with_breakout.txt"); open(text, "w").write(base if base.endswith("\n") else base + "\n")
        cmd = [PY_, "publish_btc.py"] + (["--dry-run"] if scratch else []) + (["--text", text] if text else [])
    elif job == "onchain":
        cmd = [PY_, "onchain/update_onchain.py"] + (["--dry-run"] if scratch else [])
    else:
        print("btc2 不發布：由 routine 把寫好的內容寫入 " + MR + "（scratch 時寫到 DIR/btc.md）"); return 0
    saved = {}
    if scratch:
        targets = [os.path.join(ROOT, "state/short_model/short_model_state.json"), os.path.join(ROOT, "out/onchain_alert_state.json")]
        targets += onchain_targets(cards=job == "onchain")
        for t in targets:
            if os.path.exists(t): saved[t] = (open(t, "rb").read(), os.stat(t).st_mtime)
    try:
        run_id = uuid.uuid4().hex
        # 新卡開關看實際執行的 publish_btc.py 所在目錄（ROOT），不是這支 runner 的目錄；再用環境變數固定給整次執行
        new_cards = job == "btc" and btc_cards_switch.new_cards_on(ROOT)
        rc, so, se = sh(cmd, timeout=1200, env={"BTC_PUBLISH_RUN_ID": run_id, **(btc_cards_switch.child_env(new_cards) if job == "btc" else {})})
        # scratch 會在 finally 還原卡片檔，中繼資料要在還原前讀
        cards, card_probs = cards_meta(run_id) if job == "onchain" else (None, [])
    finally:
        if scratch: restore_files(saved, cards=job == "onchain")
    print((so[-1500:] if so else "")); print("\n".join(l for l in se.splitlines() if not l.startswith("PRICE_SOURCE"))[-1200:], file=sys.stderr)
    print(f"PUBLISH {job} rc={rc} {'(dry-run)' if scratch else ''}")
    if rc != 0: return rc
    probs, partial = [], ""
    if job == "btc":
        partial, probs = forecast_state(run_id); gone_s = removed_summary(run_id)
        if gone_s: partial = " ".join(filter(None, [partial, "summary_removed=" + ",".join(gone_s)]))
        probs += verify_btc(rd(os.path.join(ROOT, "out/publish/summary_send.txt")), rd(os.path.join(ROOT, "out/publish/forecast_send.txt")), removed_sections(run_id), gone_s)
        if bl and bl not in rd(os.path.join(ROOT, "out/publish/summary_send.txt")): probs.append("盤整突破行沒有出現在發布摘要")
        if new_cards: probs += btc_cards_switch.verify_file(os.path.join(ROOT, "out/publish"), ROOT, run_id, bool(scratch))
    elif job == "onchain":
        probs = card_probs + verify_onchain(so, cards)
        if not scratch:
            rc2, so2, se2 = sh([PY_, "onchain/sync_site_data.py"], timeout=300)
            if rc2 != 0: probs.append("sync_site_data 失敗")
            probs += charts_sync(False)
        else:
            charts_sync(True)
    if scratch and job == "btc":
        # dry-run 會覆寫 out/publish 送出檔，這裡不還原（本機暫存，非正式發布內容）
        pass
    print(f"VERIFY {job} {'FAIL ' + '；'.join(probs) if probs else 'PARTIAL ' + partial if partial else 'OK'}")
    if not scratch and bl and not probs and job == "btc":
        os.remove(BREAKOUT_PENDING); print("BREAKOUT_PENDING cleared")
    return 1 if probs else 0

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["prepare", "publish", "alerts"]); ap.add_argument("job", nargs="?", choices=["btc", "onchain", "btc2"])
    ap.add_argument("--scratch"); ap.add_argument("--text"); a = ap.parse_args()
    if a.cmd == "alerts":
        sys.exit(subprocess.run([PY_, os.path.join(ROOT, "sched/mech_jobs.py"), "check"]).returncode)
    d = workdir(a.job, a.scratch)
    if a.cmd == "prepare":
        # 保護正式 short_model 狀態：scratch 模式下記錄並在結束後還原（publish dry-run 會改 updated_at）
        stp = os.path.join(ROOT, "state/short_model/short_model_state.json")
        bak = open(stp, "rb").read() if a.scratch and os.path.exists(stp) else None
        try:
            pk = {"btc": prepare_btc, "onchain": prepare_onchain, "btc2": prepare_btc2}[a.job](d, a.scratch)
        finally:
            if bak is not None: open(stp, "wb").write(bak)
        json.dump(pk, open(os.path.join(d, f"pack_{a.job}.json"), "w"), ensure_ascii=False, indent=1)
        open(os.path.join(d, f"pack_{a.job}.txt"), "w").write(to_txt(pk))
        print(f"PACK {os.path.join(d, f'pack_{a.job}.txt')}")
    else:
        sys.exit(publish(a.job, d, a.scratch, a.text))
