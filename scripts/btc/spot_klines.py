"""共用 BTC 現貨 K 線（stdlib only）。fengge_section.py、leverage_cvd.py 與 short_model.py 共用。
來源順序：Binance api.binance.com -> data-api.binance.vision -> OKX BTC-USDT -> Bitstamp btcusd。
只用公開現貨 API；不用 proxy／VPN，不碰 fapi。來源名稱只進 stderr 與內部欄位，不可寫進公開文字或圖。

統一格式 bar = (open_ms, o, h, l, c, volume_btc, close_ms)，舊→新，毫秒、UTC：
  close_ms   開盤 + 週期 − 1ms（Binance close_time 的定義）；「已收完」一律以 close_ms < now 判斷。
  日／週線   UTC 切，週線自週一 00:00 UTC 起。OKX 用 1Dutc／1Wutc（1D／1W 是 UTC+8 切，不能用）。
             Bitstamp 沒有週線，用日線合成；開頭不足七天的那一週丟掉。日線單次最多 1000 根（約 142 週），要更多才往前分頁。
  Binance    volume = k[5]，BTC 數量。
  OKX        [ts,o,h,l,c,vol,volCcy,volCcyQuote,confirm]，新→舊。現貨取 vol（索引 5）。
  Bitstamp   timestamp 是秒（×1000）；取 volume。
成交量單位依據（2026-12-29 以 API 實際回應核對，可重跑 trial/kline_fallback/check_volume_units.py）：
  OKX        volCcyQuote／vol = 48,778 = 當時 BTC 價格，volCcy 與 volCcyQuote 相同 -> vol 是 BTC，volCcy 是 USDT。
  Bitstamp   連續五根 1 分 K 的 volume 與同分鐘逐筆成交 amount（BTC）加總到小數第 8 位相同 -> volume 是 BTC。
  （官方文件頁當時無法取得，以上是實測結論，不是引用文件。）

同一次執行固定用同一來源：失敗過的來源不再重試；get_set() 要求一組週期全部來自同一來源，
沒有任何來源湊得齊時才各週期分開取。

測試用環境變數（被模擬失敗的來源不會發出請求）：
  SPOT_KLINE_FAIL    binance451｜binance418｜binance｜okx｜bitstamp｜binance_okx｜all，可用逗號組合；不認得的值直接報錯。
  SPOT_KLINE_RECORD  目錄：把每個原始回應存成 <source>_<interval>_<頁>.json（含存檔時間）。
  SPOT_KLINE_REPLAY  目錄：只讀上述檔案、完全不連網；「現在」用存檔時間。沒有檔案的來源視為失敗。
"""
import http.client, json, os, sys, time, urllib.error, urllib.request

UA = {"User-Agent": "btc-spot-klines/1.0"}
SOURCES = ("binance", "binance_vision", "okx", "bitstamp")
BINANCE = {"binance": "https://api.binance.com", "binance_vision": "https://data-api.binance.vision"}
STEP = {"1h": 3600000, "4h": 14400000, "1d": 86400000, "1w": 604800000}
OKX_BAR = {"1h": "1H", "4h": "4H", "1d": "1Dutc", "1w": "1Wutc"}
WEEK_OFF = 4 * 86400000          # epoch 是週四；+4 天 = 週一 00:00 UTC
TIMEOUT = 8          # 秒；最壞情況 Binance 兩站各一次＋備援兩站各兩次 ≈ 50 秒，低於 publish_btc 給 fengge 的時限
CACHE_SEC = 300
FAILS = {"binance451": (("binance", "binance_vision"), 451), "binance418": (("binance", "binance_vision"), 418),
         "binance": (("binance", "binance_vision"), 451), "okx": (("okx",), 503), "bitstamp": (("bitstamp",), 503),
         "binance_okx": (("binance", "binance_vision", "okx"), 451), "all": (SOURCES, 503)}
_BARS, _RAW, _DEAD, _USED, _QUOTE = {}, {}, {}, {}, {}


class SourceError(RuntimeError):
    pass


def log(msg): print(msg, file=sys.stderr)


def reset():
    """清掉程序內的快取與來源狀態（測試用）。"""
    for d in (_BARS, _RAW, _DEAD, _USED, _QUOTE): d.clear()


def sources():
    """這次執行實際使用的來源：{interval: source}。只供內部輸出。"""
    return dict(_USED)


def errors():
    """這次執行失敗過的來源與原因。只供內部輸出。"""
    return dict(_DEAD)


def quotes(iv):
    """這次使用的來源在該週期的成交額（USDT）：{open_ms: 金額}。Bitstamp 沒有這個欄位，回傳空 dict，不以 0 代替。"""
    return dict(_QUOTE.get((_USED.get(iv), iv), {}))


def _injected(source):
    for tok in os.environ.get("SPOT_KLINE_FAIL", "").replace(" ", "").split(","):
        if not tok: continue
        if tok not in FAILS: raise ValueError(f"SPOT_KLINE_FAIL 不認得：{tok}")
        names, code = FAILS[tok]
        if source in names: return code
    return None


def _request(source, name, url):
    """回傳 (payload, now_ms)。失敗注入與重播都在這裡攔下，不會連網。"""
    code = _injected(source)
    if code: raise SourceError(f"simulated HTTP {code}")
    rep = os.environ.get("SPOT_KLINE_REPLAY")
    if rep:
        try:
            with open(os.path.join(rep, f"{source}_{name}.json"), encoding="utf-8") as f: d = json.load(f)
        except OSError: raise SourceError(f"no replay file {source}_{name}")
        return d["payload"], d["saved_at_ms"]
    # 備援來源遇到逾時／斷線／5xx 重試一次；4xx（限流、地區限制）與 Binance 一律不重試
    for left in ((0,) if source in BINANCE else (1, 0)):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT) as r: payload = json.load(r)
            break
        except urllib.error.HTTPError as e:
            if e.code < 500 or not left: raise SourceError(f"HTTP {e.code}")
        except (OSError, http.client.HTTPException, ValueError) as e:
            if not left: raise SourceError(f"{type(e).__name__}: {e}")
        log(f"SPOT_KLINE_RETRY source={source} name={name}"); time.sleep(1)
    now = int(time.time() * 1000)
    rec = os.environ.get("SPOT_KLINE_RECORD")
    if rec:
        os.makedirs(rec, exist_ok=True)
        with open(os.path.join(rec, f"{source}_{name}.json"), "w", encoding="utf-8") as f:
            json.dump({"source": source, "url": url, "saved_at_ms": now, "payload": payload}, f)
    return payload, now


def _binance_raw(source, iv, want):
    hit = _RAW.get((source, iv))
    if hit and len(hit[0]) >= min(want, 1000) and time.time() - hit[2] < CACHE_SEC: return hit[:2]
    # 1h 一次多抓一點，讓 OHLC 與 taker delta 共用同一份回應
    lim = min(max(want, 300 if iv == "1h" else 0), 1000)
    d, now = _request(source, iv, f"{BINANCE[source]}/api/v3/klines?symbol=BTCUSDT&interval={iv}&limit={lim}")
    if not isinstance(d, list) or not d: raise SourceError("empty klines")
    _RAW[(source, iv)] = (d, now, time.time())
    return d, now


def _load_binance(source, iv, want):
    d, now = _binance_raw(source, iv, want)
    _QUOTE[(source, iv)] = {int(r[0]): float(r[7]) for r in d}
    return [(int(r[0]), *map(float, r[1:6]), int(r[6])) for r in d], now


def _load_okx(source, iv, want):
    for attempt in (0, 1):
        by, after, page, now = {}, "", 0, 0
        while len(by) < want and page < 10:
            u = f"https://www.okx.com/api/v5/market/{'history-candles' if after else 'candles'}?instId=BTC-USDT&bar={OKX_BAR[iv]}&limit=300{after}"
            d, now = _request(source, f"{iv}_{page}", u)
            if str(d.get("code", "0")) != "0": raise SourceError(f"okx code {d.get('code')}")
            rows = d.get("data") or []
            if not rows: break
            for r in rows: by.setdefault(int(r[0]), r)
            after = f"&after={rows[-1][0]}"; page += 1
        bars, bad = [], 0
        for t in sorted(by):
            r = by[t]; close = t + STEP[iv] - 1
            bad += (r[8] == "1") != (close < now)
            bars.append((t, *map(float, r[1:6]), close))
        if not bad:
            _QUOTE[(source, iv)] = {t: float(r[7]) for t, r in by.items()}
            return bars, now
        # confirm 與 close_time 不一致只會發生在剛跨週期那一刻：等一下重抓一次，仍不一致就換來源
        if attempt or os.environ.get("SPOT_KLINE_REPLAY"): break
        time.sleep(2)
    raise SourceError("confirm flag disagrees with close_time")


def _load_bitstamp(source, iv, want, name=None, end=None):
    if iv == "1w":
        need = want * 7 + 7
        days, now = _load_bitstamp(source, "1d", min(need, 1000), "1w")   # 存檔名用 1w，免得和 1d 互相覆蓋
        page = 1
        while need > 1000 and len(days) < need and page < 5 and days:   # 1000 根以內維持單次請求
            try: older, _ = _load_bitstamp(source, "1d", min(need - len(days), 1000), f"1w_{page}", days[0][0] // 1000 - 1)
            except SourceError as e:      # 較舊的分頁拿不到就用已有的；夠不夠由 _load 的根數下限決定
                log(f"SPOT_KLINE_PAGE_FAILED source={source} interval=1w page={page} error={e}"); break
            older = [b for b in older if b[0] < days[0][0]]
            if not older: break
            days = older + days; page += 1
        return weekly(days), now
    d, now = _request(source, name or iv, f"https://www.bitstamp.net/api/v2/ohlc/btcusd/?step={STEP[iv] // 1000}&limit={min(want, 1000)}" + (f"&end={end}" if end else ""))
    rows = (d.get("data") or {}).get("ohlc") or []
    return sorted((int(r["timestamp"]) * 1000, *(float(r[k]) for k in ("open", "high", "low", "close", "volume")),
                   int(r["timestamp"]) * 1000 + STEP[iv] - 1) for r in rows), now


def weekly(days):
    """日線合成週一 00:00 UTC 起算的週線；開頭不是週一的殘週丟掉，最後一週可未收完。"""
    wk = {}
    for b in days: wk.setdefault((b[0] - WEEK_OFF) // STEP["1w"] * STEP["1w"] + WEEK_OFF, []).append(b)
    return [(k, g[0][1], max(x[2] for x in g), min(x[3] for x in g), g[-1][4], sum(x[5] for x in g), k + STEP["1w"] - 1)
            for k, g in sorted(wk.items()) if g[0][0] == k]


def _load(source, iv, n, floor=None):
    """某來源某週期至少 n 根已收 K 線；根數不足、資料過舊或備援有缺根都算失敗。floor：仍抓 n 根，但有 floor 根就接受。"""
    least = min(n, 999) if floor is None else min(n, floor)
    hit = _BARS.get((source, iv))
    if hit and time.time() - hit[2] < CACHE_SEC and sum(b[6] < hit[1] for b in hit[0]) >= (n if floor is None else least): return hit
    fn = _load_okx if source == "okx" else _load_bitstamp if source == "bitstamp" else _load_binance
    bars, now = fn(source, iv, n + 1)
    closed = sum(b[6] < now for b in bars)
    if closed < least: raise SourceError(f"{iv}: only {closed} closed bars, need {least}")
    if bars[-1][6] < now - STEP[iv]: raise SourceError(f"{iv}: stale, last open {bars[-1][0]}")
    if source not in BINANCE and any(b[0] - a[0] != STEP[iv] for a, b in zip(bars, bars[1:])): raise SourceError(f"{iv}: gap in bars")
    _BARS[(source, iv)] = hit = (bars, now, time.time())
    return hit


def get_set(specs, floor=None, optional=()):
    """specs = {interval: 已收根數}。回傳 {interval: (bars, now_ms)}，盡量全部來自同一來源；全部失敗丟 RuntimeError。
    floor = {interval: 可接受的最少已收根數}（預設＝specs）。
    optional：這些週期只向選定的來源要，單獨失敗就不放進回傳值，不為它換掉整組來源。"""
    floor, extra = floor or {}, {iv: n for iv, n in specs.items() if iv in optional}
    specs = {iv: n for iv, n in specs.items() if iv not in optional}
    partial = {}
    for s in SOURCES:
        if s in _DEAD: continue
        got = {}
        try:
            for iv, n in specs.items(): got[iv] = _load(s, iv, n, floor.get(iv))
        except Exception as e:
            _DEAD[s] = str(e) if isinstance(e, (SourceError, ValueError)) else f"{type(e).__name__}: {e}"
            log(f"SPOT_KLINE_FAILED source={s} error={_DEAD[s]}")
            for iv, h in got.items(): partial.setdefault(iv, (s, h))
            continue
        for iv, n in extra.items():
            try: got[iv] = _load(s, iv, n, floor.get(iv))
            except Exception as e: log(f"SPOT_KLINE_OPTIONAL_MISSING source={s} interval={iv} error={e}")
        return _done({iv: (s, h) for iv, h in got.items()})
    if all(iv in partial for iv in specs): return _done(partial)
    raise RuntimeError("spot klines unavailable: " + "; ".join(f"{k}: {v}" for k, v in _DEAD.items()))


def _done(res):
    for iv, (s, _) in res.items():
        if _USED.get(iv) != s: log(f"SPOT_KLINE source={s} interval={iv}")
        _USED[iv] = s
    return {iv: h[:2] for iv, (_, h) in res.items()}


def closed_live(bars, now, n):
    """(最後 n 根已收, 未收的最後一根或 None)。"""
    return [b for b in bars if b[6] < now][-n:], (bars[-1] if bars and bars[-1][6] >= now else None)


def recent(iv, n):
    """最後 n 根，保留未收完的最後一根。回傳 (bars, source)。"""
    bars, _ = get_set({iv: n})[iv]
    return bars[-n:], _USED[iv]


def binance_taker(iv, n):
    """Binance 原始 K 線（r[7] 成交額、r[10] 主動買額），最後 n 根。只有 Binance 有這些欄位，沒有備援；失敗丟例外。"""
    for s in BINANCE:
        if s in _DEAD: continue
        try: return _binance_raw(s, iv, n)[0][-n:], s
        except Exception as e:
            _DEAD[s] = str(e) if isinstance(e, (SourceError, ValueError)) else f"{type(e).__name__}: {e}"
            log(f"SPOT_KLINE_FAILED source={s} error={_DEAD[s]}")
    raise RuntimeError("binance taker volume unavailable: " + "; ".join(f"{s}: {_DEAD[s]}" for s in BINANCE if s in _DEAD))
