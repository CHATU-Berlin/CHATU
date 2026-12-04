#!/bin/bash

date

. $(grep -oP '"conda_path":\s*"\K[^"]+' "$(jq -e 'has("conda_path")' config_local.json >/dev/null 2>&1 && echo config_local.json || echo config.json)")
conda activate scraper

bots=$(python main.py --list-managers)

for bot in $bots; do
  if [ "$bot" = "chatu" ]; then
    continue
  fi
  echo "Initial setup for ${bot} starting."
  log_file="data/logs/retrain_python_${bot}.log"
  date > "$log_file" 2>&1
  python main.py "$bot" --scrape --generate --train >> "$log_file" 2>&1
  echo "Initial setup for ${bot} done."
done

# we want to generate the master bot last because it needs all the other training data to work
log_file="data/logs/retrain_python_chatu.log"
date > "$log_file" 2>&1
python main.py chatu --scrape --generate --train >> "$log_file" 2>&1

date
