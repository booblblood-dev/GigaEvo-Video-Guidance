#!/usr/bin/env bash
# A foreground WSL session keeps the transient Docker unit alive between commands.
set -euo pipefail
umask 077
L="${L:-$HOME/projects/imagination-k}"
mkdir -p "$L"
pipe="$L/.runtime-hold"
if [[ $1 == release ]]; then
    [[ -p "$pipe" && ! -L "$pipe" ]] || exit 1
    timeout 3 bash -c 'printf "%s\n" release > "$1"' hold "$pipe"
    exit
fi
[[ $1 == hold ]]
exec 9>"$L/.runtime-owner"
flock -n 9
[[ -p "$pipe" ]] || mkfifo "$pipe"
[[ -O "$pipe" && ! -L "$pipe" ]]
printf 'WSL lifetime handle acquired at %s\n' "$(date -u +%FT%TZ)"
exec 8<>"$pipe"
IFS= read -r -t 86500 message <&8
[[ $message == release ]]
printf 'WSL lifetime handle released at %s\n' "$(date -u +%FT%TZ)"
