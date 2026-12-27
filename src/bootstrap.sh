#!/usr/bin/env bash
# Verify local materials and prepare a private image lock, using an already running study daemon.
set -euo pipefail
umask 077
export STUDY="$(cd "$(dirname "$0")/.." && pwd)"
export L="${L:-$HOME/projects/imagination-k}"
export DD=/var/tmp/imagab-docker-20261219 DOCKER_HOST=unix:///run/imagab-docker/docker.sock
export PATH="$DD/pkg/usr/bin:$PATH"
source "$HOME/projects/GigaEvo-Robotics/tools/environment.sh"
[[ $(git rev-parse 'HEAD^{tree}') == a4892570d89c844f0f46d1aff04f50b15b3f08a0 ]]
git diff --quiet HEAD -- && [[ $(codex --version) == "codex-cli 0.178.0" ]] || exit 1
[[ "$L" == /* && "$L" != /mnt/* && "$(realpath -m "$L")" == "$L" ]]
[[ ! -e "$L/preregistered.json" ]] || { echo "Use a fresh L for a new study"; exit 1; }
image=$(cat "$STUDY/configs/image.lock")
if ! docker image inspect "$image" >/dev/null 2>&1; then
    (cd "$STUDY/local"; sha256sum --status -c SHA256SUMS)
    gzip -dc "$STUDY/local/imagab-ubuntu.tar.gz" | docker load
fi
[[ $(docker image inspect --format '{{.Id}}' "$image") == "$image" ]]
mkdir -p -m 700 "$L/provision"
if [[ ! -e "$L/provision/image.lock" ]]; then
    cp -n "$STUDY/configs/image.lock" "$L/provision/image.lock"
fi
cmp "$STUDY/configs/image.lock" "$L/provision/image.lock"
bash "$STUDY/src/study.sh" environment --save
