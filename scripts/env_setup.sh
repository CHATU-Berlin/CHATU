date

mkdir data/logs/

. $(grep -oP '"conda_path":\s*"\K[^"]+' "$(jq -e 'has("conda_path")' config_local.json >/dev/null 2>&1 && echo config_local.json || echo config.json)")
conda activate rasa3.x
SITE_PACKAGE_FOLDER=$(python -c "import site; print(site.getsitepackages()[0])")
pip install --upgrade --target $SITE_PACKAGE_FOLDER -r requirements.txt -r requirements_rasa3x.txt --use-deprecated=legacy-resolver 2>&1 | grep -v "dependency conflicts\|requires.*but you'll have\|which is incompatible" || true
conda deactivate

conda activate scraper
SITE_PACKAGE_FOLDER=$(python -c "import site; print(site.getsitepackages()[0])")
pip install --upgrade --target $SITE_PACKAGE_FOLDER -r requirements.txt -r requirements_scraper.txt --use-deprecated=legacy-resolver 2>&1 | grep -v "dependency conflicts\|requires.*but you'll have\|which is incompatible" || true
conda deactivate

date