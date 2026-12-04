#!/bin/bash

date

# read value of "production" from json file without jq (jq would be more stable if config.json gets more complicated)
# with jq
# production=$(jq -r '.production' "$config_file")
. $(grep -oP '"conda_path":\s*"\K[^"]+' "$(jq -e 'has("conda_path")' config_local.json >/dev/null 2>&1 && echo config_local.json || echo config.json)")
conda activate scraper

bots=$(python main.py --list-managers)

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
