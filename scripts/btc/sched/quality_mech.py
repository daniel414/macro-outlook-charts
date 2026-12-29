#!/usr/bin/env python3
"""每日資料品質檢查的機械部分（不需判斷）。唯讀：以 mode=ro 開資料庫，不寫正式 state。
檢查：collector 是否在跑、maint_hold、posdata 最後一輪、各序列新鮮度、48h 缺口、重複、
Coin Metrics 新鮮度與缺口、publish_btc.py --dry-run 的段落檢查（dry-run 仍會改寫 short_model 狀態的 updated_at，
所以先備份、跑完還原）。盲測標註不在這裡（每週一次，仍由 routine 判斷）。
輸出：JSON 報告（--out），stdout 一行 QUALITY_MECH status=OK|WARN ...；有異常時 exit 1。"""
import argparse, json, os, re, shutil, sqlite3, subprocess, sys, time, datetime as dt
ROOT = "/workspace/btc-sentiment"
PY_ = os.path.join(ROOT, ".venv/bin/python")
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hl_whale_section import mask_hl_whale_section   # 只用標準函式庫，不連網

def ro(p):
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True)

def model_gone(stderr, missing):
    """missing 裡面，被這次 publish 的 FORECAST_STATUS（stderr 那一行）確認為「模型失敗所以移除」的段落。三段全失敗（result=failed）不算。"""
    m = re.findall(r"^FORECAST_STATUS (\{.*\})$", stderr or "", re.M)
    try: st = json.loads(m[-1]) if m else {}
    except ValueError: st = {}
    if st.get("result") != "partial": return []
    return [s for s in missing if st.get("short" if s == "短線" else "midlong") == "missing"]

def summary_gone(stderr, missing):
    """missing 裡面，被這次 publish 的 FORECAST_STATUS 記錄為「沒有任何有效數據所以不發」的摘要段落。沒有記錄的不算。"""
    m = re.findall(r"^FORECAST_STATUS (\{.*\})$", stderr or "", re.M)
    try: st = json.loads(m[-1]) if m else {}
    except ValueError: st = {}
    return [s for s in missing if s in (st.get("summary_removed") or [])]

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default=""); ap.add_argument("--no-dryrun", action="store_true")
    a = ap.parse_args()
    now = time.time(); rep = {"checked_at": dt.datetime.now().strftime("%m/%d %H:%M (UTC+8)"), "problems": [], "notes": []}
    P = rep["problems"].append
    # collector
    pid = ""
    try: pid = open(os.path.join(ROOT, "data/.collect_loop.pid")).read().strip()
    except Exception: pass
    alive = False
    if pid:
        try: os.kill(int(pid), 0); alive = True
        except Exception: alive = False
    rep["collector"] = "running" if alive else "not running"
    if not alive: P("collector 沒在跑")
    rep["maint_hold"] = os.path.exists(os.path.join(ROOT, "data/maint_hold")) or os.path.exists(os.path.join(ROOT, "maint_hold"))
    if rep["maint_hold"]: P("maint_hold 存在")
    # posdata last round
    try:
        lines = open(os.path.join(ROOT, "logs/posdata.log"), encoding="utf-8", errors="replace").read().splitlines()[-40:]
        rep["posdata_tail"] = [l[:120] for l in lines[-3:]]
    except Exception as e:
        P(f"posdata.log 讀不到 {e}")
    c = ro(os.path.join(ROOT, "data/positioning2.db"))
    fresh = {}
    def last_series(src, metric, tf):
        r = c.execute("select max(ts) from series where src=? and metric=? and tf=?", (src, metric, tf)).fetchone()
        return r[0]
    checks = {"binance_5m": c.execute("select max(ts) from binance").fetchone()[0],
              "gate_1H": last_series("gate", "ls_account", "1H"),
              "bitget_1H": last_series("bitget", "ls_account", "1H"),
              "gate_oi_1H": last_series("gate", "oi_usd", "1H"),
              "gate_funding_1H": last_series("gate", "funding", "1H"),
              "bitget_oi_snap": last_series("bitget", "oi_usd", "snap"),
              "deribit_snap": last_series("deribit", "oi_usd", "snap"),
              "kraken_1D": last_series("kraken", "close", "1D")}
    limits = {"binance_5m": 1.0, "gate_1H": 3.0, "bitget_1H": 3.0, "gate_oi_1H": 3.0, "gate_funding_1H": 3.0,
              "bitget_oi_snap": 1.0, "deribit_snap": 1.0, "kraken_1D": 50.0}
    for k, ts in checks.items():
        h = None if ts is None else round((now - ts) / 3600, 2)
        fresh[k] = h
        if h is None or h > limits[k]: P(f"{k} 不新鮮（{h} 小時）")
    rep["freshness_h"] = fresh
    # gaps in last 48h
    gaps = {}
    def maxgap(ts_list, step):
        ts_list = sorted(set(ts_list))
        if len(ts_list) < 2: return None
        return round(max(b - a_ for a_, b in zip(ts_list, ts_list[1:])) / 3600, 2)
    t0 = now - 48 * 3600
    gaps["binance_5m_h"] = maxgap([r[0] for r in c.execute("select ts from binance where ts>=?", (t0,))], 300)
    for k, src, m, tf in (("gate_1H_h", "gate", "ls_account", "1H"), ("bitget_1H_h", "bitget", "ls_account", "1H"),
                          ("bitget_snap_h", "bitget", "oi_usd", "snap"), ("deribit_snap_h", "deribit", "oi_usd", "snap")):
        gaps[k] = maxgap([r[0] for r in c.execute("select ts from series where src=? and metric=? and tf=? and ts>=?", (src, m, tf, t0))], 3600)
    rep["max_gap_48h"] = gaps
    if gaps["binance_5m_h"] is None or gaps["binance_5m_h"] > 0.2: P(f"Binance 5m 48h 內有缺口（最大 {gaps['binance_5m_h']}h）")
    for k in ("gate_1H_h", "bitget_1H_h"):
        if gaps[k] is None or gaps[k] > 1.5: P(f"{k} 48h 內有缺口（最大 {gaps[k]}h）")
    for k in ("bitget_snap_h", "deribit_snap_h"):
        if gaps[k] is not None and gaps[k] > 1.0: rep["notes"].append(f"{k} 48h 內缺口 {gaps[k]}h（snap 無法回補，僅註記）")
    # duplicates
    dup = {}
    dup["series"] = c.execute("select count(*) from (select src,metric,tf,ts,count(*) n from series group by src,metric,tf,ts having n>1)").fetchone()[0]
    dup["binance"] = c.execute("select count(*) - count(distinct ts) from binance").fetchone()[0]
    dup["positioning"] = c.execute("select count(*) from (select source,inst,metric,period,ts,count(*) n from positioning group by source,inst,metric,period,ts having n>1)").fetchone()[0]
    rep["duplicates"] = dup
    if any(dup.values()): P(f"有重複資料 {dup}")
    # coinmetrics
    try:
        d = ro(os.path.join(ROOT, "data/coinmetrics.db"))
        cm = {f"{a_}:{m}": last for a_, m, last in d.execute("select asset,metric,max(day) from asset_metrics group by asset,metric")}
        rep["coinmetrics_last_day"] = cm
        yday = (dt.datetime.utcnow() - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        stale = [k for k, v in cm.items() if not v or v < (dt.datetime.utcnow() - dt.timedelta(days=2)).strftime("%Y-%m-%d")]
        if stale: P(f"Coin Metrics 落後 {stale}")
    except Exception as e:
        P(f"coinmetrics.db 讀不到 {e}")
    # publish dry-run section check (backup + restore short_model state)
    if not a.no_dryrun:
        st = os.path.join(ROOT, "state/short_model/short_model_state.json")
        bak = st + ".qm_bak"
        had = os.path.exists(st)
        if had: shutil.copy2(st, bak)
        pub_before = {f: os.path.getmtime(os.path.join(ROOT, "out/publish", f)) for f in os.listdir(os.path.join(ROOT, "out/publish"))} if os.path.isdir(os.path.join(ROOT, "out/publish")) else {}
        try:
            env = dict(os.environ); env["TZ"] = "Asia/Taipei"
            r = subprocess.run([PY_, "publish_btc.py", "--dry-run"], cwd=ROOT, capture_output=True, text=True, timeout=900, env=env)
            summ = open(os.path.join(ROOT, "out/publish/summary_send.txt"), encoding="utf-8").read()
            fc = open(os.path.join(ROOT, "out/publish/forecast_send.txt"), encoding="utf-8").read()
            ss = [s for s in ("大戶", "未平倉量", "資金費率") if f"【{s}】" in summ]
            fs = [s for s in ("短線", "中期", "長期") if f"【{s}】" in fc]
            allt = summ + fc
            dr = {"rc": r.returncode, "summary_sections": ss, "forecast_sections": fs,
                  "removed_sections_present": any(x in mask_hl_whale_section(summ) + fc for x in ("OKX", "CryptoQuant", "Hyperliquid", "已移除")),
                  "price_source_text_present": "現價來源" in allt,
                  "short_fallback": "SHORT_FALLBACK" in r.stderr,
                  "timezone_text": bool(re.search(r"UTC|GMT|Asia/|[台臺][北灣]時間|香港時間|美東時間|世界協調時間|時區", allt))}
            m = re.search(r"BTC ([\d,]+)", summ); dr["btc"] = m.group(1) if m else None
            rep["dry_run"] = dr
            if r.returncode != 0: P(f"publish dry-run rc={r.returncode}")
            missing = [s for s in ("短線", "中期", "長期") if s not in fs]
            gone = model_gone(r.stderr, missing); dr["model_failed_sections"] = gone
            smiss = [s for s in ("大戶", "未平倉量", "資金費率") if s not in ss]
            sgone = summary_gone(r.stderr, smiss); dr["summary_removed_sections"] = sgone
            if set(smiss) - set(sgone) or set(missing) - set(gone): P(f"dry-run 段落缺漏 {ss} {fs}")
            if sgone: P("dry-run 沒有有效數據，這些摘要段落沒有發布：" + "、".join(sgone))
            if gone: P("dry-run 模型失敗，這些段落沒有發布：" + "、".join(gone))
            if dr["removed_sections_present"] or dr["price_source_text_present"]: P("dry-run 出現已移除段落或現價來源")
            if dr["timezone_text"]: P("輸出出現時區標示")
        except Exception as e:
            P(f"dry-run 失敗 {e}")
        finally:
            if had: shutil.copy2(bak, st); os.remove(bak)
    rep["status"] = "WARN" if rep["problems"] else "OK"
    if a.out:
        os.makedirs(os.path.dirname(a.out), exist_ok=True)
        json.dump(rep, open(a.out, "w"), ensure_ascii=False, indent=1)
    print(f"QUALITY_MECH status={rep['status']} problems={len(rep['problems'])} " + "; ".join(rep["problems"])[:600])
    sys.exit(1 if rep["problems"] else 0)

if __name__ == "__main__":
    main()
