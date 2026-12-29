#!/usr/bin/env python3
"""/btc 大戶卡與大戶文字段共用的資料：抓網站公開 JSON、檢查、產生文字段。只用標準函式庫。

檢查規則照 2026-12-29 定稿預覽 hl_whale_chart.py 的 load_whale：定義不符、過期、最新一日缺值都算失敗。
失敗就是沒有資料：不讀舊檔、不用範例、不補值。publish_btc.py／fallback_btc.py 抓一次，卡片與文字用同一份。

驗收用開關（預設關閉）：BTC_HL_WHALE_FAIL=1 模擬抓取失敗。
"""
import json, math, os, time, urllib.request
from datetime import datetime, timezone

import hl_whale_section as S

URL = "https://4dan.app/data/hl-whale-btc-net.json"
MAX_AGE_H = 12   # updatedUtc 超過幾小時算過期（預覽 load_whale 的值）
UTC = timezone.utc

def finite(v, positive=False):
    if v is None or isinstance(v, bool): return None
    try: x = float(v)
    except (TypeError, ValueError, OverflowError): return None
    if not math.isfinite(x) or (positive and x <= 0): return None
    return x

def fetch():
    if os.environ.get("BTC_HL_WHALE_FAIL", "").strip().lower() in ("1", "true", "yes", "on"):
        raise RuntimeError("BTC_HL_WHALE_FAIL=1，模擬大戶資料失敗")
    for i in range(3):
        try:
            req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=20) as r: return json.loads(r.read())
        except Exception:
            if i == 2: raise
            time.sleep(2)

def load_whale(d, now):
    """回傳 (points, 失敗原因)。points 每項 {day, value, price, estimated}，依日期排序；缺漏日 value 是 None，不補值。"""
    try:
        if not isinstance(d, dict): return None, "資料格式不正確"
        if d.get("stale") is True: return None, "資料更新延遲"
        if d.get("stale") not in (False, None): return None, "資料狀態不正確"
        if d.get("definition") != S.EXPECTED_DEFINITION: return None, "資料定義不符"
        updated = datetime.fromisoformat(str(d.get("updatedUtc")).replace("Z", "+00:00"))
        if updated.tzinfo is None: return None, "資料時間無法確認"
        age = (now - updated).total_seconds()
        if age > MAX_AGE_H * 3600: return None, f"資料已過期（{age / 3600:.1f} 小時前更新，上限 {MAX_AGE_H} 小時）"
        if age < -3600: return None, "資料時間異常"
        raw = d.get("points")
        if not isinstance(raw, list) or not raw: return None, "沒有大戶淨部位資料"
        points = []
        for p in raw:
            if not isinstance(p, dict): return None, "資料格式不正確"
            est = p.get("estimated", False)
            if not isinstance(est, bool): return None, "估算標記不正確"
            points.append({"day": datetime.strptime(p["time"], "%Y-%m-%d").date(),
                           "value": None if p.get("missing") is True else finite(p.get("value")),
                           "price": finite(p.get("btcPrice"), True), "estimated": est})
        points.sort(key=lambda p: p["day"])
        if len({p["day"] for p in points}) != len(points): return None, "資料日期重複"
        last, today = points[-1], now.astimezone(UTC).date()
        if (today - last["day"]).days > 1: return None, "資料已過期（最新一日是 " + last["day"].isoformat() + "）"
        if last["day"] > today: return None, "資料時間異常"
        if last["value"] is None: return None, "最新大戶淨部位缺漏"
        return points, None
    except Exception as e:
        return None, f"大戶資料無法讀取（{type(e).__name__}）"

def section(points):
    """文字段（標題加一行內文），句子規則全在 hl_whale_section.py。"""
    return S.build_hl_whale_section([{"time": p["day"].isoformat(), "net_btc": p["value"], "estimated": p["estimated"]} for p in points])

def load(now=None):
    """抓一次並檢查。回傳 (payload, 文字段, 失敗原因)；失敗時前兩項是 None 與 ""。"""
    try: d = fetch()
    except Exception as e: return None, "", f"抓取失敗 {type(e).__name__}: {e}"
    points, reason = load_whale(d, now or datetime.now(UTC))
    if reason: return None, "", reason
    return d, section(points), None
