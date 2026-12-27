#!/usr/bin/env bash
# bash src/prepare.sh <session-id> <absolute JSON configuration>
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
cfg="$(realpath "$2")"
source "$src/env.sh" "$1"
[[ ! -e "$SESSION/repo" && ! -e "$SESSION/settings.json" ]]
cp "$cfg" "$SESSION/settings.json"
git clone -q --local --no-hardlinks "$GIGAEVO_HOME/repo" "$SESSION/repo"
cd "$SESSION/repo"
git rev-parse HEAD >../upstream.txt
# An independently restored parent may have a different author and commit id.
# In every case require the exact tracked GigaEvo-Robotics tree, including vendored Core.
[[ $(git rev-parse 'HEAD^{tree}') == a4892570d89c844f0f46d1aff04f50b15b3f08a0 ]]
"$PY" "$src/infra_patch.py" .
"$PY" "$STUDY/checks/process_test.py" >../process-check.log
"$PY" - <<'PY'
import json,subprocess as s,sys,os
from pathlib import Path
src=Path(os.environ["STUDY"])/"src"
cfg=json.loads(Path("../settings.json").read_text())
print("Preparing",cfg,flush=True)
def call(name,*a):
    s.run([sys.executable,str(src/name),*map(str,a)],check=True)
if cfg["task"]=="pull_cube_tool":
    call("task_setup.py","install",Path.cwd())
call("render_sync.py","install",Path.cwd(),"--width",cfg["width"],"--height",cfg["height"])
call("attach.py","../settings.json")
args=["--task-dir",cfg["task"],"--seed",cfg["seed"],"--mutants",cfg["mutants"],
      "--image", (Path(os.environ["L"])/"provision/image.lock").read_text().strip(),
      "--agent-timeout",cfg["agent_timeout"],"--parallel",cfg["parallel"],
      "--trial-calls",cfg["trial_calls"],"--trial-episodes",cfg["trial_episodes"]]
if cfg["pilot"]:
    args.extend(["--pilot","--pilot-seed",cfg["pilot_seed"]])
call("profile_giga.py",*args)
PY
git add -u
git add -f -- src/gigaevo_robotics/coding_agents/mount_guard.py src/gigaevo_robotics/evaluation/render_sync.py src/gigaevo_robotics/evolution/{imagination.py,imagination.json,startup.py,stage.py,kling.py,kling-guide.txt}
if [[ -d tasks/maniskill/pull_cube_tool ]]; then git add -f -- tasks/maniskill/pull_cube_tool; fi
git diff --cached --stat
git diff --cached --binary >../changes.patch
git -c user.name='Local robot program study' -c user.email='study@localhost' -c commit.gpgsign=false commit --quiet -m 'Freeze independent study checkout'
git rev-parse HEAD >../snapshot_base.txt
"$PY" - <<'PY'
from gigaevo_robotics.evolution import imagination
from gigaevo_robotics.coding_agents import seatbelt_home,linux_container
import tempfile,os,json
from pathlib import Path
print("study",imagination.CONFIG)
with tempfile.TemporaryDirectory() as d:
    seatbelt_home.private_home(Path(d)/"jail",Path(os.environ["CODEX_HOME"]),json.loads(Path("../settings.json").read_text())["agent_timeout"])
print(linux_container.require((Path(os.environ["L"])/"provision/image.lock").read_text().strip()))
PY
bash scripts/launch_evolution.sh --profile configs/evolutions/ab.local.yaml --dry-run >../preflight.log 2>&1 || { tail -40 ../preflight.log; exit 1; }
grep -c '^\[PASS' ../preflight.log
if grep -E '^\[FAIL' ../preflight.log; then exit 3; fi
sha256sum ../settings.json ../sandbox-id.txt ../changes.patch ../profile_audit.json configs/{cluster,evolutions}/ab.local.yaml > ../ready.sha256
echo "Prepared $1"
