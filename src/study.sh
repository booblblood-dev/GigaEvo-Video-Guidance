#!/usr/bin/env bash
# Run in WSL as the ordinary user of the installed GigaEvo environment.
set -euo pipefail
umask 077
export STUDY="$(cd "$(dirname "$0")/.." && pwd)"
export L="${L:-$HOME/projects/imagination-k}"
source "$HOME/projects/GigaEvo-Robotics/tools/environment.sh"
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONOPTIMIZE OPENAI_API_KEY CODEX_API_KEY
unset FAL_KEY; unset FAL_KEY_ID; unset FAL_KEY_SECRET; unset FAL_API_KEY
[[ "$L" == /* && "$L" != /mnt/* && "$(realpath -m "$L")" == "$L" ]]
mkdir -p -m 700 "$L"
export DD=/var/tmp/imagab-docker-20261219 DOCKER_HOST=unix:///run/imagab-docker/docker.sock
export PATH="$L/bin:$DD/pkg/usr/bin:$PATH"
cd "$STUDY"
case "$1" in
    environment) "$ENGINE_PYTHON" "$STUDY/src/environment.py" "${@:2}" ;;
    pilot|admit) "$ENGINE_PYTHON" -u "$STUDY/src/pilots.py" "$@" ;;
    prepare|verify) "$ENGINE_PYTHON" "$STUDY/src/freeze.py" "$1" ;;
    run|status|resume) "$ENGINE_PYTHON" -u "$STUDY/src/campaign.py" "$@" ;;
    release)
        shift
        "$ENGINE_PYTHON" -u "$STUDY/src/release.py" "$@" ;;
    export)
        source "$STUDY/src/env.sh" "$2"
        "$PY" "$STUDY/src/export.py" ;;
    check-media)
        source "$STUDY/src/env.sh" "$2"
        "$MS_PYTHON" -B "$STUDY/checks/render_media.py" \
            "$SESSION/queue/$(cat "$SESSION/run.id")" --out "$STUDY/checks/media-$2.json" ;;
    *) echo "choose environment, pilot, prepare, admit, verify, run, status, resume, release, export or check-media"; exit 1 ;;
esac
