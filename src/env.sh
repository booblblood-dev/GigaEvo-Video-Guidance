#!/usr/bin/env bash
# Source inside a fresh WSL shell. SESSION points to exactly one study directory.
set -euo pipefail
umask 077
export STUDY="${STUDY:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
export L="${L:-$HOME/projects/imagination-k}"
[[ "$L" == /* && "$L" != /mnt/* && "$(realpath -m "$L")" == "$L" ]]
source "$HOME/projects/GigaEvo-Robotics/tools/environment.sh"
export DD=/var/tmp/imagab-docker-20261219 DOCKER_HOST=unix:///run/imagab-docker/docker.sock
unset PYTHONOPTIMIZE OPENAI_API_KEY CODEX_API_KEY
unset FAL_KEY; unset FAL_KEY_ID; unset FAL_KEY_SECRET; unset FAL_API_KEY
export CODEX_HOME="${IMAG_CODEX_HOME:?Set IMAG_CODEX_HOME to your Windows Codex directory}"
export PATH="$L/bin:$DD/pkg/usr/bin:$PATH"
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=2 LP_NUM_THREADS=4
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
export GIGAEVO_COMPUTE_AUTHORIZED=1 GIGAEVO_VIDEO=all GIGAEVO_VIDEO_STRIDE=1
export FFMPEG_EXE="$("$MS_PYTHON" -c 'import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())')"
export PY="$ENGINE_PYTHON" HYDRA_FULL_ERROR=1 PYTHONDONTWRITEBYTECODE=1
mkdir -p -m 700 "$L" "$L/bin"
if [[ ! -e "$L/bin/ffmpeg" ]]; then ln -s "$FFMPEG_EXE" "$L/bin/ffmpeg"; fi
[[ $(realpath "$L/bin/ffmpeg") == "$(realpath "$FFMPEG_EXE")" ]] || exit 1
[[ $# -ge 1 && $1 =~ ^[a-zA-Z0-9_-]{1,14}$ ]] || { echo "Use a short, unique run name"; exit 1; }
export SESSION="$L/$1"
export GIGAEVO_ROBOTICS_REGISTRY="$SESSION/registry"
[[ ! -L "$SESSION" ]]
mkdir -p -m 700 "$SESSION" "$L/sc" "$L/tm"
# The ID in the path that the model sees cannot reveal the arm or search seed.
sid="$SESSION/sandbox-id.txt"
if [[ ! -e "$sid" ]]; then
    [[ ! -e "$SESSION/settings.json" ]]
    isolate="$(mktemp -d "$L/sc/XXXXXXXXXX")"
    (set -o noclobber; basename "$isolate" >"$sid")
fi
[[ -f "$sid" && ! -L "$sid" ]]
token="$(cat "$sid")"
[[ "$token" =~ ^[a-zA-Z0-9]{10}$ ]]
export HOME="$SESSION/host" TMPDIR="$L/tm/$token" STUDY_SCRATCH="$L/sc/$token"
[[ -d "$STUDY_SCRATCH" && "$(realpath "$STUDY_SCRATCH")" == "$STUDY_SCRATCH" && "$(realpath -m "$TMPDIR")" == "$TMPDIR" ]]
export XDG_CACHE_HOME="$HOME/.cache" DOCKER_CONFIG="$HOME/.docker"
mkdir -p -m 700 "$SESSION" "$HOME" "$TMPDIR" "$XDG_CACHE_HOME" "$DOCKER_CONFIG"
export PYTHONPATH="$SESSION/repo/src:$SESSION/repo/third_party/gigaevo-core"
export PATH="$L/bin:$DD/pkg/usr/bin:$PATH"
if [[ -d "$SESSION/repo" ]]; then cd "$SESSION/repo"; fi
# Give local version probes an empty private CLI directory. The credential cache stays external.
install -d -m 700 "$HOME/.codex"
if [[ ! -L "$HOME/.codex/auth.json" ]]; then ln -s "$CODEX_HOME/auth.json" "$HOME/.codex/auth.json"; fi
[[ -f "$HOME/.codex/auth.json" && $(realpath "$HOME/.codex/auth.json") == "$(realpath "$CODEX_HOME/auth.json")" ]]
export CODEX_HOME="$HOME/.codex"
