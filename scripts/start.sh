#!/usr/bin/bash

date
. $(grep -oP '"conda_path":\s*"\K[^"]+' "$(jq -e 'has("conda_path")' config_local.json >/dev/null 2>&1 && echo config_local.json || echo config.json)")
conda activate scraper

while IFS= read -r bot; do
  echo "$bot"
  python main.py "$bot" --initial_setup
  python main.py "$bot" --check
done < <(python main.py --list-managers)


date
