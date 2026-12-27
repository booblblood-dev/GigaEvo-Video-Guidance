#!/usr/bin/env bash
# Run only in Ubuntu 24.04 WSL2. Project-local Docker, no global packages, no daemon registration.
set -euo pipefail
umask 022
D=/var/tmp/imagab-docker-20261219
R=/run/imagab-docker
U=${2:-1000}
[[ $(id -u) == 0 && $U =~ ^[0-9]+$ && $U -gt 0 ]] || exit 1
G=$(id -g "$U")
if [[ ${1:-} == stop ]]; then
  systemctl stop imagab-docker.service
  exit
fi
if [[ ${1:-} == provision ]]; then
  [[ ! -e "$D" ]] && install -d -o root -g root -m 755 "$D"
  [[ $(stat -c '%u:%a:%F' "$D") == '0:755:directory' ]] && [[ $(realpath "$D") == "$D" ]] || exit 1
  cd "$D"
  mkdir -p deb pkg
  fetch(){
    local p=$1 info sha path name
    info=$(apt-cache show --no-all-versions "$p")
    path=$(awk '/^Filename:/ {print $2;exit}' <<<"$info")
    sha=$(awk '/^SHA256:/ {print $2;exit}' <<<"$info")
    name=deb/${path##*/}
    [[ $path == pool/* && $sha =~ ^[a-f0-9]{64}$ ]] || return 1
    if ! echo "$sha  $name" | sha256sum --status -c - 2>/dev/null; then
      curl -fsSL --retry 3 --max-time 150 --proto '=https' "https://archive.ubuntu.com/ubuntu/$path" -o "$name.part"
      echo "$sha  $name.part" | sha256sum -c -
      mv "$name.part" "$name"
    fi
    echo "$sha  $name" | sha256sum -c -
  }
  pkgs=(docker.io containerd runc tini libnftables1 libnftnl11 libmnl0 libxtables12 libjansson4 ripgrep)
  pids=()
  for p in "${pkgs[@]}"; do fetch "$p" & pids+=("$!"); done
  for pid in "${pids[@]}"; do wait "$pid"; done
  sha256sum deb/*.deb > packages.sha256
  for f in deb/*.deb; do dpkg-deb -x "$f" pkg; done
  exit
fi
[[ ${1:-} == start ]] || exit 1
[[ $(stat -c '%u:%a:%F' "$D") == '0:755:directory' && $(realpath "$D") == "$D" ]] || exit 1
cd "$D"
sha256sum --status -c packages.sha256
[[ ! -S "$R/docker.sock" ]] || exit 2
install -d -o root -g "$G" -m 0750 "$R"
install -d -o root -g root -m 0700 "$R/exec" "$D/data" "$D/home"
printf '{}\n' >"$D/config.json"
export PATH="$D/pkg/usr/bin:$D/pkg/usr/sbin:/usr/sbin:/usr/bin:/sbin:/bin"
export LD_LIBRARY_PATH="$D/pkg/usr/lib/x86_64-linux-gnu"
systemd-run --unit=imagab-docker --collect --property=Delegate=yes --property=KillMode=control-group \
  --setenv=PATH="$PATH" --setenv=HOME="$D/home" --setenv=LD_LIBRARY_PATH="$LD_LIBRARY_PATH" \
  "$(command -v dockerd)" --host="unix://$R/docker.sock" --group="$G" --config-file="$D/config.json" \
  --data-root="$D/data" --exec-root="$R/exec" --pidfile="$R/docker.pid" \
  --init-path="$D/pkg/usr/bin/tini-static" --bridge=none --iptables=false --ip6tables=false \
  --ip-forward=false --ip-masq=false --userland-proxy=false --storage-driver=overlay2
