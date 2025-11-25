#!/bin/bash

date

. $(grep -oP '"conda_path":\s*"\K[^"]+' "$(jq -e 'has("conda_path")' config_local.json >/dev/null 2>&1 && echo config_local.json || echo config.json)")
conda activate scraper

date > data/logs/scraper_python.log 2>&1
# Scrape data for bots that need it (e.g., sekretariat which includes backup_nlu)
python main.py sekretariat --scrape >> data/logs/scraper_python.log 2>&1

if [ $(python main.py chatu -cv production) == True ]; then
  echo "Production"
  #date > data/logs/finder_python.log 2>&1
  #python main.py sekretariat --find >> data/logs/finder_python.log 2>&1
  # add changes to git
  #git pull
  #git add data/az/scraper/topics/
  #git add data/az/mapping.csv
  #git commit -m "AUTOMATIC: new scrape"
  #git push
else
  echo "Development"
fi

date