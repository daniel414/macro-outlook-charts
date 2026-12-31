#!/usr/bin/env bash
# Self-check before each /btc routine run. Restores missing scripts from daniel414/macro-outlook-charts scripts/btc,
# refreshes out/repo_state/onchain_latest.json from private macro-outlook-media, recreates out/ dirs, rebuilds .venv,
# restarts the collector. Never overwrites a local file that differs from repo.
# Output: one "SELFHEAL ..." summary line; "WARN ..." lines on failure.
cd "$(dirname "$0")"
export TZ=Asia/Taipei
REPO=https://github.com/daniel414/macro-outlook-charts.git
TMP=/tmp/selfheal_repo
SYNC="btc_structure.py ls_section.py posdata.py positioning_grid.py range_body.py cq_consensus.py whale_delta_chart.py fengge_section.py selfheal.sh chainlink_price.py leverage_cvd.py spot_klines.py ensure_collector.sh sched/collector_watchdog.py collect_loop.sh run_collect.sh"
LOCALONLY="publish_btc.py config.json"   # repo copy is the GitHub Actions fallback / older calibration: restore only if missing
fixed=(); diff=(); warn=0
w(){ echo "WARN selfheal: $*"; warn=1; }
# 還原單一檔案：先寫暫存檔再改名，中斷時不會留下半個檔案；.sh 補上執行權限
restore(){
  mkdir -p "$(dirname "$2")" && cp "$1" "$2.selfheal.tmp" || { rm -f "$2.selfheal.tmp"; return 1; }
  case "$2" in *.sh) chmod +x "$2.selfheal.tmp" || return 1;; esac
  mv -f "$2.selfheal.tmp" "$2"
}
# charts repo still holds large historical btc/*.jpg (~500MB tarball); full clone hangs/times out on this box.
# Sparse + blobless fetch of scripts/btc only (~2MB) — same approach Actions checkout uses.
rm -rf "$TMP"
if ! timeout 90 git -c credential.helper= clone -q --depth 1 --filter=blob:none --sparse "$REPO" "$TMP" 2>/dev/null; then
  w "repo clone failed"
elif ! (cd "$TMP" && timeout 60 git -c credential.helper= sparse-checkout set scripts/btc >/dev/null 2>&1); then
  w "repo clone failed"
fi
R="$TMP/scripts/btc"
for f in $SYNC $LOCALONLY; do
  if [ ! -f "$f" ]; then
    if [ -f "$R/$f" ]; then restore "$R/$f" "$f" && fixed+=("restored:$f") || w "restore $f failed"
      case " $LOCALONLY " in *" $f "*) w "$f restored from repo fallback copy; check it";; esac
    else w "$f missing and not in repo"; fi
  elif [ -f "$R/$f" ] && ! case " $LOCALONLY " in *" $f "*) true;; *) false;; esac; then
    [ "$(sha1sum <"$f")" = "$(sha1sum <"$R/$f")" ] || diff+=("$f")
  fi
done
# cryptochan on-chain signals (onchain/, added 2026-10-24): restore only if missing
mkdir -p onchain/cryptochan
for f in cryptochan_signals.py cryptochan/LIVE.json; do
  if [ ! -f "onchain/$f" ]; then
    if [ -f "$R/onchain/$f" ]; then cp "$R/onchain/$f" "onchain/$f" && fixed+=("restored:onchain/$f") || w "restore onchain/$f failed"
    else w "onchain/$f missing and not in repo"; fi
  fi
done
# onchain_latest.json lives in private macro-outlook-media (not public charts). Fetch via Contents API.
# Scripts SYNC/differ still use charts clone above. Tokens from env or local .env (never printed).
[ -f .env ] && set -a && . ./.env && set +a
mkdir -p out/repo_state; OJ=out/repo_state/onchain_latest.json
fetch_media_onchain() {
  python3 - "$OJ" <<'PY'
import json, os, sys, base64, urllib.request
out = sys.argv[1]
tok = os.environ.get("MEDIA_REPO_TOKEN") or os.environ.get("GH_CHARTS_TOKEN") or ""
if not tok:
    sys.stderr.write("no token\n"); sys.exit(2)
req = urllib.request.Request(
    "https://api.github.com/repos/daniel414/macro-outlook-media/contents/btc/onchain_latest.json",
    headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json", "User-Agent": "btc-selfheal"},
)
with urllib.request.urlopen(req, timeout=60) as r:
    meta = json.load(r)
data = base64.b64decode(meta["content"])
j = json.loads(data)
if "date" not in j:
    sys.stderr.write("bad onchain json\n"); sys.exit(3)
tmp = out + ".tmp"
open(tmp, "wb").write(data)
os.replace(tmp, out)
print(j["date"])
PY
}
if OJ_DATE=$(fetch_media_onchain); then
  fixed+=("onchain:media:$OJ_DATE")
else
  # fallback: charts clone path (usually absent after media split)
  if [ -f "$TMP/btc/onchain_latest.json" ]; then
    if [ ! -f "$OJ" ]; then cp "$TMP/btc/onchain_latest.json" "$OJ" && fixed+=("restored:$OJ") || w "restore $OJ failed"
    elif ! cmp -s "$OJ" "$TMP/btc/onchain_latest.json"; then cp "$TMP/btc/onchain_latest.json" "$OJ"; fi
  else
    [ -f "$OJ" ] || w "$OJ missing (media fetch failed and not in charts)"
    w "media onchain fetch failed (using local if present)"
  fi
fi
[ -f "$OJ" ] && { age=$(( ($(date +%s)-$(date -d "$(python3 -c "import json;print(json.load(open('$OJ'))['date'])" 2>/dev/null || echo 1970-01-01)" +%s))/3600 )); [ $age -le 30 ] || w "onchain_latest.json stale ${age}h"; }

[ -d btcsent ] || { cp -r "$R/btcsent" btcsent 2>/dev/null && fixed+=("restored:btcsent") || w "btcsent missing"; }
for d in out out/positioning out/publish out/grid out/kol out/short_model state/short_model; do [ -d "$d" ] || { mkdir -p "$d"; fixed+=("mkdir:$d"); }; done
if ! .venv/bin/python -c "import requests,numpy,pandas,matplotlib,PIL,bs4" 2>/dev/null; then
  python3 -m venv .venv && .venv/bin/pip install -q requests numpy pandas matplotlib pillow beautifulsoup4 yt_dlp curl_cffi scrapling >/dev/null 2>&1 \
    && fixed+=("venv-rebuilt") || w ".venv rebuild failed"
fi
tz=$(date +%Z%z); [ "$tz" = "CST+0800" ] || w "TZ is $tz (expected CST+0800)"
if [ "$(readlink -f /etc/localtime)" != "/usr/share/zoneinfo/Asia/Taipei" ]; then
  (sudo -n ln -sf /usr/share/zoneinfo/Asia/Taipei /etc/localtime 2>/dev/null && fixed+=("system-tz")) || w "system tz not Asia/Taipei (script uses TZ env)"
fi
# 收集器停止或卡住都交給看門狗檢查一次：由它記下重啟前最後資料時間、重啟並寫 mech 告警
# --source selfheal 的 check 會把這裡的環境轉交給收集器（每小時 onchain watch 需要）；install／daemon 一律清理環境
WD=sched/collector_watchdog.py
cw=$(/usr/bin/python3 -I "$WD" check --source selfheal 2>&1); cwline=$(grep -m1 '^CHECK ' <<<"$cw")
case "$cwline" in
  "CHECK ok "*) ;;
  "CHECK replaced "*) fixed+=("collector-env-restored");;
  "CHECK envbusy "*) echo "SELFHEAL note: ${cwline#CHECK envbusy }";;
  "CHECK restarted "*) fixed+=("collector-restarted");;
  "CHECK nodata "*) fixed+=("collector-restarted"); w "收集器停擺後已啟動，尚未確認新資料";;
  "CHECK hold "*|"CHECK grace "*|"CHECK waiting "*|"CHECK failed "*) w "收集器檢查：${cwline#CHECK }";;
  *) w "看門狗檢查沒有結果（$(tail -n 1 <<<"$cw" | cut -c1-200)）"
     # 看門狗本身不可用時的後備：維持原本的重啟行為，但不會有停擺告警
     if [ ! -e data/maint_hold ] && [ ! -e maint_hold ] && ! ./ensure_collector.sh --find >/dev/null 2>&1; then
       ./ensure_collector.sh >/dev/null 2>&1 && fixed+=("collector-restarted")
     fi;;
esac
pid=$(./ensure_collector.sh --find 2>/dev/null) || w "collector not running"
iw=$(/usr/bin/python3 "$WD" install 2>&1); iwline=$(grep -m1 '^INSTALL ' <<<"$iw")
case "$iwline" in
  "INSTALL already "*) ;;
  "INSTALL started "*) fixed+=("watchdog-started");;
  "INSTALL replaced "*) fixed+=("watchdog-restarted");;
  *) w "看門狗未執行（$(tail -n 1 <<<"${iwline:-$iw}" | cut -c1-200)）";;
esac
[ ${#diff[@]} -gt 0 ] && echo "SELFHEAL note: local differs from repo (not overwritten): ${diff[*]}"
echo "SELFHEAL $([ $warn = 0 ] && echo OK || echo WARN) tz=$tz collector=${pid:-none} fixed=[${fixed[*]}] differ=[${diff[*]}]"
