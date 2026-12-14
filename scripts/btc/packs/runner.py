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
import argparse, json, os, re, shutil, subprocess, sys, time, datetime as dt
ROOT = "/workspace/btc-sentiment"
PY_ = os.path.join(ROOT, ".venv/bin/python")
MR = "/home/box/shared/morning-report/btc.md"
os.environ["TZ"] = "Asia/Taipei"; time.tzset()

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

def text_checks(t):
    res = {"banned_hits": [b for b in BANNED if b in t]}
    body = "\n".join(l for l in t.splitlines() if "UTC+8" not in l or True)
    nums = re.findall(r"\d[\d,]*(?:\.\d+)?", t)
    seen = {}; dups = []
    for n in nums:
        k = n.replace(",", "")
        if len(k.replace(".", "")) >= 3:
            seen[k] = seen.get(k, 0) + 1
    dups = sorted(k for k, v in seen.items() if v > 1)
    res["numbers_appearing_more_than_once"] = dups[:20]
    res["bracket_notes"] = re.findall(r"[（(\[][^）)\]]{1,30}[）)\]]", t.replace("(UTC+8)", ""))[:10]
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
    pk["draft_log"] = [l for l in se.splitlines() if l.startswith(("LEVELS", "MIDLONG", "SHORT", "WARN", "PRICE_SOURCE"))][:8]
    m = re.search(r"LEVELS (\{.*\})", se); pk["levels"] = json.loads(m.group(1)) if m else None
    if scratch:
        # dry-run 會更新 short_model 正式狀態的 updated_at；scratch 模式跑完立即還原
        pass
    pk["previous_published"] = prev_published()
    sm = jl(os.path.join(ROOT, "short_model.json"))
    pk["short_model_state"] = jl(os.path.join(st or os.path.join(ROOT, "state/short_model"), "short_model_state.json"))
    pk["onchain_state"] = jl(os.path.join(ROOT, "onchain/onchain_state.json"))
    pk["checks_draft"] = {"summary": text_checks(pk["draft_summary"]), "forecast": text_checks(pk["draft_forecast"])}
    return pk

def prepare_onchain(d, scratch):
    pk = {"job": "onchain", "generated": dt.datetime.now().strftime("%m/%d %H:%M (UTC+8)"), "scratch": bool(scratch)}
    pk["checks_before"] = common_checks()
    before_txt = rd(os.path.join(ROOT, "onchain/onchain_text.txt"))
    # dry-run 不發布，但會改寫 onchain_text/state/alert/圖檔；scratch 模式先整批備份，跑完還原
    saved = {}
    targets = [os.path.join(ROOT, "onchain", f) for f in os.listdir(os.path.join(ROOT, "onchain")) if os.path.isfile(os.path.join(ROOT, "onchain", f))]
    targets += [os.path.join(ROOT, "out/onchain_alert_state.json")]
    ch = os.path.join(ROOT, "onchain/charts")
    if os.path.isdir(ch): targets += [os.path.join(ch, f) for f in os.listdir(ch)]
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
        if scratch:
            for t, (b, mt) in saved.items():
                open(t, "wb").write(b); os.utime(t, (mt, mt))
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
        pk[f] = jl(p) if f.endswith(".json") else rd(p)
    rc2, so2, se2 = sh([PY_, "scripts/midlong_model.py", "--forecast"], timeout=600)
    pk["midlong_rc"] = rc2; pk["midlong_forecast"] = so2.strip()
    rc3, so3, se3 = sh([PY_, "publish_btc.py", "--dry-run"], timeout=900)
    pk["btc_summary_draft"] = rd(os.path.join(ROOT, "out/publish/summary_send.txt"))
    pk["btc_forecast_draft"] = rd(os.path.join(ROOT, "out/publish/forecast_send.txt"))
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

def publish(job, d, scratch, text):
    if job == "btc":
        cmd = [PY_, "publish_btc.py"] + (["--dry-run"] if scratch else []) + (["--text", text] if text else [])
    elif job == "onchain":
        cmd = [PY_, "onchain/update_onchain.py"] + (["--dry-run"] if scratch else [])
    else:
        print("btc2 不發布：由 routine 把寫好的內容寫入 " + MR + "（scratch 時寫到 DIR/btc.md）"); return 0
    saved = {}
    if scratch:
        targets = [os.path.join(ROOT, "state/short_model/short_model_state.json"), os.path.join(ROOT, "out/onchain_alert_state.json")]
        targets += [os.path.join(ROOT, "onchain", f) for f in os.listdir(os.path.join(ROOT, "onchain")) if os.path.isfile(os.path.join(ROOT, "onchain", f))]
        ch = os.path.join(ROOT, "onchain/charts")
        if os.path.isdir(ch): targets += [os.path.join(ch, f) for f in os.listdir(ch)]
        for t in targets:
            if os.path.exists(t): saved[t] = (open(t, "rb").read(), os.stat(t).st_mtime)
    try:
        rc, so, se = sh(cmd, timeout=1200)
    finally:
        for t, (b, mt) in saved.items():
            open(t, "wb").write(b); os.utime(t, (mt, mt))
    print((so[-1500:] if so else "")); print("\n".join(l for l in se.splitlines() if not l.startswith("PRICE_SOURCE"))[-1200:], file=sys.stderr)
    print(f"PUBLISH {job} rc={rc} {'(dry-run)' if scratch else ''}")
    return rc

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
