#!/bin/bash
set -e
mkdir -p ~/hq-exporter
if [ ! -f ~/hq-exporter/.env ]; then
  read -p "GitHub token: " TOKEN < /dev/tty
  echo "GITHUB_TOKEN=$TOKEN" > ~/hq-exporter/.env
fi
curl -sL https://raw.githubusercontent.com/opoverwatch-jp/hq/main/exporter.py -o ~/hq-exporter/exporter.py
python3 ~/hq-exporter/exporter.py
curl -sL https://raw.githubusercontent.com/opoverwatch-jp/hq/main/periphery-bot.py -o /tmp/periphery-bot.py
cp ~/periphery-bot/bot.py ~/periphery-bot/bot.py.bak-20261213
cp /tmp/periphery-bot.py ~/periphery-bot/bot.py
python3 -m py_compile ~/periphery-bot/bot.py && echo periphery OK
(crontab -l 2>/dev/null | grep -v hq-exporter; echo '*/10 * * * * cd ~/hq-exporter && python3 exporter.py >> ~/hq-exporter/exporter.log 2>&1 # hq-exporter') | crontab -
crontab -l | tail -3
echo INSTALL DONE
