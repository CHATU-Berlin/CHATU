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
bots=$(python -c 'from chatu.chatu_lib.config import Config; bots = Config().get("bots") or []; print(" ".join(bots))' 2>/dev/null)

for bot in $bots; do
  if [ "$bot" = "chatu" ]; then
    continue
  fi
  echo "Initial setup for ${bot} starting."
  log_file="data/logs/retrain_python_${bot}.log"
  date > "$log_file" 2>&1
  # Run initial_setup first to create Rasa project files, then scrape/generate/train
  python main.py "$bot" --initial_setup >> "$log_file" 2>&1
  python main.py "$bot" --scrape --generate --train >> "$log_file" 2>&1
  echo "Initial setup for ${bot} done."
done

# we want to generate the master bot last because it needs all the other training data to work
echo "Initial setup for chatu starting."
log_file="data/logs/retrain_python_chatu.log"
date > "$log_file" 2>&1
python main.py chatu --initial_setup >> "$log_file" 2>&1
python main.py chatu --scrape --generate --train >> "$log_file" 2>&1
echo "Initial setup for chatu done."

date