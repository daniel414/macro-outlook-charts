#!/usr/bin/env bash
# Runs run_collect.sh every 15 minutes, aligned to :00/:15/:30/:45 (UTC+8 box clock).
cd "$(dirname "$0")"
echo $$ > data/.collect_loop.pid
while true; do
  echo "[$(date '+%F %T')] collect start" >> logs/collect_loop.log
  ./run_collect.sh
  echo "[$(date '+%F %T')] collect end (exit $?)" >> logs/collect_loop.log
  # 2026-12-14 省額度改造：機械日工作（品質 07:30、Coin Metrics 08:20、盤整突破 08:25），每天各一次，異常才寫 state/mech_alerts.flag
  timeout 1500 .venv/bin/python sched/mech_jobs.py tick >> logs/mech_jobs.log 2>&1 || echo "[$(date '+%F %T')] mech_jobs tick exit $?" >> logs/mech_jobs.log
  now=$(date +%s); next=$(( (now/900 + 1) * 900 ))
  # poll the wall clock in short sleeps: a single long sleep oversleeps after the box is suspended
  while [ "$(date +%s)" -lt "$next" ]; do sleep 20; done
done
