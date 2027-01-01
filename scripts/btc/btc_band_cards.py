"""/btc 的兩張新卡：鏈上關鍵價位（card_onchain_levels）、牛市支撐帶（card_bull_support）。

由 btc_cards.py 在新卡開關開啟時載入。算法、畫法、結論與文字照 2027-01-01 核准的預覽，不要在這裡重新設計。
鏈上關鍵價位只讀 onchain/site_data；牛市支撐帶只用 Binance 日線（spot_klines.py 的兩個 Binance 站台），不用其他交易所代替。
資料不合格一律丟例外，由 btc_cards.py 寫 stderr 並改畫 blank()。
"""
import json, math, re, sys
from datetime import date, datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.text import Text
from matplotlib.ticker import FixedLocator, FuncFormatter, MaxNLocator

ROOT = Path(__file__).resolve().parent
# 與 btc_cards.SITE_DIRS 相同：主程式在 ROOT/onchain，備援 repo 的 onchain 與 scripts/btc 並列
SITE_DIRS = (ROOT / "onchain" / "site_data", ROOT.parent / "onchain" / "site_data")


# ---------- 樣式（沿用 btc_cards.py 的顏色與尺寸；字與線刻意放大） ----------
DPI, FIG = 150, (12.8, 7.2)                         # 1920×1080
BG, TEXT, MUTED, GRID, WHITE = "#0e1117", "#e8eaed", "#a7adb8", "#2a2f3a", "#FFFFFF"
GOLD, BLUE, LABEL_BG = "#f0b429", "#6d8ef0", "#161b24"
BAND2 = "#9aa7c4"                                   # 牛市支撐帶的填色
FS_TITLE, FS_TITLE_MIN, FS_SUB, FS_LEGEND, FS_TICK, FS_LABEL, FS_FOOT = 34, 30, 19, 20, 19, 20, 18
LW_PRICE, LW_LINE, LW_EDGE = 2.4, 2.0, 1.1
LEFT, RIGHT = 0.045, 0.955
AXES = [0.100, 0.135, 0.735, 0.580]

NAME_LEVELS, NAME_BULL = "鏈上關鍵價位", "牛市支撐帶"
SUB_LEVELS = "短期成本是近期買家的平均買價，長期成本是持有較久者的平均買價，平衡價常用來看跌勢底部"
SUB_BULL = "兩條週均線圍成的色帶，常用來觀察牛市的支撐還在不在"

# ---------- 規則參數 ----------
SHOW_DAYS = 365
SMA_N, EMA_N, SHOW_WEEKS, WARMUP_WEEKS = 20, 21, 52, 40
DAY_MS = 86400000
UTC = timezone.utc
LOCAL = timezone(timedelta(hours=8))
FLAT_4W = 0.03      # 近 4 週持平


class DataError(RuntimeError):
    pass


def need(ok, msg):
    if not ok:
        raise DataError(msg)


# ---------- 鏈上關鍵價位 ----------
LEVELS = (
    ("sth", "bv-sth-realized", "短期成本", GOLD),
    ("lth", "bv-lth-realized", "長期成本", "#c084fc"),
    ("balanced", "bv-top-balanced", "平衡價", "#34C77B"),
)


def load_site(name):
    """{日期: 值}，只留有限值。"""
    out = {}
    path = next((d / f"{name}.json" for d in SITE_DIRS if (d / f"{name}.json").is_file()), SITE_DIRS[0] / f"{name}.json")
    for p in json.loads(path.read_text(encoding="utf-8"))["points"]:
        v = p["value"]
        if v is None or isinstance(v, bool) or not math.isfinite(float(v)):
            continue
        out[date.fromisoformat(p["time"])] = float(v)
    need(out, f"{name} 沒有有效資料")
    return out


def load_levels():
    """四條線都停在共同的最後更新日，不補值、不外推。"""
    names = {"price": "btc-daily", **{key: name for key, name, _, _ in LEVELS}}
    s = {key: load_site(name) for key, name in names.items()}
    last = min(max(x) for x in s.values())
    days = [last - timedelta(days=i) for i in range(SHOW_DAYS - 1, -1, -1)]
    for d in days:
        for key in s:
            need(d in s[key] and s[key][d] > 0, f"顯示期間缺值：{names[key]} {d}")
    out = {key: np.array([s[key][d] for d in days], dtype=float) for key in s}
    out.update(days=days, last=last, last_dates={names[key]: str(max(s[key])) for key in s})
    return out


# ---------- 牛市支撐帶的資料 ----------
def fetch_days():
    """Binance 公開日線，兩個站台依序試。回傳 (bars, now_ms, weekly 函式)。
    直接指定站台、不用 get_set()：get_set() 最後會改用 Bitstamp，而用環境變數停用它會影響同程序的其他呼叫端。"""
    import spot_klines
    errs = []
    for source in spot_klines.BINANCE:
        try:
            bars, now = spot_klines._load(source, "1d", 998)[:2]
            print(f"SPOT_KLINE source={source} interval=1d", file=sys.stderr)
            return bars, now, spot_klines.weekly
        except Exception as e:
            errs.append(f"{source}: {type(e).__name__}: {e}")
    raise DataError("沒有 Binance 日線：" + "；".join(errs))


def check_days(bars, now):
    need(bars, "沒有日線")
    for b in bars:
        need(all(math.isfinite(x) and x > 0 for x in b[1:5]), f"日線價格不是有限正數：{b[0]}")
        need(b[0] % DAY_MS == 0, f"日線開盤時間不在日界：{b[0]}")
    for a, b in zip(bars, bars[1:]):
        need(b[0] - a[0] == DAY_MS, f"日線不連續或重複：{a[0]} → {b[0]}")
    need(bars[-1][0] <= now < bars[-1][0] + 2 * DAY_MS, "日線太舊")


def day_of(ms):
    return datetime.fromtimestamp(ms / 1000, UTC).date()


def sma(v, n):
    return [None if i + 1 < n else math.fsum(v[i + 1 - n:i + 1]) / n for i in range(len(v))]


def ema(v, n):
    out, a = [None] * len(v), 2 / (n + 1)
    if len(v) >= n:
        out[n - 1] = math.fsum(v[:n]) / n
        for i in range(n, len(v)):
            out[i] = a * v[i] + (1 - a) * out[i - 1]
    return out


def load_bull():
    bars, now, weekly = fetch_days()
    check_days(bars, now)
    weeks = weekly(bars)
    for a, b in zip(weeks, weeks[1:]):
        need(b[0] - a[0] == 7 * DAY_MS, "週線不連續")
    close = [w[4] for w in weeks]
    s, e = sma(close, SMA_N), ema(close, EMA_N)
    k = len(weeks) - SHOW_WEEKS
    need(k >= WARMUP_WEEKS, f"顯示前只有 {k} 週，不足 {WARMUP_WEEKS}")
    unfinished = weeks[-1][6] >= now
    last_day = day_of(bars[-1][0])
    wx = [day_of(w[6]) for w in weeks]              # 該週週日
    if unfinished:
        wx[-1] = last_day
    dd = [(day_of(b[0]), b[4]) for b in bars if day_of(b[0]) >= wx[k]]
    # 最新一根若還沒收，價格時間＝取得時間；已收完則是它的收盤時間
    px_ms = min(now, bars[-1][6] + 1)
    return {"bars": bars, "now": now, "weeks": weeks, "close": close, "sma_all": s, "ema_all": e, "k": k,
            "wx": wx[k:], "wc": np.array(close[k:]), "sma": np.array(s[k:], float), "ema": np.array(e[k:], float),
            "dx": [d for d, _ in dd], "dc": np.array([c for _, c in dd]), "unfinished": unfinished,
            "price_time": datetime.fromtimestamp(px_ms / 1000, LOCAL), "last_day": last_day}


# ---------- 結論（只看走勢，不寫數字） ----------
def side(p, lo, hi):
    """-1 帶下、0 帶內（含剛好等於邊界）、1 帶上。"""
    return -1 if p < lo else 1 if p > hi else 0


def trend(now, before, flat):
    r = now / before - 1
    return 0 if abs(r) < flat else 1 if r > 0 else -1


def turns(states):
    """(變動次數, 最近一次變動前的狀態)。"""
    idx = [i for i in range(1, len(states)) if states[i] != states[i - 1]]
    return len(idx), (states[idx[-1] - 1] if idx else None)


def join_names(names):
    if len(names) <= 1:
        return "".join(names)
    return "、".join(names[:-1]) + "和" + names[-1]


def conclude_levels(price, sth, lth, balanced):
    """依最後一天的價格，和短期成本、長期成本、平衡價逐一比較。"""
    groups = {"下方": [], "上方": [], "等於": []}
    for name, value in (("短期成本", sth), ("長期成本", lth), ("平衡價", balanced)):
        if price < value:
            groups["下方"].append(name)
        elif price > value:
            groups["上方"].append(name)
        else:
            groups["等於"].append(name)
    parts = []
    if groups["下方"]:
        parts.append("低於" + join_names(groups["下方"]))
    if groups["上方"]:
        parts.append("高於" + join_names(groups["上方"]))
    if groups["等於"]:
        parts.append("等於" + join_names(groups["等於"]))
    return "價格" + "，".join(parts)


def conclude_bull(close, a, b, unfinished):
    """看最新一週，並和 4 週前比較；a、b 是兩條均線。"""
    close, a, b = (list(map(float, x[-5:])) for x in (close, a, b))
    lo, hi = [min(x) for x in zip(a, b)], [max(x) for x in zip(a, b)]
    st = [side(p, l, h) for p, l, h in zip(close, lo, hi)]
    now, (n, prev) = st[-1], turns(st)
    way = trend(close[-1], close[0], FLAT_4W)
    if n >= 3:
        return "BTC 近期在牛市支撐帶附近來回"
    if st[-1] != st[-2]:
        when = "本週暫時" if unfinished else "剛"
        what = {1: "站上牛市支撐帶", -1: "跌破牛市支撐帶",
                0: "回升到牛市支撐帶內" if prev == -1 else "回落到牛市支撐帶內"}[now]
        return f"BTC {when}{what}"
    if n:
        return {1: "BTC 近期站上牛市支撐帶，目前守在上方", -1: "BTC 近期跌破牛市支撐帶，還沒站回",
                0: f"BTC 近期{'回升' if prev == -1 else '回落'}到牛市支撐帶內"}[now]
    tail = {1: "近期回升", 0: "近期變化不大", -1: "近期回落"}[way]
    if now == 1:
        return "BTC 仍在牛市支撐帶上方，" + ("近期續漲" if way == 1 else tail)
    if now == -1:
        return "BTC 仍在牛市支撐帶下方，" + ("近期續跌" if way == -1 else tail)
    spot = "偏低" if close[-1] < (lo[-1] + hi[-1]) / 2 else "偏高"
    return f"BTC 在牛市支撐帶內{spot}處，{tail}"


# ---------- 版型 ----------
def num(d):
    return mdates.date2num(datetime(d.year, d.month, d.day, tzinfo=UTC))


def new_card(title, name, subtitle, footer):
    plt.rcParams.update({"font.family": ["Noto Sans CJK TC", "DejaVu Sans"], "axes.unicode_minus": False, "text.color": TEXT})
    fig = plt.figure(figsize=FIG, dpi=DPI, facecolor=BG)
    r = fig.canvas.get_renderer()
    tag = fig.text(RIGHT, 0.930, name, fontsize=FS_LEGEND, fontweight="bold", color=MUTED, va="top", ha="right")
    head = fig.text(LEFT, 0.950, title, fontsize=FS_TITLE, fontweight="bold", color=WHITE, va="top", ha="left")
    room = tag.get_window_extent(r).x0 - 40
    if name == NAME_LEVELS:
        head.set_fontsize(FS_TITLE_MIN)
        if head.get_window_extent(r).x1 > room:
            tag.set_position((RIGHT, 0.765))
            tag.set_va("center")
            room = RIGHT * fig.bbox.width
    for size in range(FS_TITLE, FS_TITLE_MIN - 1, -1):
        head.set_fontsize(size)
        if head.get_window_extent(r).x1 <= room:
            break
    else:
        raise DataError(f"標題太長：{title}")
    fig.text(LEFT, 0.852, subtitle, fontsize=FS_SUB, color=MUTED, va="top", ha="left")
    fig.text(LEFT, 0.030, footer, fontsize=FS_FOOT, color=MUTED, va="bottom", ha="left")
    ax = fig.add_axes(AXES)
    ax.set_facecolor(BG)
    for sp in ax.spines.values():
        sp.set_color(GRID); sp.set_linewidth(0.8)
    ax.grid(axis="y", color=GRID, lw=0.7)
    ax.set_axisbelow(True)
    ax.tick_params(axis="both", labelsize=FS_TICK, colors=MUTED, length=0, pad=8)
    return fig, ax


def legend(fig, items):
    hs = [Patch(facecolor=c, alpha=a, label=t) if kind == "band" else Line2D([0], [0], color=c, lw=4, label=t)
          for kind, c, a, t in items]
    fig.legend(handles=hs, loc="center left", bbox_to_anchor=(LEFT, 0.765), ncol=len(hs), frameon=False,
               fontsize=FS_LEGEND, handlelength=1.3, handletextpad=0.5, columnspacing=1.6,
               borderaxespad=0, borderpad=0, labelcolor=TEXT)


def scale(ax, first, last, values, months, reserved=()):
    lo, hi = float(np.min(values)), float(np.max(values))
    pad = (hi - lo) * 0.07
    ax.set_ylim(lo - pad, hi + pad)
    b, t = ax.get_ylim()
    ax.yaxis.set_major_locator(FixedLocator([v for v in MaxNLocator(5, steps=[1, 2, 2.5, 5, 10]).tick_values(b, t) if b <= v <= t]))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    a, z = num(first), num(last)
    ax.set_xlim(a - (z - a) * 0.01, z + (z - a) * 0.01)
    ticks = [d for d in (date(y, m, 1) for y in range(first.year, last.year + 1) for m in months) if first <= d <= last]
    used = set(reserved)
    adjusted = []
    for d in ticks:
        label = f"{d:%m/%d}"
        if label in used:
            choices = [d + timedelta(days=k) for k in (7, -7, 14, -14)]
            choice = next((c for c in choices if first <= c <= last and f"{c:%m/%d}" not in used
                           and all(abs((c-o).days) >= 20 for o in ticks if o != d)), None)
            if choice is None:
                continue
            d = choice
            label = f"{d:%m/%d}"
        used.add(label)
        adjusted.append(d)
    ticks = adjusted
    ax.xaxis.set_major_locator(FixedLocator([num(d) for d in ticks]))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d", tz=UTC))
    return ticks


def spread(ys, gap, lo, hi):
    """把標籤中心推開到至少 gap，盡量靠近原位置（保序回歸），並收在 lo～hi。"""
    order = sorted(range(len(ys)), key=lambda i: ys[i])
    blocks = []
    for rank, i in enumerate(order):
        blocks.append([ys[i] - rank * gap, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            v, w = blocks.pop()
            blocks[-1] = [(blocks[-1][0] * blocks[-1][1] + v * w) / (blocks[-1][1] + w), blocks[-1][1] + w]
    flat = [v for v, w in blocks for _ in range(w)]
    top = hi - (len(ys) - 1) * gap
    out = [0.0] * len(ys)
    for rank, i in enumerate(order):
        out[i] = min(max(flat[rank], lo), top) + rank * gap
    return out


def end_labels(fig, ax, x, items):
    """線尾數值放在圖框右側，太近時推開並用細線連回線尾。items = [(y, 文字, 顏色)]"""
    W, H = fig.canvas.get_width_height()
    box = ax.get_window_extent()
    px = [ax.transData.transform((x, y)) for y, _, _ in items]
    ys = spread([p[1] for p in px], 74, box.y0 + 33, box.y1 - 33)   # 標籤框高約 64 px
    lx = box.x1 + 34
    for (xe, ye), cy, (_, text, color) in zip(px, ys, items):
        fig.add_artist(Line2D([xe / W, (box.x1 + 8) / W, (lx - 10) / W], [ye / H, ye / H, cy / H], color=color, lw=1.2, alpha=0.8))
        fig.text(lx / W, cy / H, text, fontsize=FS_LABEL, fontweight="bold", color=color, ha="left", va="center_baseline",
                 bbox=dict(boxstyle="round,pad=0.22", fc=LABEL_BG, ec=color, lw=1.0))


def draw_levels(s):
    title = conclude_levels(float(s["price"][-1]), float(s["sth"][-1]), float(s["lth"][-1]), float(s["balanced"][-1]))
    footer = f"BTC 價格與三條線都畫到 {s['last']:%m/%d}"
    fig, ax = new_card(title, NAME_LEVELS, SUB_LEVELS, footer)
    legend(fig, [("line", WHITE, 1, "BTC 價格")] + [("line", color, 1, name) for _, _, name, color in LEVELS])
    x = [num(d) for d in s["days"]]
    for key, _, _, color in LEVELS:
        ax.plot(x, s[key], color=color, lw=LW_LINE, zorder=4)
    ax.plot(x, s["price"], color=WHITE, lw=LW_PRICE, zorder=5, solid_joinstyle="round")
    ticks = scale(ax, s["days"][0], s["last"], np.concatenate([s["price"]] + [s[key] for key, _, _, _ in LEVELS]),
                  (2, 4, 6, 8, 10, 12), (f"{s['last']:%m/%d}",))
    items = [(float(s[key][-1]), f"{name} {s[key][-1]:,.0f}", color) for key, _, name, color in LEVELS]
    items.append((float(s["price"][-1]), f"BTC {s['price'][-1]:,.0f}", WHITE))

    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    W, H = fig.canvas.get_width_height()
    widths = []
    for _, text, color in items:
        t = fig.text(0, 0, text, fontsize=18.5, fontweight="bold")
        widths.append(t.get_window_extent(r).width)
        t.remove()
    label_w = max(widths)
    right = (W - W * (1 - RIGHT) - label_w - 48) / W
    ax.set_position([AXES[0], AXES[1], right - AXES[0], AXES[3]])
    box = ax.get_window_extent()
    px = [ax.transData.transform((x[-1], y)) for y, _, _ in items]
    ys = spread([q[1] for q in px], 74, box.y0 + 33, box.y1 - 33)
    lx = box.x1 + 34
    for (xe, ye), cy, (_, text, color) in zip(px, ys, items):
        fig.add_artist(Line2D([xe / W, (box.x1 + 8) / W, (lx - 10) / W], [ye / H, ye / H, cy / H],
                              color=color, lw=1.2, alpha=0.8))
        fig.text(lx / W, cy / H, text, fontsize=18.5, fontweight="bold", color=color, ha="left", va="center_baseline",
                 bbox=dict(boxstyle="round,pad=0.22", fc=LABEL_BG, ec=color, lw=1.0))
    return fig, ax, title, ticks


def draw_bull(b):
    title = conclude_bull(b["wc"], b["sma"], b["ema"], b["unfinished"])
    foot = ("本週尚未結束，" if b["unfinished"] else "") + f"價格到 {b['price_time']:%m/%d %H:%M}"
    fig, ax = new_card(title, NAME_BULL, SUB_BULL, foot)
    legend(fig, [("line", WHITE, 1, "BTC 價格"), ("line", GOLD, 1, f"{SMA_N} 週均線"), ("line", BLUE, 1, f"{EMA_N} 週指數均線")])
    wx, dx = [num(d) for d in b["wx"]], [num(d) for d in b["dx"]]
    ax.fill_between(wx, b["sma"], b["ema"], color=BAND2, alpha=0.30, lw=0, zorder=2)
    ax.plot(wx, b["sma"], color=GOLD, lw=LW_LINE, zorder=3)
    ax.plot(wx, b["ema"], color=BLUE, lw=LW_LINE, zorder=4)
    ax.plot(dx, b["dc"], color=WHITE, lw=LW_PRICE, zorder=5, solid_joinstyle="round")
    ticks = scale(ax, b["wx"][0], b["wx"][-1], np.concatenate([b["dc"], b["sma"], b["ema"]]), (2, 4, 6, 8, 10, 12), (f"{b['price_time']:%m/%d}",))
    end_labels(fig, ax, wx[-1], [(b["sma"][-1], f"{b['sma'][-1]:,.0f}", GOLD), (b["ema"][-1], f"{b['ema'][-1]:,.0f}", BLUE),
                                 (b["dc"][-1], f"BTC {b['dc'][-1]:,.0f}", WHITE)])
    return fig, ax, title, ticks


def blank(name, subtitle):
    """同尺寸的「暫無資料」卡。"""
    title = f"{name}暫無資料"
    fig, ax = new_card(title, name, subtitle, "")
    ax.set_xticks([]); ax.set_yticks([])
    ax.text(0.5, 0.5, "暫無資料", transform=ax.transAxes, ha="center", va="center", fontsize=FS_TITLE, fontweight="bold", color=TEXT)
    return fig, title


# ---------- 檢查 ----------
BANNED = ("σ", "標準差", "STH", "SMA", "EMA", "UTC", "台北", "時區", "數天", "數週", "來源", "http", "www", "@",
          "(", ")", "（", "）", "[", "]", "【", "】", "免責", "投資建議", "買進訊號", "賣出訊號")
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")


def check_card(fig, ax, title, ticks):
    """文字禁用詞、數字重複、超出畫布、互相重疊、字級、標籤是否壓到圖框。"""
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    W, H = fig.canvas.get_width_height()
    tick_ids = {id(t) for t in ax.get_xticklabels() + ax.get_yticklabels()}
    items = []
    for t in fig.findobj(Text):
        if not t.get_visible() or not t.get_text().strip():
            continue
        patch = t.get_bbox_patch()
        items.append((t.get_text(), (patch or t).get_window_extent(r), id(t) in tick_ids, t.get_fontsize(), patch is not None))
    words = [i[0] for i in items if not i[2]]
    nums = re.findall(r"\d[\d,./:%]*", " ".join(words))
    out = {
        "banned": sorted({w for i in items for w in BANNED if w in i[0]} | {m for i in items for m in EMOJI.findall(i[0])}),
        "latin_words": sorted({w for i in items for w in re.findall(r"[A-Za-z]+", i[0])} - {"BTC"}),
        "numbers": nums,
        "repeated_numbers": sorted({n for n in nums if nums.count(n) > 1}),
        "title_has_number": bool(re.search(r"\d", title)),
        "outside_canvas": [i[0] for i in items if i[1].x0 < 10 or i[1].y0 < 10 or i[1].x1 > W - 10 or i[1].y1 > H - 10],
        "overlaps": [[a[0], b[0]] for a, b in combinations(items, 2) if a[1].overlaps(b[1])],
        "labels_on_plot": [i[0] for i in items if i[4] and i[1].x0 <= ax.get_window_extent().x1],
        "min_font_pt": min(i[3] for i in items),
        "date_ticks": [f"{d:%m/%d}" for d in ticks],
        "texts": words,
    }
    visible_dates = out["date_ticks"]
    text_dates = [n[:5] for n in nums if re.match(r"^\d{2}/\d{2}", n)]
    all_dates = visible_dates + text_dates
    out["repeated_date_ticks"] = sorted({d for d in visible_dates if all_dates.count(d) > 1})
    out["ok"] = (not out["repeated_date_ticks"] and not any(out[k] for k in ("banned", "latin_words", "repeated_numbers", "title_has_number", "outside_canvas", "overlaps", "labels_on_plot"))
                 and out["min_font_pt"] >= 17 and len(ticks) >= 4)
    return out


def checked(drawn):
    """版面與文字規則有問題時只寫 stderr，不擋出圖（數字本身在讀資料時已檢查）。"""
    fig, ax, title, ticks = drawn
    c = check_card(fig, ax, title, ticks)
    if not c["ok"]:
        print("CARDS_WARN 新卡版面：" + json.dumps({k: v for k, v in c.items() if v and k not in ("texts", "numbers", "ok")}, ensure_ascii=False), file=sys.stderr)
    return fig, title


def onchain_levels_card():
    return checked(draw_levels(load_levels()))


def bull_support_card():
    return checked(draw_bull(load_bull()))
