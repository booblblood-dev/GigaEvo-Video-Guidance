#!/usr/bin/env bash
# Bootstrap a new directory only. Never change the existing research repository.
set -euo pipefail
umask 077
root="$HOME/projects/GigaEvo-Robotics"
base=a17e222944011e20b37cdd7582ddb680a3fd27e1
core=2fccecc62481b4b9c5d4be9b2f1a6d2cf84769e4
[[ ! -e "$root/repo" && ! -L "$root/repo" ]]
mkdir -p "$root"/{tools,registry,logs}
git init -q "$root/repo"
cd "$root/repo"
git remote add origin https://github.com/CognitiveAISystems/GigaEvo-Robotics.git
git fetch --depth 1 origin "$base"
git switch -c local/wsl FETCH_HEAD
[[ "$(git rev-parse HEAD)" == "$base" ]]
python3 - "$core" <<'PY'
import hashlib, json, pathlib, re, sys, subprocess, tempfile
tree=pathlib.Path("third_party/gigaevo-core")
manifest=json.loads(tree.with_suffix(".manifest.json").read_bytes())
assert manifest["commit"] == sys.argv[1]
missing = [(name,h) for name,h in manifest["normalized_sha256"].items()
           if not (tree/name).exists() and not (tree/name).is_symlink()]
assert len(missing)==40
with tempfile.TemporaryDirectory() as tmp:
    def upstream(*args):
        return subprocess.check_output(["git","-C",tmp,*args])
    upstream("init","-q")
    upstream("fetch","--depth=1","https://github.com/FusionBrainLab/gigaevo-core.git",sys.argv[1])
    assert upstream("rev-parse","FETCH_HEAD").decode().strip()==manifest["commit"]
    for name, h in missing:
        p=tree/name
        assert p.resolve().is_relative_to(tree.resolve())
        data=upstream("show","FETCH_HEAD:"+name)
        assert hashlib.sha256(data).hexdigest()==manifest["upstream_sha256"][name], name
        if hashlib.sha256(data).hexdigest()!=h:
            # Same path normalization as scripts/dev/vendor_gigaevo.py in the pinned checkout.
            assert name.endswith("/generators/cert_stereographic.py"), name
            data,n=re.subn(rb"/mnt/virtual_[^/]+/[^/]+/workspace/[^/]+/gigaevo-core-internal",
                           b"/srv/robotics/gigaevo-core",data)
            assert n==1
        assert hashlib.sha256(data).hexdigest()==h, name
        p.parent.mkdir(parents=True,exist_ok=True)
        with p.open("xb") as f: f.write(data)
        subprocess.run(["git","add","-f","--",str(p)],check=True)
PY
[[ "$(git write-tree)" == a4892570d89c844f0f46d1aff04f50b15b3f08a0 ]]
git -c user.name='Local reproduction' -c user.email=study@localhost -c commit.gpgsign=false commit -q -m 'Restore pinned GigaEvo core files'
git rev-parse 'HEAD^{tree}'
