#!/usr/bin/env bash
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
source "$src/env.sh" "$1"
[[ -f "$SESSION/ready.sha256" ]]
shift
"$PY" -u "$src/win_transport.py" "$PY" -u "$src/search.py" "$@"
