#!/usr/bin/env python3
"""/btc「BTC 持倉數據」的新段落【Hyperliquid 大戶 BTC 淨部位】：產文、插入位置、文字檢查。

設計階段的獨立模組：只用標準函式庫，不連網、不讀設定、不寫檔，也不 import publish_btc.py。

標準輸入：每日序列 list[dict]，每筆 {"time": "YYYY-MM-DD"（UTC 日）, "net_btc": float, "estimated": bool}。
正數為淨多，負數為淨空。相同輸入一定得到相同輸出。

  convert_site_json(payload)                 網站 JSON 的 points -> 標準序列
  build_hl_whale_text(series)                一兩句內文；沒有可用的最新值時回傳 ""
  build_hl_whale_section(series)             標題加內文；內文為空時回傳 ""
  insert_hl_whale_section(summary, section)  放在【大戶】之後、【未平倉量】之前
  remove_hl_whale_section(summary)           移除新段落，還原原文
  mask_hl_whale_section(text)                把允許的 Hyperliquid 字樣換成中性字樣，供既有檢查使用
  check_hl_whale_section(section)            檢查新段落本身，回傳違規清單
  find_number_conflicts(summary)             新段落數值是否已出現在同一則的其他段落
  check_report(summary, forecast)            以上檢查合在一起

命令列（只讀本機 JSON，印出欄位清楚的結果，不寫檔）：
  python hl_whale_section.py --json /path/to/hl-whale-btc-net.json
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

TITLE = "【Hyperliquid 大戶 BTC 淨部位】"
DIV = "──────────"
SEP = "\n\n" + DIV + "\n"          # 與 publish_btc.py、Worker 相同的分隔線
ANCHOR_AFTER = "【大戶】"
ANCHOR_BEFORE = "【未平倉量】"
EXPECTED_DEFINITION = "btc-perp-5m-directional"   # 新版網站資料頂層 definition

# ───────────── 門檻（設計初值，單位 BTC 或比例）─────────────
NEUTRAL_BTC = 300        # abs < 300：多空大致相當
SLIGHT_BTC = 1_000       # 300 <= abs < 1,000：略偏
LARGE_BTC = 5_000        # abs >= 5,000：大幅偏
SAME_BTC = 100           # 變化不到 100 BTC：差不多
SAME_RATIO = 0.05        # 變化不到 5%：差不多
SOME_RATIO = 0.20        # 5% <= ratio < 20%：一些
MUCH_RATIO = 0.40        # 20% <= ratio < 40%：不少；>= 40%：很多
COMPARE_DAYS = (7, 8, 6, 9, 5)   # 比較日的尋找順序：D-7、D-8、D-6、D-9、D-5

UTC8 = timezone(timedelta(hours=8))
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


# ───────────── 輸入 ─────────────

def _parse_day(value) -> date:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        raise ValueError(f"日期必須是 YYYY-MM-DD 字串：{value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"無效日期：{value!r}") from e


def _parse_net(value) -> float | None:
    """有效數值回傳 float；None、NaN、inf 視為缺值回傳 None，絕不當成 0。"""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"net_btc 必須是數值或 None：{value!r}")
    try:
        v = float(value)
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


def _normalize(series) -> list[tuple[date, float | None, bool]]:
    """驗證並依日期排序；另建新清單，不修改輸入。"""
    if not isinstance(series, (list, tuple)):
        raise ValueError("series 必須是 list[dict]")
    rows, seen = [], set()
    for row in series:
        if not isinstance(row, dict) or "time" not in row or "net_btc" not in row:
            raise ValueError(f"每筆資料都要有 time 與 net_btc：{row!r}")
        day = _parse_day(row["time"])
        if day in seen:
            raise ValueError(f"同一日重複：{day}")
        seen.add(day)
        estimated = row.get("estimated", False)
        if not isinstance(estimated, bool):
            raise ValueError(f"estimated 必須是布林值：{estimated!r}")
        rows.append((day, _parse_net(row["net_btc"]), estimated))
    return sorted(rows, key=lambda r: r[0])


def convert_site_json(payload: dict) -> list[dict]:
    """網站 hl-whale-btc-net.json -> 標準序列：points[].time -> time，value -> net_btc，estimated 保留。

    缺省的 estimated 轉成 False，只代表「既有格式未標示」，不代表已確認是實測值。
    只取 points（UTC 每日值），不取 latest（最近快照），確保目前值與比較值的基礎一致。
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("points"), list):
        raise ValueError("網站 JSON 必須有 points 陣列")
    out = []
    for p in payload["points"]:
        if not isinstance(p, dict) or "time" not in p or "value" not in p:
            raise ValueError(f"points 每筆都要有 time 與 value：{p!r}")
        out.append({"time": p["time"], "net_btc": p["value"], "estimated": p.get("estimated", False)})
    _normalize(out)   # 日期、重複、型別有問題就在這裡拋出 ValueError
    return out


def _select(rows) -> tuple[tuple | None, tuple | None]:
    """(目前, 比較)；最新一筆缺值時目前為 None，不退回舊值。"""
    if not rows or rows[-1][1] is None:
        return None, None
    cur = rows[-1]
    valid = {day: (day, net, est) for day, net, est in rows if net is not None}
    for n in COMPARE_DAYS:
        prev = valid.get(cur[0] - timedelta(days=n))
        if prev:
            return cur, prev
    return cur, None


# ───────────── 產文 ─────────────

def round_btc(value: float) -> int:
    """顯示用絕對值：不到 1,000 取到 10 BTC，其餘取到 100 BTC，ROUND_HALF_UP。分類一律用原始值。"""
    v = abs(Decimal(str(value)))
    step = Decimal(10 if v < SLIGHT_BTC else 100)
    return int((v / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step)


def format_time_utc8(moment: datetime) -> str:
    """換算成台北時間的 MM/DD HH:MM，補零，不寫時區。預設內文不寫時間，備而不用。輸入沒有時區資訊時不猜，拋出 ValueError。"""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("時間必須帶時區")
    return moment.astimezone(UTC8).strftime("%m/%d %H:%M")


def _side(net: float) -> str:
    """空／多；大致相當時回傳空字串。"""
    if abs(net) < NEUTRAL_BTC:
        return ""
    return "多" if net > 0 else "空"


def _current_clause(net: float, estimated: bool) -> str:
    shown = round_btc(net)
    net_word = "淨多" if net > 0 else "淨空"
    amount = f"{'初估' if estimated else ''}{net_word}約 {shown:,} BTC"
    size, side = abs(net), _side(net)
    if not side:
        if shown == 0:
            return f"目前{'初估' if estimated else ''}多空大致相當"
        return f"目前多空大致相當，{amount}"
    if size < SLIGHT_BTC:
        return f"目前略偏{side}，{amount}"
    if size >= LARGE_BTC:
        return f"目前大幅偏{side}，{amount}"
    return f"目前{amount}"


def _compare_clause(cur: tuple, prev: tuple) -> str:
    (cur_day, cur_net, cur_est), (prev_day, prev_net, prev_est) = cur, prev
    when = "上週" if (cur_day - prev_day).days == 7 else "先前"
    base = when + ("的初估值" if prev_est else "")
    lead = "初步估算" if cur_est else ""
    side, prev_side = _side(cur_net), _side(prev_net)

    # 兩邊都大致相當，或只是在 300 BTC 門檻附近小幅擺動，都不說成方向改變
    if (not side and not prev_side) or abs(cur_net - prev_net) < SAME_BTC:
        return f"{lead}和{base}差不多"
    if side != prev_side:
        was = f"還是偏{prev_side}" if prev_side else "還是多空大致相當"
        return f"{base}{was}" + ("，這項變化屬初步估算" if cur_est else "")

    # 同方向：prev 的絕對值至少 300，不會除以零
    delta = abs(cur_net) - abs(prev_net)
    ratio = abs(delta) / abs(prev_net)
    if ratio < SAME_RATIO:
        return f"{lead}和{base}差不多"
    if delta > 0:
        amount = "多一些" if ratio < SOME_RATIO else "多了不少" if ratio < MUCH_RATIO else "多了很多"
        return f"{lead}比{base}加{side}，淨{side}部位{amount}"
    amount = "少一些" if ratio < SOME_RATIO else "少了不少" if ratio < MUCH_RATIO else "少了很多"
    return f"{lead}淨{side}部位比{base}{amount}"


def build_hl_whale_text(series: list[dict]) -> str:
    """一句白話內文；空序列或最新一筆缺值回傳空字串，沒有比較日就只寫目前狀態。"""
    cur, prev = _select(_normalize(series))
    if cur is None:
        return ""
    parts = [_current_clause(cur[1], cur[2])]
    if prev:
        parts.append(_compare_clause(cur, prev))
    return "Hyperliquid 大戶" + "，".join(parts) + "。"


def build_hl_whale_section(series: list[dict]) -> str:
    text = build_hl_whale_text(series)
    return f"{TITLE}\n{text}" if text else ""


# ───────────── 段落位置 ─────────────

def _lines(text: str) -> list[tuple[int, str]]:
    """(起始位置, 不含換行的整行)。只以 \\n 分行，位置才能直接對回原文。"""
    out, pos = [], 0
    for line in text.split("\n"):
        out.append((pos, line))
        pos += len(line) + 1
    return out


def _section_span(text: str) -> tuple[int, int] | None:
    """合格新段落的（標題起點, 內容終點）。標題要整行相符、前一行是分隔線，而且全文只能出現一次。"""
    if text.count(TITLE) != 1:
        return None
    rows = _lines(text)
    for i, (start, line) in enumerate(rows):
        if line == TITLE:
            if i == 0 or rows[i - 1][1] != DIV:
                return None
            end = next((s for s, ln in rows[i + 1:] if ln == DIV or ln.startswith("【")), len(text))
            return start, start + len(text[start:end].rstrip())
    return None


def _content_end_before(text: str, line_start: int) -> int:
    """某標題行之前、連同它的分隔線與空行都略過後，前一段內容的終點。"""
    head = text[:line_start]
    if head.endswith("\n" + DIV + "\n") or head == DIV + "\n":
        head = head[:-len(DIV + "\n")]
    return len(head.rstrip("\n"))


def remove_hl_whale_section(summary: str) -> str:
    """移除 insert_hl_whale_section 放入的段落，還原原文；沒有合格段落時原文不變。"""
    span = _section_span(summary)
    if span is None or not summary[:span[0]].endswith(SEP):
        return summary
    return summary[:span[0] - len(SEP)] + summary[span[1]:]


def insert_hl_whale_section(summary: str, section: str) -> str:
    """放在【未平倉量】之前；缺少時放在【大戶】段之後；兩者都沒有就拋出 ValueError。

    section 為空時原文不變。已有新段落時以新的內容取代，不會出現第二段。
    """
    if not section:
        return summary
    head, _, body = section.partition("\n")
    if head != TITLE or not body.strip() or body != body.rstrip() or any(
            ln == DIV or ln.startswith("【") for ln in body.split("\n")):
        raise ValueError("section 必須是 build_hl_whale_section 產生的單一段落")
    base = remove_hl_whale_section(summary)
    if TITLE in base:
        raise ValueError("summary 已有格式不符或重複的新段落，請先人工確認")
    rows = _lines(base)
    before = next((s for s, ln in rows if ln == ANCHOR_BEFORE), None)
    if before is not None:
        at = _content_end_before(base, before)
    else:
        i = next((n for n, (_, ln) in enumerate(rows) if ln == ANCHOR_AFTER), None)
        if i is None:
            raise ValueError(f"summary 找不到{ANCHOR_AFTER}或{ANCHOR_BEFORE}")
        end = next((s for s, ln in rows[i + 1:] if ln == DIV or ln.startswith("【")), len(base))
        at = len(base[:end].rstrip())
    return base[:at] + SEP + section + base[at:]


# ───────────── 文字檢查 ─────────────

NEUTRAL_NAME = "某平台"      # mask 用的中性字樣，不含任何既有禁用詞
_ALLOWED_PHRASE = re.compile(r"(?<![A-Za-z0-9_])Hyperliquid(?= 大戶)")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_STAMP = re.compile(r"(?<![\d/])(?:0[1-9]|1[0-2])/(?:0[1-9]|[12]\d|3[01]) (?:[01]\d|2[0-3]):[0-5]\d(?![\d:])")
_LOOSE_TIME = re.compile(r"\d{1,2}\s*[:：]\s*\d{2}|\d{1,4}\s*[/-]\s*\d{1,2}|\d+\s*[月日時點]")
_TIMEZONE = re.compile(r"UTC|GMT|Asia/|[台臺][北灣]時間|(?:香港|北京|東京|倫敦|紐約|美東|美西|世界協調|格林威治)(?:標準)?時間|東八區|時區", re.I)
_BRACKETS = re.compile(r"[()（）\[\]［］{}｛｝<>＜＞「」『』【】〔〕〖〗《》〈〉]")
_URL = re.compile(r"https?:|www\.|[A-Za-z0-9-]+\.(?:com|app|io|xyz|net|org|tw|me)\b", re.I)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\uFE0F\u200D\u20E3]")

# 整份報告都不能出現（與 packs/runner.py 的 BANNED 相同；Hyperliquid 先經過 mask）
BANNED = ("OKX", "CryptoQuant", "CQ", "Hyperliquid", "已移除", "現價來源", "台北時間", "數天", "數週", "鋒哥", "街哥")
# 以下只檢查新段落內文
_SOURCES = ("OKX", "CryptoQuant", "CQ", "Binance", "Gate", "Bitget", "Bybit", "Bitfinex", "Coinbase", "Deribit",
            "Chainlink", "Coinglass", "Glassnode", "Coin Metrics", "幣安", "鋒哥", "街哥", "資料來源", "現價來源")
_WORDS = ("已移除", "台北時間", "數天", "數週", "比特幣", "bitcoin")
_JARGON = ("永續", "名目", "對沖", "多空比", "槓桿", "合約", "未平倉", "資金費率", "保證金", "持倉量", "清算", "爆倉", "基差")
_ADVICE = ("建議", "買進", "買入", "賣出", "做多", "做空", "追多", "追空", "進場", "出場", "停損", "停利", "加碼", "減碼",
           "抄底", "布局", "佈局", "應該", "可以買", "可以賣", "適合", "跟單")
_DISCLAIMER = ("僅供參考", "不構成", "非投資", "投資有風險", "風險自負", "盈虧自負", "謹慎", "免責")


def _numbers(text: str) -> list[str]:
    """去掉千分位與多餘的零，2,700 與 2700.0 視為同一個數字。"""
    out = []
    for raw in _NUMBER.findall(text):
        out.append(format(Decimal(raw.replace(",", "")).normalize(), "f"))
    return out


def mask_hl_whale_section(text: str, kind: str = "summary") -> str:
    """把允許的 Hyperliquid 換成中性字樣，其他字元不動。

    只放行合格新段落的標題，以及該段內文的「Hyperliquid 大戶」。段落不存在、重複、前一行不是分隔線，
    或 kind 不是 "summary"（例如 "forecast"）時，原文完全不變，既有檢查會照常判違規。
    """
    span = _section_span(text) if kind == "summary" else None
    if span is None:
        return text
    a, b = span
    return text[:a] + _ALLOWED_PHRASE.sub(NEUTRAL_NAME, text[a:b]) + text[b:]


def check_hl_whale_section(section: str, current_estimated: bool | None = None,
                           compare_estimated: bool | None = None) -> list[str]:
    """檢查新段落本身，回傳違規說明；空清單代表通過。

    current_estimated／compare_estimated 有給時，另外核對估算措辭；沒有比較日時 compare_estimated 給 None。
    """
    title, _, body = section.partition("\n")
    bad = []
    if title != TITLE:
        bad.append("標題不符")
    if not body.strip():
        return bad + ["內文是空的"]
    if "\n" in body:
        bad.append("內文只能有一行")
    if not body.endswith("。") or not 1 <= len(re.findall(r"[。！？!?]", body)) <= 2:
        bad.append("內文必須是一到兩句完整句子")

    rest = _STAMP.sub("", body)      # 合格時間的數字不列入以下檢查
    if _LOOSE_TIME.search(rest):
        bad.append("時間格式不是 MM/DD HH:MM")
    if _TIMEZONE.search(rest):
        bad.append("內文有時區")
    if _BRACKETS.search(rest):
        bad.append("內文有括號")
    nums = _numbers(rest)
    bad += [f"數字重複：{n}" for n in sorted({n for n in nums if nums.count(n) > 1})]

    latin = _ALLOWED_PHRASE.sub("", rest)
    if re.search("hyperliquid", latin, re.I):
        bad.append("Hyperliquid 只能寫成「Hyperliquid 大戶」")
    low = latin.lower()
    for label, words in (("來源名稱", _SOURCES), ("禁用詞", _WORDS), ("術語", _JARGON), ("投資建議", _ADVICE), ("免責聲明", _DISCLAIMER)):
        bad += [f"{label}：{w}" for w in words if w.lower() in low]
    other = sorted({w for w in re.findall(r"[A-Za-z]+", latin) if w != "BTC" and w.lower() != "hyperliquid"})
    if other:
        bad.append("未允許的英文字：" + "、".join(other))
    if _URL.search(body):
        bad.append("內文有網址")
    if _EMOJI.search(section):
        bad.append("有 emoji")

    # 估算措辭：目前值看「初估淨／初估多空」，比較看「初步估算」，比較日看「的初估值」
    cur_mark = bool(re.search(r"初估(?:淨[多空]|多空)", body))
    calc_mark, prev_mark = "初步估算" in body, "的初估值" in body
    if current_estimated is True:
        if not cur_mark:
            bad.append("目前值是估算，內文沒有寫初估")
        if compare_estimated is not None and not calc_mark:
            bad.append("目前值是估算，比較沒有寫明初步估算")
    if current_estimated is False and (cur_mark or calc_mark):
        bad.append("目前值不是估算，內文卻寫成估算")
    if compare_estimated is True and not prev_mark:
        bad.append("比較日是估算，內文沒有寫明初估值")
    if compare_estimated is False and prev_mark:
        bad.append("比較日不是估算，內文卻寫成初估值")
    return bad


def find_number_conflicts(summary: str) -> list[str]:
    """新段落的數值若已出現在同一則 summary_text 的其他段落，列出來；只回報，不改數值。"""
    span = _section_span(summary)
    if span is None:
        return []
    mine = _numbers(_STAMP.sub("", summary[span[0]:span[1]]))
    others = set(_numbers(summary[:span[0]] + "\n" + summary[span[1]:]))
    return sorted({n for n in mine if n in others})


def check_report(summary: str, forecast: str = "", current_estimated: bool | None = None,
                 compare_estimated: bool | None = None) -> dict:
    """整份報告的檢查。number_conflicts 只是提醒，不併入 violations。

    既有段落只查禁用詞；原文本來就有的括號或重複數字不算違規。
    """
    span = _section_span(summary)
    bad = []
    if summary.count(TITLE) > 1:
        bad.append("新段落重複出現")
    elif TITLE in summary and span is None:
        bad.append("新段落標題不是獨立一行，或前一行不是分隔線")
    if span:
        bad += ["新段落：" + x for x in check_hl_whale_section(summary[span[0]:span[1]], current_estimated, compare_estimated)]
        titles = [ln for _, ln in _lines(summary) if ln in (TITLE, ANCHOR_AFTER, ANCHOR_BEFORE)]
        if titles != [t for t in (ANCHOR_AFTER, TITLE, ANCHOR_BEFORE) if t in titles]:
            bad.append("新段落不在【大戶】之後、【未平倉量】之前")
    for name, text in (("summary_text", mask_hl_whale_section(summary)), ("forecast_text", forecast)):
        bad += [f"{name} 出現禁用字：{w}" for w in BANNED if w in text]
    return {"section_present": span is not None, "violations": bad, "number_conflicts": find_number_conflicts(summary)}


# ───────────── 命令列 ─────────────

def describe(payload: dict) -> dict:
    """CLI 輸出：標明資料定義、基準日與估算狀態，方便人工核對。"""
    series = convert_site_json(payload)
    cur, prev = _select(_normalize(series))
    point = lambda p: p and {"utc_date": str(p[0]), "net_btc": p[1], "estimated": p[2]}  # noqa: E731
    return {
        "definition": payload.get("definition"),
        "definition_is_new": payload.get("definition") == EXPECTED_DEFINITION,
        "stale": payload.get("stale"),
        "points_count": len(series),
        "points_with_estimated_field": sum("estimated" in p for p in payload["points"]),
        "current_daily_point": point(cur),
        "compare_daily_point": point(prev),
        "section_text": build_hl_whale_section(series),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="讀本機 hl-whale-btc-net.json，試印新段落（不連網、不寫檔）")
    ap.add_argument("--json", required=True, help="本機 JSON 檔路徑")
    a = ap.parse_args(argv)
    with open(a.json, encoding="utf-8") as fh:
        payload = json.load(fh)
    print(json.dumps({"source_file": a.json, **describe(payload)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
