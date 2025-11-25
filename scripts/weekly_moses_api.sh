#!/bin/bash

date

python /data/MTS/APIdatabase/mosesAPI.v.0.1.py > data/logs/api_crawling.log 2>&1
python /data/MTS/APIdatabase/sqlConvertJSON.v.0.0.py > data/logs/api_crawling.log 2>&1
python /data/MTS/APIdatabase/sqlReduceTables.v.0.0.py > data/logs/api_crawling.log 2>&1
python /data/MTS/APIdatabase/sqlCreateEventDays.py > data/logs/api_crawling.log 2>&1
python /data/MTS/APIdatabase/sqlMergeTables.v.0.0.py > data/logs/api_crawling.log 2>&1

date