"""Objective BTC structure line for /btc (no patterns, no direction, no entries/stops).
Price vs this year's / month's / week's open (UTC 00:00 daily bars, week starts Monday) and vs daily MA120
(mean of the last 120 completed daily closes); label 多方結構/空方結構 = latest completed daily close above/below MA120. Free public data: Coinbase BTC-USD（沿用目前使用的來源）。
Usage: btc_structure.py [--price 81912] [--json]  -> prints the section (title line + item line), or nothing on failure.
Standalone, stdlib only; every failure -> empty output, exit 0."""
import json, os, sys, urllib.request
from datetime import datetime, timedelta, timezone
def _lic(key, env):
    """授權開關（2026-11-26）：btc_summary.json 的 omit_okx／omit_cq，預設關；環境變數 BTC_OMIT_OKX／BTC_OMIT_CQ 可暫時覆蓋。"""
    if key == "omit_okx": return True   # 2027-01-01：OKX 已永久移除，任何設定或環境變數都不能重新啟用
    v = os.environ.get(env)
    if v not in (None, ""): return v.strip().lower() in ("1", "true", "yes", "on")
    _d = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(_d, "btc_summary.json"), os.path.join(os.path.dirname(_d), "btc_summary.json")):
        try:
            if os.path.isfile(p): return bool(json.load(open(p, encoding="utf-8")).get(key, False))
        except Exception: continue
    return False
TITLE = "【技術結構】"
UA = {"User-Agent": "btc-structure/1.0"}
def _get(u, t=10):
    return json.load(urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t))
def _ms(d): return int(d.timestamp() * 1000)
def coinbase():
    B = "https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=86400"
    def rng(a, b): return _get(f"{B}&start={a.strftime('%Y-%m-%dT%H:%M:%SZ')}&end={b.strftime('%Y-%m-%dT%H:%M:%SZ')}")
    def bar_at(day):
        for r in rng(day, day + timedelta(hours=1)):
            if int(r[0]) == int(day.timestamp()): return float(r[3])
        raise ValueError("coinbase bar missing")
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = sorted(rng(today - timedelta(days=130), today - timedelta(seconds=1)), key=lambda r: r[0])
    closes = [float(r[4]) for r in rows if int(r[0]) < int(today.timestamp())][-120:]
    if len(closes) < 120: raise ValueError("coinbase <120 closed bars")
    px = float(_get("https://api.exchange.coinbase.com/products/BTC-USD/ticker")["price"])
    return dict(source="Coinbase BTC-USD", bar_at=bar_at, ma120=sum(closes) / 120, last=px, last_close=closes[-1])
def snapshot(price=None):
    now = datetime.now(timezone.utc); today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    starts = dict(year=today.replace(month=1, day=1), month=today.replace(day=1), week=today - timedelta(days=today.weekday()))
    err = []
    for f in (coinbase,):
        try:
            s = f(); px = float(price) if price else s["last"]
            opens = {k: s["bar_at"](d) for k, d in starts.items()}
            return dict(source=s["source"], asof=now.isoformat(timespec="seconds"), price=px, ma120=s["ma120"], last_close=s["last_close"],
                        **{f"{k}_open": v for k, v in opens.items()}, **{f"{k}_start": d.date().isoformat() for k, d in starts.items()})
        except Exception as e: err.append(f"{f.__name__}: {e}")
    raise RuntimeError("; ".join(err))
def pos(px, ref): return "上方" if px > ref else "下方" if px < ref else "持平"
def ma_struct(s):   # by the latest completed daily close vs MA120 (objective label only)
    c, m = s["last_close"], s["ma120"]
    return "，多方結構" if c > m else "，空方結構" if c < m else ""
def section(price=None):
    s = snapshot(price); px = s["price"]
    line = (f"・BTC {px:,.0f}｜在今年開盤價 {s['year_open']:,.0f} {pos(px, s['year_open'])}、"
            f"本月開盤價 {s['month_open']:,.0f} {pos(px, s['month_open'])}、"
            f"本週開盤價 {s['week_open']:,.0f} {pos(px, s['week_open'])}｜"
            f"在日線 MA120（{s['ma120']:,.0f}）{pos(px, s['ma120'])}{ma_struct(s)}")
    return [TITLE, line], s
if __name__ == "__main__":
    try:
        price = sys.argv[sys.argv.index("--price") + 1].replace(",", "") if "--price" in sys.argv else None
        lines, s = section(price)
        print(json.dumps(s, ensure_ascii=False) if "--json" in sys.argv else "\n".join(lines))
    except Exception as e:
        print("structure skipped:", e, file=sys.stderr)
