#!/bin/bash
# HQ fix2: taiwan regex / cyber window / jp-defense stale press releases.
# Idempotent. Backs up replaced files with date suffix.
set -e
RAW="https://raw.githubusercontent.com/opoverwatch-jp/hq/main"
STAMP=$(date +%Y%m%d)

# 1) exporter.py (cyber 7-day fallback, sort by real pub date, drop >30d stale)
cp -n ~/hq-exporter/exporter.py ~/hq-exporter/exporter.py.bak-$STAMP 2>/dev/null || true
curl -sL "$RAW/exporter.py" -o ~/hq-exporter/exporter.py.new
python3 -m py_compile ~/hq-exporter/exporter.py.new
mv ~/hq-exporter/exporter.py.new ~/hq-exporter/exporter.py

# 2) periphery-bot.py (Taiwan News headline regex: "7 Chinese ships, 3 military aircraft")
cp -n ~/periphery-bot/bot.py ~/periphery-bot/bot.py.bak-$STAMP 2>/dev/null || true
curl -sL "$RAW/periphery-bot.py" -o ~/periphery-bot/bot.py.new
python3 -m py_compile ~/periphery-bot/bot.py.new
mv ~/periphery-bot/bot.py.new ~/periphery-bot/bot.py

# 3) diagnostics + ensure cyber cron exists (*/30)
echo "--- cyber-bot data ---"; ls -lt ~/cyber-bot/data/ 2>/dev/null | head -5
echo "--- crontab (cyber/periphery) ---"; crontab -l 2>/dev/null | grep -E "cyber|periphery" || echo "(none)"
if ! crontab -l 2>/dev/null | grep -q "cyber-bot"; then
  (crontab -l 2>/dev/null; echo "*/30 * * * * cd ~/cyber-bot && python3 bot.py >> ~/cyber-bot/cron.log 2>&1 # cyber-bot") | crontab -
  echo "cyber cron added"
fi

# 4) run periphery once (backfill taiwan if today's headline is in feed) + exporter
cd ~/periphery-bot && python3 bot.py || true
cd ~/hq-exporter && python3 exporter.py --force || true
echo "FIX2 DONE"
