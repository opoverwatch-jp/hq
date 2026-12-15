#!/bin/bash
# HQ fix3: jp-defense stream filled with old Kawasaki Heavy press releases.
# Cause: KHI index page lists archive links back to 2010; seen-trimming
# (2000 cap) evicted the oldest, so every poll re-emitted them as new,
# undated, and the exporter dated them by found_at (today).
# Fix: URL-embedded publication date in both bot and exporter; items
# older than 30 days are never emitted/shown. Idempotent, backups kept.
set -e
RAW="https://raw.githubusercontent.com/opoverwatch-jp/hq/main"
STAMP=$(date +%Y%m%d)

# 1) exporter.py (URL-date extraction + stale drop for all streams)
cp -n ~/hq-exporter/exporter.py ~/hq-exporter/exporter.py.bak-$STAMP 2>/dev/null || true
curl -sL "$RAW/exporter.py" -o ~/hq-exporter/exporter.py.new
python3 -m py_compile ~/hq-exporter/exporter.py.new
mv ~/hq-exporter/exporter.py.new ~/hq-exporter/exporter.py

# 2) jp-defense bot.py (page items get URL date; >30d never emitted;
#    per-poll cap 25; seen cap 2000 -> 10000)
cp -n ~/jp-defense-bot/bot.py ~/jp-defense-bot/bot.py.bak-$STAMP 2>/dev/null || true
curl -sL "$RAW/jp-defense-bot.py" -o ~/jp-defense-bot/bot.py.new
python3 -m py_compile ~/jp-defense-bot/bot.py.new
mv ~/jp-defense-bot/bot.py.new ~/jp-defense-bot/bot.py

# 3) republish hq.json now (exporter filter cleans today's polluted log)
cd ~/hq-exporter && python3 exporter.py --force || true
echo "--- jp-defense top ---"
python3 - <<'PY'
import json
d = json.load(open("/root/hq-exporter/hq.json"))
s = d["streams"]["jp-defense"]
print("count:", len(s["items"]))
for i in s["items"][:5]:
    print(i["dt"][:10], i["source"], i["title"][:50])
PY
echo "FIX3 DONE"
