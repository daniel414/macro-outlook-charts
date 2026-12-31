"""OKX retail-positioning series (keyless public API; Binance futures return HTTP 451 from this box).

  ls_account_ratio : long/short ACCOUNT ratio of BTC-USDT-SWAP (accounts net long / accounts net short),
                     periods 5m / 1H / 4H / 1D. OKX serves at most 1440 bars per period (1D: since 2024-01-01).
  funding_realized : realized 8h funding rate of BTC-USDT-SWAP (OKX history endpoint serves ~3 months).

Stored in data/positioning2.db table `positioning` (moved out of sentiment.db 2026-10-24; open with pos_con()).
Research (experiments P1/P1b, 2026-10-09): the 4H L/S account ratio is LOWER at swing highs and HIGHER at swing
lows even after removing price (BH-significant), i.e. it marks swings COINCIDENTALLY; it has no next-bar lead and
no out-of-sample contrarian-zone edge -> shown as context, never as a signal, no zones.
"""
import json, time, urllib.request
from .common import log, CONFIG

SCHEMA = """CREATE TABLE IF NOT EXISTS positioning (
    source TEXT NOT NULL, inst TEXT NOT NULL, metric TEXT NOT NULL, period TEXT NOT NULL,
    ts INTEGER NOT NULL,          -- unix seconds UTC as reported by OKX
    value REAL, fetched_utc INTEGER,
    PRIMARY KEY (source, inst, metric, period, ts));"""


def pos_con():
    """Connection to data/positioning2.db (holds the `positioning` table since 2026-10-24)."""
    import os, sqlite3
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "positioning2.db")
    con = sqlite3.connect(p, timeout=120); con.execute("PRAGMA busy_timeout=120000")
    con.executescript(SCHEMA)
    return con


def cfg():
    return CONFIG.get("positioning") or {"enabled": True, "inst": "BTC-USDT-SWAP", "periods": ["5m", "1H", "4H", "1D"]}






def update(con, backfill=False, max_pages=None):
    """OKX 收集已永久停用，不連網、不寫入。"""
    return 0


def load(con, metric, period, start=None, end=None, inst=None):
    import pandas as pd
    con.executescript(SCHEMA)
    q = "SELECT ts, value FROM positioning WHERE 0 AND source='okx' AND inst=? AND metric=? AND period=?"  # OKX 歷史資料不再提供給發布內容
    p = [inst or cfg().get("inst", "BTC-USDT-SWAP"), metric, period]
    if start is not None:
        q += " AND ts >= ?"; p.append(int(start))
    if end is not None:
        q += " AND ts < ?"; p.append(int(end))
    df = pd.read_sql_query(q + " ORDER BY ts", con, params=p)
    return df.set_index("ts")["value"]
