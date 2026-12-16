#!/bin/bash
# HQ fix4: Taiwan numbers stopped at 2026-12-06.
# Causes: (1) ships-only headlines ("Taiwan tracks 8 Chinese ships",
# aircraft=0 days) matched no regex; (2) number extraction only ran on
# unseen headlines, so headlines first seen before the fix2 regex widening
# were never recorded. Fix: ships-only => aircraft 0, extraction on every
# fetched headline (21-day backfill), two extra Taiwan News queries.
# Idempotent; dated backup kept. Aborts if the published file is not fix4.
set -e
RAW="https://raw.githubusercontent.com/opoverwatch-jp/hq/main"
STAMP=$(date +%Y%m%d)
[ -f ~/periphery-bot/bot.py ] || { echo "ERROR: ~/periphery-bot/bot.py not found"; exit 1; }

cp -n ~/periphery-bot/bot.py ~/periphery-bot/bot.py.bak-$STAMP 2>/dev/null || true
curl -fsSL "$RAW/periphery-bot.py" -o ~/periphery-bot/bot.py.new
grep -q "fix4:" ~/periphery-bot/bot.py.new || { echo "ERROR: published periphery-bot.py is not fix4 yet; nothing changed"; rm -f ~/periphery-bot/bot.py.new; exit 1; }
python3 -m py_compile ~/periphery-bot/bot.py.new
mv ~/periphery-bot/bot.py.new ~/periphery-bot/bot.py

# one poll now: backfills Taiwan numbers from headlines still in the feed
cd ~/periphery-bot && python3 bot.py || true
# republish hq.json immediately
cd ~/hq-exporter && python3 exporter.py --force || true
echo "--- taiwan latest ---"
python3 - <<'PY'
import json, os
p = os.path.expanduser("~/hq-exporter/hq.json")
d = json.load(open(p))
print("generated_at:", d.get("generated_at"))
for r in d.get("taiwan", [])[-5:]:
    print(r["date"], "aircraft", r["aircraft"], "vessels", r["vessels"])
PY
echo "FIX4 DONE"
