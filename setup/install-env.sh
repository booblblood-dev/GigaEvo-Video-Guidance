#!/usr/bin/env bash
# Новая установка или локальная проверка трёх окружений. Запускайте через bash.
set -euo pipefail
umask 077
study=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
base="$HOME/projects/GigaEvo-Robotics"
cd "$base"
uv="$base/tools/uv"
repo="$base/repo"
cfg="$study/configs"
system_py=/usr/bin/python3.12
mode=${1:-install}
[[ $# -le 1 && ( "$mode" == install || "$mode" == --check ) ]] || {
    echo "Использование: bash install-env.sh [--check]" >&2
    exit 2
}
unset PYTHONHOME PYTHONPATH VIRTUAL_ENV UV_PYTHON_PREFERENCE UV_PROJECT_ENVIRONMENT UV_VENV_CLEAR
export PYTHONDONTWRITEBYTECODE=1
declare -A envs=([engine]="$repo/.venv-gigaevo" [launcher]="$repo/.venv" [worker]="$base/maniskill")
roles=(engine launcher worker)
fail() { printf '%s\n' "$*" >&2; exit 1; }

[[ $(uname -m) == x86_64 && -x "$uv" && -x "$system_py" ]] || fail "Нужны x86_64, tools/uv и $system_py"
[[ $("$uv" --version | cut -d' ' -f1,2) == "uv 0.14.0" ]] || fail "Нужен uv 0.14.0"
[[ $(git -C "$repo" rev-parse 'HEAD^{tree}') == a4892570d89c844f0f46d1aff04f50b15b3f08a0 ]] ||
    fail "Дерево исходников отличается от исходного GigaEvo-Robotics"
git -C "$repo" diff --quiet HEAD -- || fail "Есть изменения отслеживаемых исходников"
[[ -f "$repo/third_party/gigaevo-core/pyproject.toml" ]] || fail "Нет локального GigaEvo Core"

"$system_py" -I -B - "$cfg" <<'PY'
import hashlib, json, platform, re, sys
from pathlib import Path
cfg = Path(sys.argv[1])
meta_child = json.loads((cfg / "environment.json").read_bytes())["python"]
if platform.python_version() != meta_child["engine"]["version"]:
    raise SystemExit("Системный CPython отличается от configs/environment.json")
for role in ("engine", "launcher", "worker"):
    meta = meta_child[role]
    data = (cfg / f"packages-{role}.lock").read_bytes()
    rows = data.decode("utf-8").splitlines()
    if (hashlib.sha256(data).hexdigest() != meta["sha256"] or len(rows) != meta["packages"]
            or any(not re.fullmatch(r"[a-zA-Z0-9._+-]+==[A-Za-z0-9+.!_-]+", line) for line in rows)):
        raise SystemExit(f"Нарушена целостность packages-{role}.lock")
PY

verify_role() {
    local role="$1"
    "${envs[$role]}/bin/python" -I -B - "$cfg" "$role" "$repo" <<'PY'
from importlib import metadata
import json, platform, sys
from pathlib import Path
cfg, role, repo = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
spec = json.loads((cfg / "environment.json").read_bytes())["python"][role]
expected = set((cfg / spec["file"]).read_text().splitlines())
actual = {d.metadata["Name"] + "==" + d.version for d in metadata.distributions() if d.metadata["Name"]}
if platform.python_version() != spec["version"] or expected != actual:
    raise SystemExit(f"{role}, Python {platform.python_version()}. Отсутствуют {sorted(expected-actual)}. Лишние {sorted(actual-expected)}")
editable = {"gigaevo-robotics": repo}
if role != "worker":
    editable["gigaevo"] = repo / "third_party/gigaevo-core"
for package, path in editable.items():
    direct = json.loads(metadata.distribution(package).read_text("direct_url.json") or "{}")
    if not direct.get("dir_info", {}).get("editable") or direct.get("url", "").rstrip("/") != path.resolve().as_uri():
        raise SystemExit(f"Ожидалась установка {package} в режиме editable из {path}")
print(f"{role}  Python {platform.python_version()}  {len(actual)} пакетов  OK")
PY
}

if [[ "$mode" == --check ]]; then
    for role in "${roles[@]}"; do verify_role "$role"; done
    exit 0
fi

for role in "${roles[@]}"; do
    path="${envs[$role]}"
    [[ ! -e "$path" && ! -L "$path" ]] || fail "Путь занят, установка остановлена до записи: $path"
done
command -v curl >/dev/null || fail "Нужен curl"
temp=$(mktemp -d)
trap 'rm -f -- "$temp"/{engine,launcher,worker}.txt "$temp/$wheel"; rmdir -- "$temp"' EXIT
wheel='torch-2.7.1+cu128-cp311-cp311-manylinux_2_28_x86_64.whl'
torch_sha='c301dc280458afd95450af794924c98fe07522dd148ff384739b810e3e3179f2'
"$uv" --no-config python install 3.11.18
py311=$("$uv" --no-config python find --managed-python 3.11.18)
if [[ -n ${GIGAEVO_TORCH_WHEEL:-} ]]; then
    [[ $GIGAEVO_TORCH_WHEEL == /* && -f $GIGAEVO_TORCH_WHEEL ]] || fail "Укажите абсолютный путь к wheel PyTorch"
    cp -- "$GIGAEVO_TORCH_WHEEL" "$temp/$wheel"
else
    curl --fail --location --retry 3 --retry-all-errors --connect-timeout 20 --proto '=https' --proto-redir '=https' \
        'https://download.pytorch.org/whl/cu128/torch-2.7.1%2Bcu128-cp311-cp311-manylinux_2_28_x86_64.whl' \
        --output "$temp/$wheel"
fi
printf '%s  %s\n' "$torch_sha" "$temp/$wheel" | sha256sum --check -

for role in "${roles[@]}"; do
    path="${envs[$role]}"
    interpreter="$py311"
    if [[ "$role" == engine ]]; then interpreter="$system_py"; fi
    "$uv" --no-config venv --python "$interpreter" "$path"
    # Локальные пакеты и сверенный wheel устанавливаются отдельно от пакетов PyPI.
    grep -Ev '^(gigaevo(-robotics)?|torch)==' "$cfg/packages-$role.lock" > "$temp/$role.txt"
    install=("$uv" --no-config pip install --python "$path/bin/python" --no-deps)
    "${install[@]}" -r "$temp/$role.txt"
    if [[ "$role" == worker ]]; then
        "${install[@]}" "$temp/$wheel"
        "${install[@]}" -e "$repo"
    else
        "${install[@]}" -e "$repo" -e "$repo/third_party/gigaevo-core"
    fi
    verify_role "$role"
done

if [[ ! -e tools/environment.sh && ! -L tools/environment.sh ]]; then
    (
        set -o noclobber
        {
            printf 'export GIGAEVO_HOME=%q\n' "$base"
            cat <<'SH'
export ENGINE_PYTHON="$GIGAEVO_HOME/repo/.venv-gigaevo/bin/python"
export MS_PYTHON="$GIGAEVO_HOME/maniskill/bin/python"
export GIGAEVO_ROBOTICS_REGISTRY="$GIGAEVO_HOME/registry"
export PATH="$GIGAEVO_HOME/tools:$GIGAEVO_HOME/tools/codex/bin:$GIGAEVO_HOME/repo/.venv/bin:$PATH"
export UV_PYTHON_PREFERENCE=only-managed
cd "$GIGAEVO_HOME/repo"
SH
        } > tools/environment.sh
    )
else
    echo "Сохранён существующий tools/environment.sh. Проверьте пути перед запуском."
fi
