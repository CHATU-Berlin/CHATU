#!/bin/bash

date

# Simplified: read conda_path with a one-liner Python (no jq)
CONDA_PATH=$(python -c 'import json,os,sys; p="config_local.json" if os.path.exists("config_local.json") else "config.json"; print((json.load(open(p)) or {}).get("conda_path",""))' )
[ -z "$CONDA_PATH" ] && { echo "conda_path not found in config_local.json or config.json"; exit 1; }
. "$CONDA_PATH"
conda activate scraper
# Ensure python can import 'chatu' when running from chatu/
export PYTHONPATH="${PYTHONPATH}:$(pwd)/.."

# Read bot names from config (simple one-liner, PYTHONPATH already set)
bots=$(python -c 'from chatu.chatu_lib.config import Config; print(" ".join(Config().get("bots") or []))')

date > data/logs/check_python.log 2>&1
for bot in $bots; do
  python main.py "$bot" --check >> data/logs/check_python.log 2>&1
done

if [ $(python main.py chatu -cv production) == True ]; then
  echo "Production"
else
  echo "Development"
fi

#pwd >> /home/chatu/dev/chatu/test.log

#git pull
#git add logging
#git add data/logs/
#git add data/stats.csv
#git add data/logs.csv
#git add data/logs/stats.log
#git commit -m "AUTOMATIC: logging"
#git push


date