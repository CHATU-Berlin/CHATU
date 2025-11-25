#!/bin/bash

date

. $(grep -oP '"conda_path":\s*"\K[^"]+' "$(jq -e 'has("conda_path")' config_local.json >/dev/null 2>&1 && echo config_local.json || echo config.json)")
conda activate scraper

date > data/logs/scraper_python.log 2>&1
# Scrape data for bots that need it
python main.py sekretariat --scrape >> data/logs/scraper_python.log 2>&1
date > data/logs/retrain_python_sekretariat.log 2>&1
script -q -a -c "python main.py sekretariat --generate --train --restart --check" data/logs/retrain_python_sekretariat.log
date > data/logs/retrain_python_master.log 2>&1
script -q -a -c "python main.py chatu --generate --train --restart --check" data/logs/retrain_python_master.log

if [ $(python main.py chatu -cv production) == True ]; then
  echo "Production"
  # add changes to git
  #git pull
  #git add bots/sekretariat/data
  #git add bots/sekretariat/domain.yml
  #git add data/az/current_sekretariat_mapping.csv
  #git add data/az/generated_utterances.csv
  #git add data/az/translations.json
  #git add bots/az/data/nlu.yml
  #git add bots/az/domain.yml
  #git commit -m "AUTOMATIC: new training data"
  #git push
else
  echo "Development"
fi


date
