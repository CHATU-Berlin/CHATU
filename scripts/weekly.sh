#!/bin/bash
set -e
script_dir=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
exec python3 "$script_dir/../modular/maintenance.py" weekly "$@"
