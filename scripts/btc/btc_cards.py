#!/usr/bin/env python3
"""/btc 橫式卡片：大戶淨部位（card_whale）、短期持有者成本（card_sth）、現貨和合約誰在買（card_flow）。

  btc_cards.py --stamp 20261229_1420 [--out-dir out/publish] [--skip-venue binance] [--whale-stdin < hl-whale-btc-net.json]

算法與版型照 2026-12-29 定稿的預覽（preview/cards.py、three_panel.py、hl_whale_chart.py），不要在這裡重新設計。
由 publish_btc.py／fallback_btc.py 以腳本執行；不 import publish_btc、short_model、midlong_model，也不上傳。
每次執行都抓最新公開資料；任一來源失敗只算該來源缺漏，卡片照樣產出並寫「暫無資料」，原因只寫 stderr。
大戶卡例外：資料由呼叫端抓好從 stdin 傳入（與文字段同一份），沒有傳入或檢查不過就不產這張卡，另外兩張照舊。
stdout 最後一行：CARDS_JSON [{"id","title","subtitle","image"(本機路徑),"order"}, ...]。

驗收用開關（預設關閉）：BTC_CARDS_BLOCK_BINANCE=1 模擬 Binance 被擋；BTC_CARDS_SPOT_FAIL=1 模擬現貨來源失敗。
"""
import argparse, json, math, os, sqlite3, sys, time, traceback, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
from matplotlib.ticker import FixedLocator, FuncFormatter, MaxNLocator

import hl_whale_data

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "positioning2.db"
# 正式專案在 ROOT/onchain/site_data；GitHub Actions 備援的 repo 裡是 scripts/btc 與 scripts/onchain 並列
SITE_DIRS = (ROOT / "onchain" / "site_data", ROOT.parent / "onchain" / "site_data")
GATE_URL = "https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract=BTC_USDT&interval=1h"
SPOT_URL = "https://www.okx.com/api/v5/rubik/stat/taker-volume?ccy=BTC&instType=SPOT&period="
GATE_DAYS = 175          # 超過 180 天 API 會失敗
FETCH_BUDGET = 75        # 每個來源最多花幾秒
QUANTO = 0.0001
VENUES = ("binance", "gate", "bitget", "deribit")   # 未平倉量來源的優先順序
SUB_WHALE = "大戶 BTC 淨部位，綠色是淨多，紅色是淨空，白線是 BTC 價格"
SUB_STH = "BTC 價格和短期持有者成本，也就是近期買家的平均成本，以及上下區間"
SUB_FLOW = "近 30 天 BTC 現貨和合約的每日買賣差，以及未平倉量；色帶是過去 90 天的正常範圍"

UTC = timezone.utc
TZ = timezone(timedelta(hours=8))

DPI = 150
LW = 1.5 * 72 / DPI
LW_BAND = 1.1 * 72 / DPI

BG = "#0e1117"
TEXT = "#e8eaed"
MUTED = "#a7adb8"
GRID = "#2a2f3a"
WHITE = "#FFFFFF"
COST = "#f0b429"
SPOT = "#f0a35e"
PERP = "#6d8ef0"
OI = "#c084fc"
GREEN, RED = "#34C77B", "#FF6B61"   # 淨多、淨空

FIG = (12.8, 7.2)  # 16:9

# ---------- 共用工具（取自預覽 hl_whale_chart.py／three_panel.py） ----------
def finite(v, positive=False):
    if v is None or isinstance(v, bool): return None
    try: x = float(v)
    except (TypeError, ValueError, OverflowError): return None
    if not math.isfinite(x) or (positive and x <= 0): return None
    return x

def ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True, timeout=30)

def clean(rows, positive=False):
    out = {}
    for t, v in rows:
        t, v = finite(t), finite(v, positive)
        if t is not None and v is not None: out[t] = v
    return sorted(out.items())

def fill_same_venue(base, extra, max_gap):
    """只用同一交易所的其他週期補大缺口。"""
    if not base: return list(extra)
    out = dict(base)
    for t, v in extra:
        if t in out: continue
        if t < base[0][0] or t > base[-1][0]:
            out[t] = v
    ts = [t for t, _ in base]
    for t, v in extra:
        i = int(np.searchsorted(ts, t))
        if 0 < i < len(ts) and ts[i]-ts[i-1] > max_gap:
            out.setdefault(t, v)
    return sorted(out.items())

def day_of_utc(ts):
    return datetime.fromtimestamp(ts, UTC).date()

def kraken_daily(db):
    con = ro(db)
    try:
        rows = con.execute(
            "select ts,value from series where src='kraken' and metric='close' and tf='1D' order by ts"
        ).fetchall()
    finally:
        con.close()
    out = {}
    for t, v in rows:
        v = finite(v, True)
        if v is None:
            continue
        out[datetime.fromtimestamp(t, UTC).date()] = v
    return out

def window_days(end, n):
    return [end - timedelta(days=i) for i in range(n - 1, -1, -1)]

def cumulative(days, values):
    out = []
    s = 0.0
    for d in days:
        if d not in values or values[d] is None:
            out.append(np.nan)
            continue
        s += values[d]
        out.append(s)
    return np.array(out, dtype=float)

def rolling_band_daily(hist_map, days, lookback=90):
    """每個顯示日，用此前 lookback 個日值的平均與標準差。"""
    keys = sorted(hist_map)
    mu, sd = [], []
    for d in days:
        prev = [hist_map[k] for k in keys if d - timedelta(days=lookback) <= k < d]
        if len(prev) < 30:
            mu.append(np.nan); sd.append(np.nan)
        else:
            mu.append(float(np.mean(prev)))
            sd.append(float(np.std(prev, ddof=1)))
    return np.array(mu), np.array(sd)

# ---------- 抓資料 ----------
def warn(name, err):
    print(f"CARDS_WARN {name}: {type(err).__name__ + ': ' + str(err) if isinstance(err, Exception) else err}", file=sys.stderr)

def flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")

def get_json(url, deadline):
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except Exception:
            if i == 2 or time.time() + 3 > deadline:
                raise
            time.sleep(2)

def fetch_gate(now):
    """合約統計 1h，約 175 天。中途失敗或最新一筆太舊就拋出例外（整個來源視為缺漏，不用半套資料）。"""
    end, deadline = int(now.timestamp()), time.time() + FETCH_BUDGET
    cursor, by = end - GATE_DAYS * 86400, {}
    while cursor < end:
        if time.time() > deadline:
            raise TimeoutError("合約統計抓取超過時間上限")
        batch = get_json(f"{GATE_URL}&from={cursor}&limit=900", deadline)
        if not isinstance(batch, list):
            raise ValueError(f"合約統計格式不正確：{str(batch)[:120]}")
        if not batch:
            break
        by.update((int(x["time"]), x) for x in batch)
        last = int(batch[-1]["time"])
        if last <= cursor:
            break
        cursor = last + 3600
        time.sleep(0.12)
    if not by or end - max(by) > 6 * 3600:
        raise ValueError("合約統計沒有最新資料")
    return [by[k] for k in sorted(by)]

def fetch_spot(period, now, max_age):
    d = get_json(SPOT_URL + period, time.time() + FETCH_BUDGET / 2)
    rows = d.get("data") if isinstance(d, dict) and str(d.get("code")) == "0" else None
    if not rows:
        raise ValueError(f"現貨主動買賣 {period} 沒有資料：{str(d)[:120]}")
    if now.timestamp() - max(int(r[0]) for r in rows) / 1000 > max_age:
        raise ValueError(f"現貨主動買賣 {period} 沒有最新資料")
    return rows

def load_spot(now):
    """現貨每日主動買賣差（BTC）。1H 畫近 30 天，1D 只用來估計正常範圍。"""
    if flag("BTC_CARDS_SPOT_FAIL"):
        raise RuntimeError("BTC_CARDS_SPOT_FAIL=1，模擬現貨來源失敗")
    return parse_spot(fetch_spot("1H", now, 6 * 3600), fetch_spot("1D", now, 3 * 86400))

def parse_spot(hourly, days):
    daily = {}
    for r in hourly:
        d = day_of_utc(int(r[0]) // 1000)
        sell, buy = float(r[1]), float(r[2])
        daily[d] = daily.get(d, 0.0) + (buy - sell)
    # 歷史日資料的日期是台北日，只用來估計正常範圍的波動，不拿來畫近 30 天。
    hist = []
    for r in days:
        sell, buy = float(r[1]), float(r[2])
        hist.append((datetime.fromtimestamp(int(r[0]) // 1000, TZ).date(), buy - sell))
    hist.sort()
    return {"daily_btc": daily, "hist_btc": hist}

def parse_perp(rows):
    """合約每日主動買賣差（美元）：張數差 × 每張 BTC × 標記價。"""
    usd = {}
    for r in rows:
        buy, sell = finite(r.get("long_taker_size")), finite(r.get("short_taker_size"))
        px = finite(r.get("mark_price"), True)
        if buy is None or sell is None or px is None:
            continue
        d = day_of_utc(int(r["time"]))
        usd[d] = usd.get(d, 0.0) + (buy - sell) * QUANTO * px
    return {"daily_usd": usd} if usd else None

def load_site(name):
    """onchain/site_data 的日序列 → {日期: 值}（只留有效正值）。"""
    path = next((d / name for d in SITE_DIRS if (d / name).is_file()), SITE_DIRS[0] / name)
    pts = json.loads(path.read_text(encoding="utf-8"))["points"]
    out = {datetime.strptime(p["time"], "%Y-%m-%d").date(): finite(p["value"], True) for p in pts}
    return {d: v for d, v in out.items() if v}

def load_cost(sth, chain, kr):
    if not sth:
        return None
    last_cost = max(sth)
    price = dict(chain)
    for d, v in kr.items():
        if d > last_cost:
            price[d] = v
    # 比值與 σ：價格 ÷ 短期持有者成本，過去 365 日的平均與樣本標準差。
    days = sorted(d for d in sth if d in chain)
    ratio = {d: chain[d] / sth[d] for d in days}
    # 顯示近 12 個月
    view_start = last_cost - timedelta(days=364)
    rows = []
    for d in days:
        if d < view_start or d > last_cost:
            continue
        hist = [ratio[x] for x in days if d - timedelta(days=364) <= x <= d]
        if len(hist) < 90:
            continue
        mu = float(np.mean(hist))
        sd = float(np.std(hist, ddof=1))
        c = sth[d]
        rows.append({
            "day": d, "cost": c, "price": chain[d],
            "mu": mu, "sd": sd,
            "p1": c * (mu + sd), "m1": c * (mu - sd),
            "p2": c * (mu + 2 * sd), "m2": c * (mu - 2 * sd),
        })
    if not rows:
        return None
    price_rows = sorted((d, v) for d, v in price.items() if d >= view_start)
    latest_price_day, latest_price = price_rows[-1]
    latest_cost = sth[last_cost]
    diff = (latest_price / latest_cost - 1) * 100
    return {
        "rows": rows,
        "price": price_rows,
        "last_cost_day": last_cost,
        "latest_cost": latest_cost,
        "latest_price": latest_price,
        "latest_price_day": latest_price_day,
        "diff": diff,
    }

def load_oi(db, now, blocked=()):
    """近 30 天未平倉量：依 VENUES 順序取第一個有最新資料（12 小時內）的交易所，每小時取最後一筆。"""
    end = now.timestamp()
    start = end - 30 * 86400
    con = ro(db)

    def series(src, tf):
        return con.execute("select ts,value from series where src=? and metric='oi_usd' and tf=? and ts>=? and ts<=? order by ts",
                           (src, tf, int(start), int(end))).fetchall()

    def get(venue):
        if venue == "binance":
            return con.execute("select ts,oi_usd from binance where ts>=? and ts<=? order by ts", (int(start), int(end))).fetchall()
        if venue == "gate":
            base = clean(series("gate", "1H"), True)
            for tf in ("4H", "1D"):
                base = fill_same_venue(base, clean(series("gate", tf), True), 4 * 3600)
            return base
        return series(venue, "snap")

    try:
        for venue in VENUES:
            if venue in blocked:
                warn("未平倉量 " + venue, "略過")
                continue
            try:
                rows = clean(get(venue), True)
            except Exception as e:
                warn("未平倉量 " + venue, e)
                continue
            if not rows or end - rows[-1][0] > 12 * 3600:
                warn("未平倉量 " + venue, "無最新資料")
                continue
            buckets = {}
            for t, v in rows:
                buckets[int(t) // 3600] = (t, v)
            rows = [buckets[k] for k in sorted(buckets)]
            return {"venue": venue, "daily": {day_of_utc(t): v for t, v in rows}, "rows": rows}
    finally:
        con.close()
    return None

def load_oi_long(db, now, blocked=()):
    base = load_oi(db, now, blocked=blocked)
    if not base:
        return None
    venue = base["venue"]
    start = int(now.timestamp()) - 160 * 86400
    end = int(now.timestamp())
    con = ro(db)
    try:
        if venue == "binance":
            rows = con.execute("select ts, oi_usd from binance where ts>=? and ts<=? and oi_usd is not null order by ts", (start, end)).fetchall()
        else:
            rows = con.execute("select ts, value from series where src=? and metric='oi_usd' and ts>=? and ts<=? order by ts", (venue, start, end)).fetchall()
    finally:
        con.close()
    daily = {}
    for t, v in rows:
        v = finite(v, True)
        if v is None:
            continue
        daily[datetime.fromtimestamp(t, UTC).date()] = v
    if not daily:
        return base
    base["daily"] = daily
    return base

# ---------- 版型（取自預覽 cards.py） ----------
def dnum(d):
    return mdates.date2num(datetime(d.year, d.month, d.day, tzinfo=UTC))

def new_fig():
    plt.rcParams.update({
        "font.family": ["Noto Sans CJK TC", "DejaVu Sans"],
        "axes.unicode_minus": False,
        "text.color": TEXT,
    })
    fig = plt.figure(figsize=FIG, dpi=DPI, facecolor=BG)
    return fig

def style(ax):
    ax.set_facecolor(BG)
    for s in ax.spines.values():
        s.set_color(GRID)
        s.set_linewidth(0.7)
    ax.grid(axis="y", color=GRID, lw=0.6)
    ax.grid(axis="x", visible=False)
    ax.tick_params(axis="both", labelsize=13, colors=MUTED, length=0, pad=5)

def titles(fig, title, subtitle):
    fig.text(0.045, 0.945, title, fontsize=26, fontweight="bold", color=WHITE, va="top", ha="left")
    fig.text(0.045, 0.865, subtitle, fontsize=14, color=MUTED, va="top", ha="left")

def dot_legend(fig, items, y=0.805):
    handles = []
    for color, label in items:
        marker = "s" if label == "回到正常範圍" else "o"
        hollow = label in ("離開正常範圍", "回到正常範圍", "初估")
        handles.append(Line2D([0], [0], linestyle="none", marker=marker, markersize=7,
                              markerfacecolor="none" if hollow else color,
                              markeredgecolor=color, markeredgewidth=1.2, label=label))
    fig.legend(handles=handles, loc="center left", bbox_to_anchor=(0.039, y), ncol=len(handles),
               frameon=False, fontsize=13, handlelength=0.8, handletextpad=0.45,
               columnspacing=1.3, borderaxespad=0, borderpad=0, labelcolor=TEXT)

def end_label(ax, x, y, text, color, dy=0):
    ax.annotate(
        text, xy=(x, y), xytext=(10, dy), textcoords="offset points",
        ha="left", va="center", fontsize=13, fontweight="bold", color=color,
        bbox=dict(boxstyle="round,pad=0.25", fc="#161b24", ec=color, lw=0.8),
        annotation_clip=False, zorder=8,
    )

def empty(ax, title="暫無資料", reason=None):
    ax.set_facecolor(BG)
    ax.set_xticks([]); ax.set_yticks([])
    for s in ax.spines.values():
        s.set_color(GRID); s.set_linewidth(0.8)
    ax.text(0.5, 0.54 if reason else 0.5, title, transform=ax.transAxes,
            ha="center", va="center", fontsize=28, fontweight="bold", color=TEXT)
    if reason:
        ax.text(0.5, 0.42, reason, transform=ax.transAxes, ha="center", va="center",
                fontsize=15, color=MUTED)

def whale_conclusion(points):
    if not points:
        return "大戶淨部位暫無資料"
    last = points[-1]
    net = last["value"]
    est = last["estimated"]
    side = "" if abs(net) < 300 else ("多" if net > 0 else "空")
    prefix = "初估" if est else ""
    if not side:
        head = f"大戶{prefix}多空大致相當"
    elif abs(net) < 1000:
        head = f"大戶{prefix}略偏{side}"
    elif abs(net) >= 5000:
        head = f"大戶{prefix}大幅偏{side}"
    else:
        head = f"大戶{prefix}仍偏{side}"
    by = {p["day"]: p for p in points}
    prev = None
    for gap in (7, 8, 6, 9, 5):
        p = by.get(last["day"] - timedelta(days=gap))
        if p and p["value"] is not None:
            prev = p
            prev_gap = gap
            break
    if not prev:
        return head
    when = "上週" if prev_gap == 7 else "先前"
    pnet = prev["value"]
    pside = "" if abs(pnet) < 300 else ("多" if pnet > 0 else "空")
    if abs(net - pnet) < 100 or ((not side and not pside)):
        return f"{head}，和{when}差不多"
    if side != pside:
        was = f"偏{pside}" if pside else "多空大致相當"
        return f"{head}，{when}還是{was}"
    delta = abs(net) - abs(pnet)
    ratio = abs(delta) / abs(pnet)
    if ratio < 0.05:
        return f"{head}，和{when}差不多"
    noun = "空單" if side == "空" else "多單"
    if delta < 0:
        change = "少一些" if ratio < 0.20 else "少了不少" if ratio < 0.40 else "少了很多"
        return f"{head}，但{noun}比{when}{change}"
    change = "多一些" if ratio < 0.20 else "多了不少" if ratio < 0.40 else "多了很多"
    return f"{head}，{noun}比{when}{change}"

def sth_conclusion(cost):
    if not cost:
        return "短期持有者成本暫無資料"
    diff = cost["diff"]
    if abs(diff) < 2:
        return "價格接近短期持有者成本"
    if diff < 0:
        return "價格仍在短期持有者成本之下"
    return "價格仍在短期持有者成本之上"

def flow_conclusion(spot_cum, perp_cum, spot_ok, perp_ok, spot_lim=None, perp_lim=None):
    if not spot_ok and not perp_ok:
        return "現貨和合約買賣力道暫無資料"
    def side(v):
        if v is None or not np.isfinite(v):
            return None
        if abs(v) < 1e-9:
            return 0
        return 1 if v > 0 else -1
    s = side(spot_cum) if spot_ok else None
    p = side(perp_cum) if perp_ok else None
    if s not in (None, 0) and spot_lim is not None and abs(spot_cum) < spot_lim:
        s = 0
    if p not in (None, 0) and perp_lim is not None and abs(perp_cum) < perp_lim:
        p = 0
    if s is None and p is None:
        return "現貨和合約買賣力道暫無資料"
    if s is None:
        if p > 0: return "合約近 30 天偏向買"
        if p < 0: return "合約近 30 天偏向賣"
        return "合約近 30 天買賣大致相當"
    if p is None:
        if s > 0: return "現貨近 30 天偏向買"
        if s < 0: return "現貨近 30 天偏向賣"
        return "現貨近 30 天買賣大致相當"
    if s > 0 and p < 0:
        return "現貨在買，合約在賣"
    if s < 0 and p > 0:
        return "合約在買，現貨在賣"
    if s > 0 and p > 0:
        return "現貨和合約近 30 天都偏向買"
    if s < 0 and p < 0:
        return "現貨和合約近 30 天都偏向賣"
    return "現貨和合約近 30 天買賣大致相當"

def whale_paths(x, y, est):
    """淨部位線拆成連續線段，回傳 [(點清單, 顏色, 是否初估)]。
    相鄰兩日都有值才連線，缺漏日一定斷開；任一端是初估就算初估。同色同類的相鄰線段併成一條，虛線才看得出來。"""
    out = []
    for i in range(1, len(x)):
        if not (np.isfinite(y[i-1]) and np.isfinite(y[i])):
            continue
        key = (GREEN if y[i-1] + y[i] >= 0 else RED, bool(est[i-1] or est[i]))
        if out and out[-1][1:] == key and out[-1][0][-1] == (x[i-1], y[i-1]):
            out[-1][0].append((x[i], y[i]))
        else:
            out.append(([(x[i-1], y[i-1]), (x[i], y[i])], *key))
    return out

def draw_whale(points):
    """points 來自 hl_whale_data.load_whale，最新一日一定有值。初估用虛線與空心點，文字寫「初估」。"""
    fig = new_fig()
    title = whale_conclusion(points)
    titles(fig, title, SUB_WHALE)
    items = [(GREEN, "淨多"), (RED, "淨空"), (WHITE, "BTC 價格")]
    if any(p["estimated"] and p["value"] is not None for p in points):
        items.append((TEXT, "初估"))
    dot_legend(fig, items)
    ax = fig.add_axes([0.07, 0.11, 0.78, 0.64])
    style(ax)
    first, last = points[0]["day"], points[-1]
    days = (last["day"] - first).days
    by = {p["day"]: p for p in points}
    rows = [by.get(first + timedelta(days=i)) for i in range(days + 1)]
    x = np.array([dnum(first + timedelta(days=i)) for i in range(days + 1)])
    y = np.array([np.nan if not p or p["value"] is None else p["value"] for p in rows], dtype=float)
    price = np.array([np.nan if not p or p["price"] is None else p["price"] for p in rows], dtype=float)
    est = [bool(p and p["estimated"]) for p in rows]
    pad = max(0.6, days * 0.02)
    ax.set_xlim(x[0] - pad, x[-1] + pad)
    ax.fill_between(x, 0, y, where=y >= 0, interpolate=True, facecolor=GREEN, alpha=0.38, lw=0, zorder=2)
    ax.fill_between(x, 0, y, where=y <= 0, interpolate=True, facecolor=RED, alpha=0.38, lw=0, zorder=2)
    for pts, color, dashed in whale_paths(x, y, est):
        ax.add_collection(LineCollection([pts], colors=[color], linewidths=LW, linestyles="--" if dashed else "-", zorder=3))
    ok = np.isfinite(y)
    for i in np.flatnonzero(ok):
        alone = not (i > 0 and ok[i-1]) and not (i < days and ok[i+1])   # 前後都缺漏的單日連不成線，用點表示
        if alone or (est[i] and i == days):
            color = GREEN if y[i] >= 0 else RED
            ax.scatter([x[i]], [y[i]], s=16, facecolors=BG if est[i] else color, edgecolors=color, linewidths=1.0, zorder=6)
    lo, hi = min(0, float(y[ok].min())), max(0, float(y[ok].max()))
    pad = (hi - lo) * 0.12 or 1
    ax.set_ylim(lo - pad, hi + pad)
    ax.axhline(0, color="#d5dbe6", lw=LW, ls="--", zorder=1)
    ax.yaxis.set_major_locator(MaxNLocator(6))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    if days == 0:
        ax.set_xticks([x[0]])
    else:
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=7, tz=UTC))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y/%m" if days > 180 else "%m/%d", tz=UTC))
    vals = price[np.isfinite(price)]
    if len(vals):
        rax = ax.twinx()
        for s in rax.spines.values():
            s.set_visible(False)
        rax.plot(x, price, color=WHITE, lw=LW, zorder=5)
        pad = (vals.max() - vals.min()) * 0.12 or 1000
        lo, hi = vals.min() - pad, vals.max() + pad
        rax.set_ylim(lo, hi)
        # 線尾標籤蓋在右軸刻度的位置，會重疊的刻度不畫
        b, t = ax.get_ylim()
        at = (y[-1] - b) / (t - b)
        rax.yaxis.set_major_locator(FixedLocator([v for v in MaxNLocator(5).tick_values(lo, hi) if lo <= v <= hi and abs((v - lo) / (hi - lo) - at) > 0.055]))
        rax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v/1000:,.0f}K"))
        rax.tick_params(axis="y", labelsize=13, colors=WHITE, length=0, pad=5)
    v = last["value"]
    end_label(ax, x[-1], y[-1], ("初估 " if last["estimated"] else "") + f"{v:+,.0f} BTC", GREEN if v > 0 else RED if v < 0 else TEXT)
    return fig, title

def draw_sth(cost):
    fig = new_fig()
    title = sth_conclusion(cost)
    titles(fig, title, SUB_STH)
    if not cost:
        ax = fig.add_axes([0.07, 0.10, 0.86, 0.64])
        empty(ax, "暫無資料", "沒有短期持有者成本資料")
        return fig, title
    dot_legend(fig, [(WHITE, "BTC 價格"), (COST, "短期持有者成本"), (COST, "常見區間"), ("#8a7040", "極端區間")])
    ax = fig.add_axes([0.07, 0.11, 0.78, 0.64])
    style(ax)
    rows = cost["rows"]
    x = [dnum(r["day"]) for r in rows]
    ax.fill_between(x, [r["m2"] for r in rows], [r["p2"] for r in rows], color=COST, alpha=0.08, lw=0, zorder=1)
    ax.fill_between(x, [r["m1"] for r in rows], [r["p1"] for r in rows], color=COST, alpha=0.16, lw=0, zorder=2)
    for key in ("p2", "m2", "p1", "m1"):
        ax.plot(x, [r[key] for r in rows], color=COST, lw=LW_BAND, alpha=0.8, zorder=3)
    ax.plot(x, [r["cost"] for r in rows], color=COST, lw=LW, zorder=4)
    px = [dnum(d) for d, _ in cost["price"]]
    py = [v for _, v in cost["price"]]
    ax.plot(px, py, color=WHITE, lw=LW, zorder=5)
    vals = py + [r["p2"] for r in rows] + [r["m2"] for r in rows]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.08
    ax.set_ylim(lo - pad, hi + pad)
    ax.set_xlim(min(px) - 3, max(px) + 3)
    ax.yaxis.set_major_locator(MaxNLocator(5))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v/1000:,.0f}K"))
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=7, tz=UTC))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y/%m", tz=UTC))
    ax.annotate(
        f"BTC {py[-1]:,.0f}", xy=(px[-1], py[-1]), xytext=(-8, -16), textcoords="offset points",
        ha="right", va="top", fontsize=13, fontweight="bold", color=WHITE,
        bbox=dict(boxstyle="round,pad=0.25", fc="#161b24", ec=WHITE, lw=0.8), zorder=8,
    )
    ax.annotate(
        f"成本 {rows[-1]['cost']:,.0f}", xy=(x[-1], rows[-1]["cost"]), xytext=(-8, 14), textcoords="offset points",
        ha="right", va="bottom", fontsize=13, fontweight="bold", color=COST,
        bbox=dict(boxstyle="round,pad=0.25", fc="#161b24", ec=COST, lw=0.8), zorder=8,
    )
    diff = cost["diff"]
    word = "高" if diff > 0 else "低" if diff < 0 else "接近"
    note = "現價接近成本" if word == "接近" else f"現價比成本{word} {abs(diff):.1f}%"
    fig.text(0.955, 0.805, note, fontsize=14, fontweight="bold", color=WHITE, ha="right", va="center")
    fig.text(0.045, 0.035, f"成本畫到 {cost['last_cost_day']:%m/%d}｜價格畫到 {cost['latest_price_day']:%m/%d}",
             fontsize=12, color=MUTED, va="bottom")
    return fig, title

def daily_usd(series_btc, price_by_day):
    out = {}
    for d, v in series_btc.items():
        px = price_by_day.get(d)
        if px:
            out[d] = v * px
    return out

def range_state(v, lo, hi):
    if not (np.isfinite(v) and np.isfinite(lo) and np.isfinite(hi)):
        return None
    if v < lo: return -1
    if v > hi: return 1
    return 0

def mark_transitions(ax, x, y, lo, hi, color, previous=None):
    """只標剛離開或剛回到正常範圍的點；回到範圍用同色方點。"""
    prev = previous
    marked = []
    for i, (a, b, l, h) in enumerate(zip(x, y, lo, hi)):
        state = range_state(b, l, h)
        if state is None:
            continue
        if prev is None:
            changed = state != 0
        else:
            changed = state != prev
        if changed:
            if state != 0:
                ax.scatter([a], [b], s=42, marker="o", facecolors=BG, edgecolors=color, linewidths=1.1, zorder=6)
            else:
                ax.scatter([a], [b], s=30, marker="s", facecolors=BG, edgecolors=color, linewidths=1.1, zorder=6)
            marked.append(i)
        prev = state
    return marked

def oi_change_band(hist, days):
    """以前 90 天的 7 日變化率平均與標準差，換算成當天未平倉量的正常範圍。"""
    changes = {}
    for d, v in hist.items():
        base = hist.get(d - timedelta(days=7))
        if base:
            changes[d] = v / base - 1
    mu, sd = rolling_band_daily(changes, days)
    lo, hi, actual = [], [], []
    for d, m, sdev in zip(days, mu, sd):
        base = hist.get(d - timedelta(days=7))
        v = hist.get(d)
        if base and np.isfinite(m) and np.isfinite(sdev):
            lo.append(base * (1 + m - sdev) / 1e9)
            hi.append(base * (1 + m + sdev) / 1e9)
        else:
            lo.append(np.nan); hi.append(np.nan)
        actual.append(v / base - 1 if base and v else np.nan)
    return np.array(lo), np.array(hi), np.array(actual)

def draw_flow(spot, perp, oi, price_by_day, now):
    fig = new_fig()
    end = now.astimezone(UTC).date()
    days = window_days(end, 30)
    x = np.array([dnum(d) for d in days])

    spot_daily = daily_usd(spot["daily_btc"], price_by_day) if spot else {}
    perp_daily = dict(perp["daily_usd"]) if perp else {}
    spot_cum = cumulative(days, spot_daily) if spot else np.array([])
    perp_cum = cumulative(days, perp_daily) if perp else np.array([])
    spot_last = next((v for v in reversed(spot_cum) if np.isfinite(v)), None) if len(spot_cum) else None
    perp_last = next((v for v in reversed(perp_cum) if np.isfinite(v)), None) if len(perp_cum) else None
    def noise(daily):
        vals = [daily[d] for d in days if d in daily]
        if len(vals) < 10:
            return None
        return float(np.sqrt(len(vals)) * np.std(vals, ddof=1))
    title = flow_conclusion(spot_last, perp_last, bool(spot), bool(perp), noise(spot_daily), noise(perp_daily))
    titles(fig, title, SUB_FLOW)

    if not spot and not perp and not oi:
        ax = fig.add_axes([0.07, 0.10, 0.86, 0.64])
        empty(ax, "暫無資料", "現貨、合約和未平倉量都沒有可用資料")
        return fig, title, {"spot_cum": None, "perp_cum": None}

    items = []
    if spot: items.append((SPOT, "現貨"))
    if perp: items.append((PERP, "合約"))
    if oi: items.append((OI, "未平倉量"))
    items.extend([(TEXT, "離開正常範圍")])
    if spot or perp or oi:
        items.append((TEXT, "回到正常範圍"))
    dot_legend(fig, items)

    ax = fig.add_axes([0.07, 0.40, 0.78, 0.34])
    style(ax)
    drew = False

    def add(daily, hist, color, name):
        nonlocal drew
        if not daily:
            return None
        y = np.array([daily.get(d, np.nan) for d in days], dtype=float)
        if not np.isfinite(y).any():
            return None
        mu, sd = rolling_band_daily(hist, days)
        lo, hi = mu - sd, mu + sd
        ax.fill_between(x, lo, hi, color=color, alpha=0.12, lw=0, zorder=1)
        ax.plot(x, lo, color=color, lw=LW_BAND, alpha=0.75, zorder=2)
        ax.plot(x, hi, color=color, lw=LW_BAND, alpha=0.75, zorder=2)
        ax.plot(x, y, color=color, lw=LW, zorder=4)
        prev_day = days[0] - timedelta(days=1)
        pm, psd = rolling_band_daily(hist, [prev_day])
        previous = range_state(hist.get(prev_day, np.nan), (pm-psd)[0], (pm+psd)[0])
        mark_transitions(ax, x, y, lo, hi, color, previous)
        last = next((v for v in reversed(y) if np.isfinite(v)), None)
        if last is not None:
            end_label(ax, x[-1], last, f"{name} {last/1e8:+,.1f} 億", color, dy=12 if name == "現貨" else -12)
        drew = True
        return last

    spot_hist = {}
    if spot:
        for d, v in spot["hist_btc"]:
            px = price_by_day.get(d)
            if px:
                spot_hist[d] = v * px
    add(spot_daily, spot_hist, SPOT, "現貨")
    add(perp_daily, perp_daily, PERP, "合約")
    if not drew:
        empty(ax, "暫無資料", "現貨和合約買賣力道都沒有可用資料")
    else:
        if not spot:
            ax.text(0.01, 0.94, "現貨暫無資料", transform=ax.transAxes, color=MUTED, fontsize=13, va="top")
        if not perp:
            ax.text(0.01, 0.82, "合約暫無資料", transform=ax.transAxes, color=MUTED, fontsize=13, va="top")
        ax.axhline(0, color="#d5dbe6", lw=LW, zorder=1)
        ax.set_xlim(x[0] - 0.6, x[-1] + 0.6)
        ax.yaxis.set_major_locator(MaxNLocator(4))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v/1e8:,.0f}"))
        ax.set_ylabel("億美元", fontsize=12, color=MUTED)
        ax.tick_params(axis="x", labelbottom=False)
        ax.set_xticks([dnum(d) for d in days[1::5]])

    ax2 = fig.add_axes([0.07, 0.10, 0.78, 0.24])
    style(ax2)
    if not oi:
        empty(ax2, "未平倉量暫無資料")
    else:
        hist = oi["daily"]
        y = np.array([hist.get(d, np.nan) for d in days], dtype=float) / 1e9
        lo, hi, changes = oi_change_band(hist, days)
        ax2.fill_between(x, lo, hi, color=OI, alpha=0.16, lw=0, zorder=1)
        ax2.plot(x, lo, color=OI, lw=LW_BAND, alpha=0.8, zorder=2)
        ax2.plot(x, hi, color=OI, lw=LW_BAND, alpha=0.8, zorder=2)
        ax2.plot(x, y, color=OI, lw=LW, zorder=4)
        prev_day = days[0] - timedelta(days=1)
        pl, ph, _ = oi_change_band(hist, [prev_day])
        previous = range_state(hist.get(prev_day, np.nan) / 1e9, pl[0], ph[0])
        oi_marks = mark_transitions(ax2, x, y, lo, hi, WHITE, previous)
        last = next((v for v in reversed(y) if np.isfinite(v)), None)
        latest_i = next((i for i in range(len(y)-1, -1, -1) if np.isfinite(y[i])), None)
        oi_note = "未平倉量：色帶為近 90 天常見的 7 日變化幅度"
        if latest_i is not None:
            state = range_state(y[latest_i], lo[latest_i], hi[latest_i])
            if state == -1:
                oi_note += "｜最新 7 日變化低於正常範圍"
            elif state == 1:
                oi_note += "｜最新 7 日變化高於正常範圍"
            elif state == 0:
                oi_note += "｜最新 7 日變化在正常範圍內"
        ax2.text(0, 1.04, oi_note, transform=ax2.transAxes, ha="left", va="bottom", fontsize=13, color=TEXT)
        if last is not None:
            end_label(ax2, x[-1], last, f"{last*10:,.1f} 億美元", OI)
        vals = np.concatenate([y[np.isfinite(y)], lo[np.isfinite(lo)], hi[np.isfinite(hi)]])
        if len(vals):
            pad = (vals.max() - vals.min()) * 0.14 or 0.2
            ax2.set_ylim(vals.min() - pad, vals.max() + pad)
        ax2.yaxis.set_major_locator(MaxNLocator(4))
        ax2.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v*10:,.0f}"))
        ax2.set_ylabel("億美元", fontsize=12, color=MUTED)
    ax2.set_xlim(x[0] - 0.6, x[-1] + 0.6)
    ax2.set_xticks([dnum(d) for d in days[1::5]])
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d", tz=UTC))
    return fig, title, {"spot_cum": spot_last, "perp_cum": perp_last, "oi": oi["venue"] if oi else None}

def save(fig, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, format="png", facecolor=BG, dpi=DPI, metadata={"Software": "4dan"})
    plt.close(fig)

# ---------- 組合 ----------
def attempt(name, fn, default=None):
    """任何來源失敗都只算該來源缺漏。"""
    try:
        return fn()
    except Exception as e:
        warn(name, e)
        return default

def load_all(now, skip=()):
    blocked = tuple(skip) + (("binance",) if flag("BTC_CARDS_BLOCK_BINANCE") else ())
    kr = attempt("現價日線", lambda: kraken_daily(DB), {})
    chain = attempt("鏈上價格", lambda: load_site("btc-daily.json"), {})
    price = {**chain, **kr}
    cost = attempt("短期持有者成本", lambda: load_cost(load_site("bv-sth-realized.json"), chain, kr))
    spot = attempt("現貨", lambda: load_spot(now))
    if spot and not any(d in price for d in spot["daily_btc"]):
        warn("現貨", "沒有可換算美元的價格")
        spot = None
    perp = attempt("合約", lambda: parse_perp(fetch_gate(now)))
    oi = attempt("未平倉量", lambda: load_oi_long(DB, now, blocked))
    return cost, spot, perp, oi, price

def build(stamp, out_dir, now=None, skip=(), whale=None):
    """產生大戶卡（whale 有可用資料時）與另外兩張卡，回傳描述清單；order 依實際有的卡從 1 起算。單張畫圖出錯就改畫該張的「暫無資料」版；連那樣都失敗才略過該張。"""
    now = now or datetime.now(UTC)
    cost, spot, perp, oi, price = load_all(now, skip)
    specs = (
        ("card_sth", SUB_STH, lambda: draw_sth(cost), lambda: draw_sth(None)),
        ("card_flow", SUB_FLOW, lambda: draw_flow(spot, perp, oi, price, now), lambda: draw_flow(None, None, None, {}, now)),
    )
    cards = []
    if whale is not None:   # 大戶卡沒有「暫無資料」版：資料或繪圖失敗就不放
        path = Path(out_dir) / f"btc_card_whale_{stamp}.png"
        try:
            points, reason = hl_whale_data.load_whale(whale, now)
            if reason: raise ValueError(reason)
            fig, title = draw_whale(points)
            save(fig, path)
            cards.append({"id": "card_whale", "title": title, "subtitle": SUB_WHALE, "image": str(path), "order": 1})
        except Exception as e:
            plt.close("all")
            print(f"PARTIAL 大戶卡沒有產生：{type(e).__name__}: {e}", file=sys.stderr)
    for order, (cid, subtitle, draw, blank) in enumerate(specs, len(cards) + 1):
        path = Path(out_dir) / f"btc_{cid}_{stamp}.png"
        for fn in (draw, blank):
            try:
                fig, title = fn()[:2]
                save(fig, path)
                cards.append({"id": cid, "title": title, "subtitle": subtitle, "image": str(path), "order": order})
                break
            except Exception as e:
                plt.close("all")
                warn(f"{cid} 繪圖", e)
                traceback.print_exc()
    print("CARDS_SOURCES", json.dumps({"cost": bool(cost), "spot": bool(spot), "perp": bool(perp), "oi": oi["venue"] if oi else None}), file=sys.stderr)
    return cards

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stamp", required=True)
    ap.add_argument("--out-dir", default=str(ROOT / "out" / "publish"))
    ap.add_argument("--skip-venue", action="append", default=[], choices=VENUES, help="未平倉量不使用這個交易所（備援的 Binance 歷史不足 90 天）")
    ap.add_argument("--whale-stdin", action="store_true", help="從 stdin 讀大戶淨部位 JSON，多產一張 card_whale")
    a = ap.parse_args()
    whale = attempt("大戶資料", lambda: json.load(sys.stdin), {}) if a.whale_stdin else None
    print("CARDS_JSON " + json.dumps(build(a.stamp, os.path.abspath(a.out_dir), skip=a.skip_venue, whale=whale), ensure_ascii=False))

if __name__ == "__main__":
    main()
