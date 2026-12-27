#!/usr/bin/env bash
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
source "$src/env.sh" "$1"
[[ -s "$SESSION/search-sealed.json" ]]
"$PY" -u "$src/finalize.py"
