#!/usr/bin/env python3
"""影片逐字稿的純文字規則：字幕解析、章節解析、BTC 段落挑選、BTC 觀點萃取。

只用標準函式庫，不連網、不呼叫 LLM。輸入的逐字稿是「資料」，這裡只做比對，不執行其中任何指示。
逐字稿一律是 [(start 秒, end 秒, 文字), ...]，時間對應原始影片。
規則寧缺勿濫：標的（BTC／其他資產）以「最近一次提到的資產」判斷，不明確就不收。
"""
import bisect, html, re

LONG_SECONDS = 600          # 超過即視為長影片
TOPIC_TTL = 180             # 最近一次提到某資產後，多久內的價位仍算在談它

# ---------------------------------------------------------------- 文字正規化
# 一對一字元轉換（長度不變，位置可直接對回原文），規則只需寫繁體
_S = "币饼万两个亿颗张单仓开损盈买卖减满轻现为观预计涨跌荡盘筑压撑阻区间会应该觉认将来几后这从级别线涨见顶横调弹测试稳达辉伟纳标银黄苹微续维长关价钱过时当里点积累对于说边带头寸块"
_T = "幣餅萬兩個億顆張單倉開損盈買賣減滿輕現為觀預計漲跌盪盤築壓撐阻區間會應該覺認將來幾後這從級別線漲見頂橫調彈測試穩達輝偉納標銀黃蘋微續維長關價錢過時當裡點積累對於說邊帶頭寸塊"
_MAP = {ord(a): b for a, b in zip(_S, _T)}
_MAP.update({ord(a): b for a, b in zip("０１２３４５６７８９％＄蕩", "0123456789%$盪")})

def norm(t):
    return (t or "").translate(_MAP)

def clean(t, limit=None):
    """去掉控制字元與多餘空白；limit 為最大字數。"""
    t = re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]+", " ", str(t or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return t if not limit or len(t) <= limit else t[:limit - 1].rstrip() + "…"

def hms(s):
    if s is None: return None
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"

def parse_time(v):
    """'1:16:03'、'76:03'、4563 -> 秒；無法解析回傳 None。"""
    if isinstance(v, bool): return None
    if isinstance(v, (int, float)): return float(v) if v >= 0 else None
    m = re.fullmatch(r"\s*(?:(\d+):)?(\d{1,3}):(\d{2})(?:[.,]\d+)?\s*", str(v or ""))
    return float(int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) if m else None

# ---------------------------------------------------------------- 字幕與章節
_CUE = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")

def parse_subtitles(text):
    """WebVTT／SRT。去除 <X-word-ms ...>、<c>、行內時間等標籤，並去掉自動字幕的捲動重複行。"""
    segs = []; cur = None; last = ""; last_end = -99.0
    def t(g): return int(g[0] or 0) * 3600 + int(g[1]) * 60 + int(g[2]) + int(g[3].ljust(3, "0")) / 1000
    for line in (text or "").replace("\r", "\n").split("\n"):
        m = _CUE.search(line)
        if m:
            cur = (t(m.groups()[:4]), t(m.groups()[4:])); continue
        if not line.strip():
            continue    # YouTube 字幕的 cue 內可能有空白行；下一個 --> 才換 cue
        if cur is None: continue            # WEBVTT 標頭、Kind、Language
        if re.fullmatch(r"\d+", line.strip()) : continue    # SRT 序號
        s = clean(html.unescape(re.sub(r"<[^>]*>", "", line)))
        if not s or (s == last and cur[0] - last_end < 3):
            if s: last_end = max(last_end, cur[1])
            continue
        segs.append((cur[0], cur[1], s)); last = s; last_end = cur[1]
    return segs

_STAMP = re.compile(r"(?<![\d:.])((?:\d{1,2}:)?\d{1,2}:\d{2})(?![\d:])")

def parse_chapters(text, duration=None):
    """由貼文／影片描述的時間戳解析章節（換行或同一行連寫皆可）。不可信就回傳空陣列。"""
    text = text or ""; ms = list(_STAMP.finditer(text)); out = []
    for i, m in enumerate(ms):
        title = text[m.end(): ms[i + 1].start() if i + 1 < len(ms) else len(text)]
        title = clean(re.sub(r"https?://\S+", "", title.strip().split("\n")[0])).strip(" -–—:：|｜·•()[]（）")
        out.append({"start": parse_time(m.group(1)), "title": title[:160]})
    out = [c for c in out if c["title"]]
    if len(out) < 2 or any(a["start"] >= b["start"] for a, b in zip(out, out[1:])): return []
    if duration and out[-1]["start"] >= duration: return []
    for a, b in zip(out, out[1:]): a["end"] = b["start"]
    out[-1]["end"] = duration
    return out

CHAPTER_RE = re.compile(
    r"(?i)(?<![a-z])\$?btc(?![a-z])|bitcoin|比特幣|大餅|價位|(?<![a-z])cash(?![a-z])|現金|累積|accumulat|"
    r"price (?:level|target|action|prediction)|support|resistance|支撐|壓力|阻力|行情|大盤|倉位|trading range")

def relevant_chapters(chapters):
    return [c for c in chapters or [] if CHAPTER_RE.search(norm(c.get("title")))]

# ---------------------------------------------------------------- 標的判斷
BTC_RE = re.compile(r"(?i)(?<![a-z0-9])\$?btc(?:usdt?)?(?![a-z])|bitcoin|比特幣|大餅|비트코인")
_OTHER = re.compile(
    r"(?<![A-Za-z])(?:HYPE|Hype|SOL|Sol|COIN|HOOD|Hood|hood|GOLD|SUI|ADA|ARB|LINK)(?![A-Za-z])"
    r"|(?i:(?<![a-z])(?:eth|ethereum|ether|solana|hyperliquid|zec|zcash|xrp|ripple|doge|dogecoin|bnb|cardano|monero|xmr|"
    r"nvda|nvidia|tsla|tesla|aapl|apple|msft|microsoft|googl?|google|amzn|amazon|meta|mstr|microstrategy|coinbase|robinhood|"
    r"anthropic|openai|spacex|gold|silver|crude|nasdaq|qqq|spx|spy|s&p|equit(?:y|ies)|stocks?|alts|altcoins?|memecoins?|fartcoin)(?![a-z]))"
    r"|(?i:(?<![a-z])(?:short(?:ing)?|long(?:ing)?|buy(?:ing)?|sell(?:ing)?|accumulating|on|of) hype(?![a-z])|(?<![a-z])(?:trump long|trump short|mudang)(?![a-z]))"
    r"|以太|二餅|索拉納|狗狗幣|山寨|英偉達|輝達|特斯拉|蘋果|微策略|黃金|白銀|原油|納指|納斯達克|標普|美股|個股|股票"
    r"|(?<![A-Za-z$])\$(?!(?i:btc))[A-Z]{2,6}(?![A-Za-z])")

def mentions_btc(t): return bool(BTC_RE.search(norm(t)))
def mentions_other(t): return bool(_OTHER.search(norm(t)))

def default_topic(t):
    """標題／貼文只談 BTC、沒有其他資產時，逐字稿中未點名的內容預設為 BTC。"""
    return "btc" if mentions_btc(t) and not mentions_other(t) else None

class Doc:
    """把逐字稿串成一條字串，並能把位置對回時間、引用與當下談論的標的。"""
    def __init__(self, segs, title_text="", chapters=None):
        self.segs = segs; self.off = []; n = 0
        for s in segs:
            self.off.append(n); n += len(s[2]) + 1
        self.raw = " ".join(s[2] for s in segs); self.t = norm(self.raw)
        self.default = default_topic(title_text); self.chapters = chapters or []
        self.m = sorted([(x.start(), "btc") for x in BTC_RE.finditer(self.t)] +
                        [(x.start(), x.group(0)) for x in _OTHER.finditer(self.t)])
        self.mp = [p for p, _ in self.m]
    def seg(self, pos): return max(0, bisect.bisect_right(self.off, pos) - 1)
    def time(self, pos): return self.segs[self.seg(pos)][0] if self.segs else 0
    def topic(self, pos, end=None):
        """回傳 (標的, 是否明確)。後面緊接「for/on BTC」者優先，否則取最近一次提到的資產。"""
        if end is not None:
            tail = self.t[end:end + 30]; m = re.match(r"\s*(?:for|on|in)\s+\$?", tail, re.I)
            if m:
                rest = tail[m.end():]
                if BTC_RE.match(rest): return "btc", True
                o = _OTHER.match(rest)
                if o: return o.group(0), True
        now = self.time(pos); i = bisect.bisect_right(self.mp, end if end is not None else pos) - 1
        if i >= 0 and now - self.time(self.m[i][0]) <= TOPIC_TTL: return self.m[i][1], True
        for c in self.chapters:
            if c["start"] <= now < (c.get("end") or 1e12):
                d = default_topic(c["title"])
                if d: return d, False
        return self.default, False
    def quote(self, a, b, pad=1, limit=220):
        i = max(0, self.seg(a) - pad); j = min(len(self.segs) - 1, self.seg(max(a, b - 1)) + pad)
        s = self.off[i]; e = self.off[j] + len(self.segs[j][2])
        if e - s > limit:       # 長句：以命中處為中心裁切
            extra = max(0, limit - (b - a)) // 2
            s2, e2 = max(s, a - extra), min(e, b + extra)
            return ("…" if s2 > s else "") + clean(self.raw[s2:e2]) + ("…" if e2 < e else "")
        return clean(self.raw[s:e])
    def item(self, a, b, **kw):
        sec = self.time(a)
        return {"timestamp": hms(sec), "seconds": int(sec), "quote": self.quote(a, b), **kw}

# ---------------------------------------------------------------- 價位
_N1 = "[一二三四五六七八九兩1-9]"
_CN = {c: i for i, c in enumerate("零一二三四五六七八九")}; _CN["兩"] = 2
_K = re.compile(r"(?<![A-Za-z0-9.,])\$?\s?(\d{1,4}(?:\.\d{1,2})?)\s?[kK](?![A-Za-z0-9])")
_FULL = re.compile(r"(?<![A-Za-z0-9.,])\$?\s?(\d{2,3},\d{3}|\d{5,6})(?![\d%A-Za-z]|[.,]\d)")
_WAN = re.compile(r"(?<![A-Za-z0-9.,一二三四五六七八九十])(\d{1,3}(?:\.\d+)?|[一二三四五六七八九十兩]{1,3})\s*萬\s*"
                  rf"(?:(\d{{4}})(?!\d)|({_N1})\s*千\s*(?:({_N1})\s*百?)?|({_N1})(?![\d個次天年月人倍%千百十]))?")
_BAD_AFTER = re.compile(
    r"(?i)\s*(?:views?|likes?|followers?|traders?|users?|subs|subscribers?|port|portfolios?|people|accounts?|size|sized|bonus|salary|"
    r"profits?|words|retweets|holders?|contracts?|coins?|one|dollars? (?:bonus|salary)|a (?:month|year)|per|in (?:profit|cash|a month)|times|x|(?:\w+ )?positions?|"
    r"人|枚|顆|個|張|手|粉|聰|次|億|倍|u(?![a-z])|字|步|元?人民幣|本金|的?本金)(?![a-z])")
_BAD_BEFORE = re.compile(r"(?i)(?:won|paid|made|earned|salary|worth of|本金|賺了?|虧了?|粉絲|瀏覽)\s*(?:the|a|like|about|大概|約)?\s*\$?$")
_QTY_BEFORE = re.compile(r"(?i)(?:bought|buy|buys|buying|sold|sell|holds?|holding|added|owns?|acquired|買入|持有|增持|賣出|買了|賣了)\W*(?:\w+\W+){0,2}$")
_JOIN = re.compile(r"(?i)\s*(?:[-–—~～]|to|到|至)\s*(?:like|around|about|maybe|大概|差不多)?\s*")
_LEFT = re.compile(r"(?i)(?<![\d.,:A-Za-z])\$?(\d{1,3}(?:\.\d{1,2})?)\s*(?:[-–—~～]|to|到|至)\s*(?:like|around|about|maybe|大概)?\s*$")
_BARE = re.compile(r"(?i)(?<![\d.$:,A-Za-z])(\d{2,3}(?:\.\d)?)\s*(?:[-–—~～]|to|到|至)\s*(\d{2,3}(?:\.\d)?)\s*"
                   r"(?:area|range|region|zone|level|support|resistance|demand|區間|附近|一帶|支撐|壓力)")

def _cn_num(s):
    if re.fullmatch(r"[\d.]+", s): return float(s)
    if "十" in s:
        a, b = s.split("十", 1)
        return (_CN.get(a, 1) if a else 1) * 10 + (_CN.get(b, 0) if b else 0)
    return float(_CN.get(s, 0)) if len(s) == 1 else 0.0

def _tokens(t):
    """找出所有看起來像價位的數字：(start, end, 千美元, 單位)。"""
    out = []
    for m in _K.finditer(t): out.append((m.start(), m.end(), float(m.group(1)), "k"))
    for m in _FULL.finditer(t): out.append((m.start(), m.end(), float(m.group(1).replace(",", "")) / 1000, "full"))
    for m in _WAN.finditer(t):
        v = _cn_num(m.group(1)) * 10
        if m.group(2): v += float(m.group(2)) / 1000
        elif m.group(3): v += _cn_num(m.group(3)) + (_cn_num(m.group(4)) / 10 if m.group(4) else 0)
        elif m.group(5): v += _cn_num(m.group(5))
        out.append((m.start(), m.end() - (len(m.group(0)) - len(m.group(0).rstrip())), v, "wan"))
    ok = []
    for a, b, v, u in sorted(out):
        if _BAD_AFTER.match(t, b) or _BAD_BEFORE.search(t[max(0, a - 24):a]): continue
        if BTC_RE.match(t[b:b + 12].lstrip()) and _QTY_BEFORE.search(t[max(0, a - 30):a]): continue   # 買入 10k BTC 是數量
        ok.append((a, b, v, u))
    return ok

def find_prices(t):
    """-> [(start, end, lo, hi, moved, inferred)]，單位千美元，僅保留 10K–1000K。"""
    t = norm(t); toks = _tokens(t); out = []; i = 0
    while i < len(toks):
        a, b, v, u = toks[i]; lo = hi = v; i += 1
        if i < len(toks) and _JOIN.fullmatch(t[b:toks[i][0]]):
            b, hi = toks[i][1], toks[i][2]; i += 1
        elif u in ("k", "wan"):
            m = _LEFT.search(t[max(0, a - 28):a])
            if m:
                x = float(m.group(1)) * (1 if u == "k" else 10)
                if x < v and v / x <= 2.5: lo = x; a = max(0, a - 28) + m.start()
        out.append((a, b, min(lo, hi), max(lo, hi), lo > hi, False))
    for m in _BARE.finditer(t):
        x, y = float(m.group(1)), float(m.group(2))
        if x < y <= 200 and y / x <= 2 and not any(a < m.end() and m.start() < b for a, b, *_ in out):
            out.append((m.start(), m.end(), x, y, False, True))
    return sorted(p for p in out if 10 <= p[2] and p[3] <= 1000)

_PAST = re.compile(r"(?i)crash(?:ed|ing)|\bfell\b|dropped|\bwas (?:at|already|like)\b|used to|called (?:the )?bottom|months? before|"
                   r"back in\b|previously|already down|ripped|\bwent from\b|went (?:down|up) to|\bwe took\b|caught the|當時|之前|曾經|去年|跌到了|漲到了|從前|歷史")
_FWD = re.compile(r"(?i)\bi think\b|i'?d (?:bet|say)|\bi would\b|\bbet(?:ting)?\b|base case|expect|going to|gonna|\bwill\b|\bshould\b|likely|next|"
                  r"retest|looking (?:for|at)|我認為|我覺得|預計|預期|應該|可能|會|看到|目標|接下來|等")
_KINDS = [("區間", re.compile(r"(?i)\brange\b|consolidat|chop|震盪|區間|盤整|之間")),
          ("壓力", re.compile(r"(?i)resistance|supply|ceiling|fade|壓力|阻力|反壓|壓制")),
          ("支撐", re.compile(r"(?i)support|demand|floor|bottom|\bholds?\b|支撐|底部|抄底|守住|接多")),
          ("關鍵價", re.compile(r"(?i)reclaim|break|above|below|beneath|flip|站上|站回|跌破|突破|失守|收復")),
          ("目標", re.compile(r"(?i)target|retest|\btap\b|straight|go to|目標|上看|下看|看到|回踩"))]

def _kind(t, a, b):
    """取離價位最近的描述詞；同距離時以價位前面的詞為準。"""
    best = None; lo = max(0, a - 60)
    for k, rx in _KINDS:
        for m in rx.finditer(t[lo:b + 60]):
            x, y = lo + m.start(), lo + m.end()
            dist = max(0, a - y) if x < a else max(0, x - b) + 6
            if best is None or dist < best[0]: best = (dist, k)
    return best[1] if best else None

def _num(v): return int(v) if float(v).is_integer() else round(v, 2)

def price_label(lo, hi): return f"{_num(lo)}K" if lo == hi else f"{_num(lo)}–{_num(hi)}K"

def price_levels(d):
    found = {}
    for a, b, lo, hi, moved, inferred in find_prices(d.t):
        topic, explicit = d.topic(a, b)
        if topic != "btc" or (inferred and not explicit): continue
        near = d.t[max(0, a - 70):b + 70]; tight = d.t[max(0, a - 110):b + 60]
        past = bool(_PAST.search(near)) or moved
        kind = "過去走勢" if past else _kind(d.t, a, b) or ("區間" if lo != hi else "提及")
        score = 1 + (2 if lo != hi else 0) + (2 if _FWD.search(tight) else 0) + (kind in ("支撐", "壓力", "目標", "關鍵價", "區間")) \
            + (1 if BTC_RE.search(tight) else 0) - (4 if past else 0) - (1 if inferred else 0)
        it = d.item(a, b, price=price_label(lo, hi), low_k=_num(lo), high_k=_num(hi), raw=clean(d.raw[a:b]), kind=kind,
                    asset_basis="明確" if explicit else "依標題推定", score=score)
        if inferred: it["unit_inferred"] = True
        old = found.get((lo, hi))
        if old is None: it["also_at"] = []; found[(lo, hi)] = it
        else:
            keep, drop = (it, old) if score > old["score"] else (old, it)
            keep["also_at"] = sorted(set(old["also_at"] + [drop["timestamp"]]) - {keep["timestamp"]}, key=parse_time)[:12]
            found[(lo, hi)] = keep
    return sorted(found.values(), key=lambda x: x["seconds"])

# ---------------------------------------------------------------- 路徑、時間框架、部位
_DIR = (r"consolidat\w*|chop\w*|range[- ]?bound|sideways|retest|bounc\w*|rally|rallies|fade|bearish|bullish|downside|upside|pull ?back|"
        r"new (?:low|high)s?|all[- ]time highs?|lower|higher|stay down|flip back|bottom\w*|downtrend\w*|uptrend\w*|"
        r"反彈|回調|下跌|上漲|震盪|盤整|築底|突破|跌破|回踩|見底|探底|橫盤|新低|新高|站上|站回|看漲|看跌|看多|看空|磨底|下探|上攻|牛市|熊市")
_PATH = re.compile(
    r"(?i)(?:base case|\bi think\b|i'?m (?:pretty |very |still |kind of )?(?:bearish|bullish|betting)|going to|gonna|i(?:'d| would) (?:bet|expect|say|be)|"
    r"\bi expect\b|\bwill\b|probably|more likely|我認為|我覺得|我的看法|預計|預期|應該|可能|大概率|接下來|會)"
    rf"[^.?!。！？]{{0,90}}?(?:{_DIR})")
_NW = r"(?:few|couple(?: of)?|several|\d+|one|two|three|four|five|six|nine|twelve)"
_TIME = re.compile(
    rf"(?i)(?:(?:for|in|over|within|next|another)\s+)?(?:(?:the|like|a|another|next)\s+)*{_NW}(?:\s*(?:to|-|or)\s*{_NW})?\s+(?:more\s+)?(?:days?|weeks?|months?|quarters?|years?)\b"
    r"|(?:by |until |till |before |into )?(?:the )?end of (?:the |this |next )?(?:year|month|quarter|week)|\b(?:this|next) (?:week|month|quarter|year)\b"
    r"|\bQ[1-4]\b(?: (?:of )?20\d\d)?|(?:by|until|into|in) 20[23]\d\b"
    r"|(?:未來|接下來|之後|再)\s*[幾一二兩三四五六七八九十\d]+(?:\s*[到至-]\s*[一二兩三四五六七八九十\d]+)?\s*個?\s*(?:天|週|周|星期|禮拜|月|季度|季|年)"
    r"|[幾\d一二兩三四五六七八九十]+\s*個(?:月|星期|禮拜)|下個?(?:週|周|月|季)|年底|月底|季末|年初|明年|今年|[一二三四]季度?|上半年|下半年")
_TIME_PAST = re.compile(r"(?i)(?:past|last|previous|ago|過去|前|去)\s*(?:the\s*)?$")
_CASH = re.compile(
    r"(?i)cash[- ]heavy|heavy (?:on |in )?cash|(?:sit(?:ting)?|stay(?:ing)?|waiting|be|am|i'?m|mostly|all|fully|rotat\w+|mov\w+)\s+(?:\w+\s+){0,2}?(?:in |on |into )?cash\b(?:[- ]heavy)?"
    r"|(?:hold(?:ing)?|rais(?:e|ing)|keep(?:ing)?|have|got)\s+(?:some |more |a lot of |my |lots of )?cash\b|\d{1,3}\s?(?:%|percent)\s+(?:in )?cash\b|cash is king"
    r"|現金為王|(?:持有|保留|留|拿著?|抱著?|手上|都是|滿手|大量|多數)[^。，！？ ]{0,6}現金(?!流)|[\d一二三四五六七八九半]+\s*[%成]\s*(?:的|都是)?現金(?!流)|現金(?:部位|倉位|比例|為主|偏多|比較多)")
_CASH_BAD = re.compile(r"(?i)billion|million|on hand|pay\w* \w* ?\w* ?back|cash (?:put|flow|out)|enough cash|cash app|億")
_GENERAL = re.compile(r"(?i)\b(?:short|long)[- ]biased\b|空倉(?:觀望|等待)?|半倉|輕倉|滿倉|重倉")
_POS = re.compile(
    r"(?i)\b(?:(?:i'm|i’m|i am|i've been|i was|we're|we are)\s+(?:(?:currently|still|just|already|actually|like|now|gonna be|going to be|looking to|looking at)\s+){0,2}"
    r"(?:long|short|longing|shorting|buying|selling|accumulating|adding|holding|hedged?|hedging)"
    r"|(?:i|we)\s+(?:(?:just|already|actually|also|will|would|have|then)\s+){0,2}(?:longed|shorted|bought|sold|closed|added|accumulated?|hedged|took profits?)"
    r"|my\s+(?:\w+\s+)?(?:long|short|position|entry|stop(?: loss)?))\b(?!\s*-?\s*(?:term|time|run|as|enough|biased|(?:this |the |a )?(?:weekly|daily|monthly|candle|above|below|beneath)))"
    r"|(?:我|目前|現在|手上|手裡|倉位|打算|準備)[^。！？]{0,16}?(?:做多|做空|開多|開空|多單|空單|加倉|減倉|定投|抄底|買入|賣出|持有|建倉|止損|止盈|平倉|囤)"
    r"|倉位[^。！？]{0,10}?\d+\s*[成%]")

def _spans(items, a, b, gap=0): return any(x < b + gap and a - gap < y for x, y in items)

def extract(segs, title_text="", chapters=None):
    """回傳四類結構化資料；沒有就是空陣列。"""
    d = Doc(segs, title_text, chapters); levels = price_levels(d); path = []; pos = []; times = []; used = []; anchors = []
    last = -99
    for m in _PATH.finditer(d.t):
        topic, explicit = d.topic(m.start(), m.end())
        if topic != "btc" or _OTHER.search(m.group(0)) or re.search(r"(?i)i thought", d.t[max(0, m.start() - 12):m.end()]): continue
        if d.time(m.start()) < last + 12: continue      # 同一段話只留一筆
        score = 1 + 2 * bool(re.search(r"(?i)base case|betting|bearish|bullish|大概率", d.t[m.start():m.end() + 60])) + bool(BTC_RE.search(d.t[max(0, m.start() - 120):m.end() + 60])) \
            + bool(find_prices(d.t[max(0, m.start() - 80):m.end() + 80])) + bool(_TIME.search(d.t[m.start():m.end() + 80]))
        if score < 2: continue
        last = d.time(m.end()); anchors.append((m.start(), m.end(), "BTC"))
        path.append(d.item(m.start(), m.end() + (50 if m.group(0).isascii() else 0),asset_basis="明確" if explicit else "依標題推定", score=score))
    for m in _CASH.finditer(d.t):
        if _CASH_BAD.search(d.t[max(0, m.start() - 30):m.end() + 25]): continue
        topic, _ = d.topic(m.start()); used.append((m.start(), m.end())); anchors.append((m.start(), m.end(), "整體"))
        pos.append(d.item(m.start(), m.end(), type="現金", scope="BTC" if topic == "btc" else "整體部位", raw=clean(d.raw[m.start():m.end()])))
    for rx, general in ((_GENERAL, True), (_POS, False)):
        for m in rx.finditer(d.t):
            if _spans(used, m.start(), m.end(), 20): continue
            topic, _ = d.topic(m.start(), m.end())
            if topic != "btc" or _OTHER.search(d.t[m.start():m.end() + 30]): continue      # 個股／其他幣交易不算
            if not general and not d.default and not BTC_RE.search(d.t[max(0, m.start() - 160):m.end() + 100]): continue
            used.append((m.start(), m.end())); anchors.append((m.start(), m.end(), "BTC"))
            pos.append(d.item(m.start(), m.end(), type="部位傾向" if general else "交易", scope="BTC", raw=clean(d.raw[m.start():m.end()])))
    for a, b, *_ in find_prices(d.t):
        if d.topic(a, b)[0] == "btc" and not _PAST.search(d.t[max(0, a - 70):b + 70]): anchors.append((a, b, "BTC"))
    for m in _TIME.finditer(d.t):
        if _TIME_PAST.search(d.t[max(0, m.start() - 12):m.start()]) or re.match(r"(?i)\s*(?:ago|before|前)", d.t[m.end():]): continue
        near = [x for x in anchors if x[0] - 160 < m.start() < x[1] + 160]
        if not near: continue
        raw = clean(d.raw[m.start():m.end()])
        if any(x["raw"].lower() == raw.lower() and abs(x["seconds"] - d.time(m.start())) < 120 for x in times): continue
        dist = min(min(abs(m.start() - x[1]), abs(x[0] - m.start())) for x in near)
        scope = "BTC" if d.topic(m.start())[0] == "btc" else "整體市場"
        if scope != "BTC" and not any(x[2] == "整體" for x in near): continue
        times.append(d.item(m.start(), m.end(), raw=raw, scope=scope, score=3 - dist / 80))
    return {"btc_price_levels": levels, "expected_path": path, "timeframes": times, "positions_and_cash": sorted(pos, key=lambda x: x["seconds"])}

FIELDS = ("btc_price_levels", "expected_path", "timeframes", "positions_and_cash")

def top(items, n):
    """依分數取前 n 項，再按時間排序。"""
    return sorted(sorted(items or [], key=lambda x: -(x.get("score") or 0))[:n], key=lambda x: x.get("seconds") or 0)

def relevant_segments(segs, chapters=None, title_text="", before=20, after=45):
    """長影片只保留：相關章節全部 + 全文中提到 BTC 或 BTC 價位的段落及前後文。回傳 [[seg,...], ...]。"""
    d = Doc(segs, title_text, chapters); spans = [(c["start"], c.get("end") or 1e12) for c in relevant_chapters(chapters)]
    hits = [x.start() for x in BTC_RE.finditer(d.t)] + [a for a, b, *_ in find_prices(d.t) if d.topic(a, b)[0] == "btc"] \
        + [m.start() for m in _CASH.finditer(d.t) if not _CASH_BAD.search(d.t[max(0, m.start() - 30):m.end() + 25])]
    spans += [(d.time(p) - before, d.time(p) + after) for p in hits]
    groups = []; end = -1
    for a, b in sorted(spans):
        if groups and a <= end: end = max(end, b); groups[-1][1] = end
        else: groups.append([a, b]); end = b
    out = [[s for s in segs if a <= s[0] < b] for a, b in groups]
    return [g for g in out if g]
