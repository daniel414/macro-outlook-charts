#!/usr/bin/env bash
# Start the 15-minute collector loop if it isn't already running.
# 用 /proc 的 argv 與 cwd 辨識收集器（不相信 pid 檔），並以短鎖避免同時啟動。
# 收集器繼承呼叫者的環境（每小時 onchain watch 需要其中的金鑰）；看門狗 daemon 呼叫時傳入的是清理後的環境。
# ensure_collector.sh --find：只印出執行中的收集器 pid（沒有則 exit 1），不改檔、不啟動。
cd "$(dirname "$0")" || exit 1
ROOT=$(pwd -P)

# 印出本目錄的收集器 pid（每行一個）；排除 zombie、編輯器／tail 等只是帶到檔名的程序，以及迴圈暫時 fork 的子 shell
find_collector() {
  local d p i a st script skip
  local -a argv f
  local -A parent=()
  for d in /proc/[0-9]*; do
    p=${d#/proc/}
    argv=()
    { mapfile -d '' -t argv < "$d/cmdline"; } 2>/dev/null || continue
    [ ${#argv[@]} -ge 2 ] || continue
    a=${argv[0]##*/}
    case "${a#-}" in bash|sh|dash) ;; *) continue;; esac
    script=""; skip=0
    for ((i=1; i<${#argv[@]}; i++)); do
      case "${argv[i]}" in
        --*) ;;
        -*[cn]*) skip=1; break;;
        -*) ;;
        *) script=${argv[i]}; break;;
      esac
    done
    [ $skip = 0 ] && [ "${script##*/}" = "collect_loop.sh" ] || continue
    [ "$(readlink "$d/cwd" 2>/dev/null)" = "$ROOT" ] || continue
    case "$script" in /*) [ "$(readlink -f "$script")" = "$(readlink -f "$ROOT/collect_loop.sh")" ] || continue;; esac
    st=""
    { read -r st < "$d/stat"; } 2>/dev/null
    [ -n "$st" ] || continue
    read -r -a f <<< "${st##*) }"
    case "${f[0]}" in Z|X) continue;; esac
    parent[$p]=${f[1]}
  done
  for p in "${!parent[@]}"; do
    [ -n "${parent[${parent[$p]}]:-}" ] || echo "$p"
  done | sort -n
}

if [ "$1" = "--find" ]; then
  pid=$(find_collector | head -n 1)
  [ -n "$pid" ] || exit 1
  echo "$pid"; exit 0
fi

mkdir -p data logs || { echo "無法建立 data／logs 目錄" >&2; exit 1; }
exec 9>data/.ensure_collector.lock || { echo "無法開啟啟動鎖" >&2; exit 1; }
flock -w 20 9 || { echo "收集器啟動鎖逾時，未啟動" >&2; exit 1; }

pid=$(find_collector | head -n 1)
if [ -n "$pid" ]; then
  # 其他檢查仍會讀 pid 檔；內容失效時改回實際 pid
  if [ "$(cat data/.collect_loop.pid 2>/dev/null)" != "$pid" ]; then
    echo "$pid" > data/.collect_loop.pid.tmp && mv -f data/.collect_loop.pid.tmp data/.collect_loop.pid
  fi
  echo "collector running (pid $pid)"; exit 0
fi

setsid nohup ./collect_loop.sh >/dev/null 2>&1 < /dev/null 9>&- &
sleep 1
for _ in 1 2 3 4 5 6 7 8; do
  pid=$(find_collector | head -n 1)
  [ -n "$pid" ] && break
  sleep 0.5
done
[ -n "$pid" ] || { echo "收集器啟動後立即結束或無法啟動" >&2; exit 1; }
echo "collector started (pid $pid)"
