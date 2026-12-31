#!/usr/bin/env python3
"""box 上的純程式排程（不耗 Grok 額度）。由 collect_loop.sh 每 15 分鐘呼叫一次 `mech_jobs.py tick`。
工作（台北時間）：
  07:30 quality   sched/quality_mech.py（機械品質檢查，含 publish dry-run 段落檢查；跑完還原 short_model 狀態）
  08:20 coinmetrics  scripts/coinmetrics_collect.py --recent-days 5，再 --gap-check
  08:25 breakout  range_body.py --check-breakout（正式 state），事件寫進 flag 給下一次 /btc 發布流程讀
異常時才寫 flag：state/mech_alerts.json（未處理清單）＋ state/mech_alerts.flag（存在＝有未處理異常）。
正常時不寫 flag、不通知。不推 LINE、不用網路通知。
其他：tick --dry-run 不做事；各工作可手動 `mech_jobs.py run <job> --scratch DIR` 寫到 scratch，不動正式 state／DB。
檢查 flag：`mech_jobs.py check`（沒有異常時只印 NO_ALERT）；`mech_jobs.py ack` 清掉已處理的異常。"""
import argparse, contextlib, fcntl, json, os, shutil, sqlite3, subprocess, sys, time, datetime as dt
ROOT = "/workspace/btc-sentiment"
PY_ = os.path.join(ROOT, ".venv/bin/python")
STATE = os.path.join(ROOT, "state")
ALERTS = os.path.join(STATE, "mech_alerts.json")
FLAG = os.path.join(STATE, "mech_alerts.flag")
RUNS = os.path.join(STATE, "mech_runs.json")
BREAKOUT = os.path.join(STATE, "range_breakout_pending.json")
LOG = os.path.join(ROOT, "logs/mech_jobs.log")
SCHED = {"quality": "07:30", "coinmetrics": "08:20", "breakout": "08:25"}
os.environ["TZ"] = "Asia/Taipei"; time.tzset()

def log(msg):
    with open(LOG, "a") as f: f.write(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")

def load(p, d):
    try: return json.load(open(p))
    except Exception: return d

def save(p, o):
    tmp = p + ".tmp"; json.dump(o, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, p)

@contextlib.contextmanager
def alerts_lock(alerts_path=None):
    """告警檔讀改寫的共用鎖（同目錄 mech_alerts.lock）；collector_watchdog.py 也用同一個鎖，避免互相蓋掉告警。"""
    with open(os.path.join(os.path.dirname(os.path.abspath(alerts_path or ALERTS)), "mech_alerts.lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield

def add_alert(job, msg, detail=None, alerts_path=ALERTS, flag_path=FLAG):
    with alerts_lock(alerts_path):
        a = load(alerts_path, {"open": []})
        key = f"{job}|{msg}"
        if any(x.get("key") == key for x in a["open"]):
            return
        a["open"].append({"key": key, "job": job, "at": dt.datetime.now().strftime("%m/%d %H:%M (UTC+8)"), "msg": msg, "detail": detail})
        save(alerts_path, a); open(flag_path, "w").write(dt.datetime.now().isoformat())

def run(cmd, timeout=1200, cwd=ROOT):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)

def job_quality(scratch=None):
    out = os.path.join(scratch or os.path.join(ROOT, "data/quality"), "mech_latest.json")
    r = run([PY_, os.path.join(ROOT, "sched/quality_mech.py"), "--out", out])
    probs = []
    try: probs = json.load(open(out))["problems"]
    except Exception: probs = ["品質檢查沒有產出報告"]
    if r.returncode != 0 and not probs: probs = [f"品質檢查 exit {r.returncode}"]
    return probs, out

def job_coinmetrics(scratch=None):
    db = os.path.join(ROOT, "data/coinmetrics.db")
    rep_dir = os.path.join(ROOT, "out/trial_coinmetrics")
    if scratch:
        os.makedirs(scratch, exist_ok=True)
        db = os.path.join(scratch, "coinmetrics.db")
        s = sqlite3.connect(f"file:{os.path.join(ROOT,'data/coinmetrics.db')}?mode=ro", uri=True); d = sqlite3.connect(db); s.backup(d); d.close(); s.close()
        rep_dir = scratch
    probs = []
    r = run([PY_, "scripts/coinmetrics_collect.py", "--db", db, "--recent-days", "5", "--report", os.path.join(rep_dir, "mech_collect_report.json")])
    if r.returncode != 0: probs.append(f"Coin Metrics 收集失敗 exit {r.returncode}: {(r.stderr or r.stdout)[-200:].strip()}")
    g = run([PY_, "scripts/coinmetrics_collect.py", "--db", db, "--gap-check"])
    try:
        rep = json.loads(g.stdout)
        gaps = [f"{s['asset']}:{s['metric']}({s['gap_count']})" for s in rep["series"] if s["gap_count"]]
        if gaps: probs.append("Coin Metrics 有缺口 " + ", ".join(gaps))
        lim = (dt.datetime.utcnow() - dt.timedelta(days=2)).strftime("%Y-%m-%d")
        stale = [f"{s['asset']}:{s['metric']}" for s in rep["series"] if not s["last"] or s["last"] < lim]
        if stale: probs.append("Coin Metrics 資料落後 " + ", ".join(stale))
    except Exception as e:
        probs.append(f"Coin Metrics gap-check 失敗 {e}")
    return probs, os.path.join(rep_dir, "mech_collect_report.json")

def job_breakout(scratch=None):
    probs = []
    state_path = os.path.join(ROOT, "out/range_state.json")
    if scratch:
        os.makedirs(scratch, exist_ok=True)
        state_path = os.path.join(scratch, "range_state.json")
        if os.path.exists(os.path.join(ROOT, "out/range_state.json")): shutil.copy2(os.path.join(ROOT, "out/range_state.json"), state_path)
    code = ("import sys; sys.path.insert(0, %r); import range_body as R; R.check_breakout(state_path=%r)" % (ROOT, state_path))
    r = run([PY_, "-c", code])
    if r.returncode != 0:
        return [f"盤整突破檢查失敗 exit {r.returncode}: {(r.stderr)[-200:].strip()}"], None
    try: out = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception: return ["盤整突破檢查輸出無法解析"], None
    res_path = os.path.join(scratch or STATE, "range_breakout_last.json")
    save(res_path, out)
    if out.get("event", "none") != "none":
        # 事件：寫 pending 給發布流程，並列入 flag（需要判斷與發布）
        if not scratch:
            save(BREAKOUT, out)
        probs.append(f"盤整區事件 {out['event']}（{out.get('date')}）")
    return probs, res_path

JOBS = {"quality": job_quality, "coinmetrics": job_coinmetrics, "breakout": job_breakout}

def do_job(job, scratch=None):
    try:
        probs, out = JOBS[job](scratch)
    except Exception as e:
        probs, out = [f"{job} 例外 {type(e).__name__}: {e}"], None
    if not scratch:
        for p in probs: add_alert(job, p, out)
        runs = load(RUNS, {}); runs[job] = {"at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "problems": probs}; save(RUNS, runs)
    log(f"{job}{' scratch' if scratch else ''} problems={len(probs)} {' | '.join(probs)[:300]}")
    print(f"MECH {job} status={'WARN' if probs else 'OK'} " + " | ".join(probs))
    return probs

def tick():
    now = dt.datetime.now(); today = now.strftime("%Y-%m-%d"); runs = load(RUNS, {})
    for job, hhmm in SCHED.items():
        if now.strftime("%H:%M") >= hhmm and (runs.get(job) or {}).get("day") != today:
            do_job(job)
            runs = load(RUNS, {}); runs.setdefault(job, {})["day"] = today; save(RUNS, runs)

def ensure_watchdog():
    """補回只有看門狗停止的情況。只在正式目錄執行；不帶金鑰；任何失敗只記 log，不影響 tick。"""
    try:
        here = os.path.dirname(os.path.realpath(__file__)); wd = os.path.join(here, "collector_watchdog.py")
        if here != os.path.join(os.path.realpath(ROOT), "sched") or not os.path.isfile(wd): return
        env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "SHELL") if os.environ.get(k)}
        env["TZ"] = "Asia/Taipei"
        r = subprocess.run(["/usr/bin/python3", "-I", wd, "install"], cwd="/", env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, errors="replace", timeout=180)
        out = (r.stdout.strip() or r.stderr.strip())[-300:]
        if r.returncode != 0 or not out.startswith("INSTALL already"): log(f"看門狗補回 exit {r.returncode} {out}")
    except Exception as e:
        try: log(f"看門狗補回失敗 {type(e).__name__}: {e}")
        except Exception: pass

def check():
    a = load(ALERTS, {"open": []})
    if not a["open"] or not os.path.exists(FLAG):
        print("NO_ALERT"); return 0
    print(f"ALERT {len(a['open'])}")
    for x in a["open"]: print(f"- {x['at']} [{x['job']}] {x['msg']}")
    if os.path.exists(BREAKOUT): print("BREAKOUT_PENDING " + json.dumps(load(BREAKOUT, {}), ensure_ascii=False))
    return 1

def ack():
    with alerts_lock(ALERTS):
        save(ALERTS, {"open": [], "acked_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M")})
        for p in (FLAG, BREAKOUT):
            if os.path.exists(p): os.remove(p)
    print("ACKED")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["tick", "run", "check", "ack"]); ap.add_argument("job", nargs="?")
    ap.add_argument("--scratch"); a = ap.parse_args()
    if a.cmd == "tick":
        # 放在這裡而不是 tick() 內：測試 import 後直接呼叫 tick() 不會啟動正式看門狗；tick 拋例外時仍會補回，例外照常往外傳
        try: tick()
        finally:
            if not a.scratch: ensure_watchdog()
    elif a.cmd == "run": do_job(a.job, a.scratch)
    elif a.cmd == "check": sys.exit(check())
    elif a.cmd == "ack": ack()
