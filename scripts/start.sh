#!/usr/bin/bash

date

# Simplified: read conda_path with a one-liner Python (no jq)
CONDA_PATH=$(python -c 'import json,os,sys; p="config_local.json" if os.path.exists("config_local.json") else "config.json"; print((json.load(open(p)) or {}).get("conda_path",""))' )
[ -z "$CONDA_PATH" ] && { echo "conda_path not found in config_local.json or config.json"; exit 1; }
. "$CONDA_PATH"
conda activate scraper
# Ensure python can import 'chatu' when running from chatu/
export PYTHONPATH="${PYTHONPATH}:$(pwd)/.."

folder=bots

# Iterate bots from config (simple one-liner, PYTHONPATH already set)
for bot in $(python -c 'from chatu.chatu_lib.config import Config; print(" ".join(Config().get("bots") or []))')
do
  if [[ "$bot" == "" ]]; then continue; fi
  echo "$bot: init setup"
  python main.py $bot --initial_setup
done


date