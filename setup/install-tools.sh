#!/usr/bin/env bash
# First-time setup. Never reads a user login. The simulator only needs uv.
set -euo pipefail
umask 077
case ${1:-} in
    '') full=0 ;;
    --with-codex) full=1 ;;
    *) echo "Usage: bash setup/install-tools.sh [--with-codex]" >&2; exit 2 ;;
esac
[[ $(uname -sm) == 'Linux x86_64' && $(id -u) != 0 ]]
tools="$HOME/projects/GigaEvo-Robotics/tools"
mkdir -p "$tools"
cd "$tools"
verify_file() {
    printf '%s  %s\n' "$1" "$2" | sha256sum --check -
}
if [[ ! -e uv && ! -L uv ]]; then
    [[ ! -e uv-pip && ! -L uv-pip ]] || { echo "Inspect existing uv-pip before continuing." >&2; exit 1; }
    /usr/bin/python3.12 -m venv uv-pip
    printf '%s\n' 'uv==0.14.0 --hash=sha256:db600d1278ae358b79cad74f956e1e147a9d234303dbf67c2749bb9f0446bb66' |
        uv-pip/bin/python -I -m pip --isolated install --disable-pip-version-check \
        --only-binary=:all: --no-deps --require-hashes --index-url https://pypi.org/simple -r /dev/stdin
    ln -s uv-pip/bin/uv uv
fi
verify_file e930174cfb1365088be3adfe0c11fc34bf7416696210a38d696fc028c9b0d001 uv
./uv --version
if [[ $full == 0 ]]; then exit 0; fi
if [[ ! -e codex && ! -L codex ]]; then
    pkg=$(mktemp "$tools/codex.XXXXXXXX.tgz")
    trap 'rm -f -- "$pkg"' EXIT
    curl -fsSL --retry 3 --retry-all-errors --connect-timeout 15 --max-time 300 --proto '=https' --proto-redir '=https' \
        'https://registry.npmjs.org/@openai/codex/-/codex-0.178.0-linux-x64.tgz' -o "$pkg"
    verify_file 8e5bdc15a331b143e1c35863af855f29c1d420d97d5548906aa412a0ba3058ef "$pkg"
    mkdir codex
    tar -xzf "$pkg" --strip-components=3 -C codex package/vendor/x86_64-unknown-linux-musl
fi
verify_file fd1a66f8a2b9da897fab5da8918ed8fa34c821e16ab15c1ecf3dc82dce89d3f4 codex/bin/codex
verify_file 306aa18f40b8c03bf9198300eba0bc9f19c59db4303c68a469dfe4fcf4541f31 codex/bin/codex-code-mode-host
./codex/bin/codex --version
