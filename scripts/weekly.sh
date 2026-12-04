#!/bin/bash

date

. $(grep -oP '"conda_path":\s*"\K[^"]+' "$(jq -e 'has("conda_path")' config_local.json >/dev/null 2>&1 && echo config_local.json || echo config.json)")
conda activate scraper

while IFS=$'\t' read -r operation bot logfile; do
  date > "data/logs/$logfile" 2>&1
  if [ "$operation" = "scrape" ]; then
    python main.py "$bot" --scrape >> "data/logs/$logfile" 2>&1
  else
    script -q -a -c "python main.py $bot --generate --train --restart --check" "data/logs/$logfile"
  fi
done < <(python main.py --schedule weekly)

if [ "$(python main.py chatu -cv production)" = True ]; then
  echo "Production"
else
  echo "Development"
fi

date
