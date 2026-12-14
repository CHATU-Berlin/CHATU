#!/usr/bin/env bash
set -euo pipefail

chatu=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)
workspace="${CHATU_TEST_WORKSPACE:-$chatu/../.runtime}"
python=${CHATU_TEST_PYTHON:-}

if [[ -z "$python" ]]; then
    python=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["python"])' "$workspace/local-settings.json")
fi

export PYTHONDONTWRITEBYTECODE=1
cd "$workspace"
export PYTHONPATH="$PWD"
if [[ $# -eq 0 ]]; then
    exec "$python" -m unittest discover -s "$chatu/tests" -v
fi
exec "$python" "$chatu/scripts/check_routing.py" --workspace "$PWD" "$@"
