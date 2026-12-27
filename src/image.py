"""Assemble an offline, minimal Ubuntu image for GigaEvo. No host configuration or credentials."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote
import json, hashlib, subprocess as sp, tempfile, os, re, shutil

BASE = Path(os.environ["L"]) / "provision"
BASE.mkdir(exist_ok=True, parents=True)
CACHE = BASE / "debs"
CACHE.mkdir(exist_ok=True)
(CACHE / "partial").mkdir(exist_ok=True)
EMPTY = BASE / "empty"
EMPTY.touch()
REQUEST = "bash dash coreutils grep sed findutils gawk python3.12 ca-certificates git ripgrep diffutils file procps less gzip tar patch".split()

def cmd(*args):
    return sp.check_output(args, text=True).strip()

def resolve():
    listing = cmd("apt-get", "--print-uris", "-qq", "-o", f"Dir::State::status={EMPTY}",
                  "-o", f"Dir::Cache::archives={CACHE}", "--no-install-recommends",
                  "--download-only", "install", *REQUEST)
    names = [line.split()[1].split("_")[0] for line in listing.splitlines()]
    packages = cmd("apt-cache", "show", "--no-all-versions", *names)
    records = {}
    for block in packages.split("\n\n"):
        d = dict(re.findall(r"^(\S+?): (.*)$", block, re.M))
        assert d["Filename"].startswith("pool/") and re.fullmatch(r"[a-f0-9]{64}", d["SHA256"])
        records[d["Package"]] = [d["Version"], d["Filename"], d["SHA256"]]
    assert set(records) == set(names)
    return records

def get(entry):
    version, path, sha = entry
    name = CACHE / (sha + ".deb")
    def valid(p):
        return p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == sha
    if not valid(name):
        for other in Path("/var/cache/apt/archives").glob(Path(path).name.split("_")[0]+"_*.deb"):
            if valid(other):
                shutil.copyfile(other, name)
                break
        else:
            sp.run(["curl", "-fsSL", "--proto", "=https", "--retry", "3", "--max-time", "90",
                    "https://archive.ubuntu.com/ubuntu/"+path, "-o", name], check=True)
    if not valid(name):
        raise SystemExit("Failed package SHA256 for "+path)
    return name

def build():
    assert os.getuid() != 0
    lock = BASE / "image-packages.json"
    pkgs = json.loads(lock.read_text()) if lock.exists() else resolve()
    lock.write_text(json.dumps(pkgs, sort_keys=True, indent=2)+"\n")
    with ThreadPoolExecutor(8) as pool:
        paths = list(pool.map(get, dict(sorted(pkgs.items())).values()))
    print("Verified Ubuntu dependencies", len(paths), flush=True)
    with tempfile.TemporaryDirectory(dir=BASE) as root:
        r = Path(root)
        for path in paths:
            sp.run(["dpkg-deb", "-x", path, r], check=True)
        for p in ["bin","sbin","lib","lib64"]:
            if not (r/p).exists() and not (r/p).is_symlink():
                (r/p).symlink_to("usr/"+p)
        bins = r/"usr/bin"
        for name, target in [("python3","python3.12"),("sh","dash"),("awk","gawk")]:
            if not (bins/name).exists() and not (bins/name).is_symlink():
                (bins/name).symlink_to(target)
        (r/"usr/local/bin").mkdir(parents=True,exist_ok=True)
        (r/"usr/local/bin/python").symlink_to("../../bin/python3.12")
        for p in ["dev","proc","sys","run","tmp","etc/ssl/certs","root"]:
            (r/p).mkdir(parents=True,exist_ok=True)
        (r/"tmp").chmod(0o1777)
        (r/"etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\nplanner:x:1000:1000:planner:/nonexistent:/bin/bash\n")
        (r/"etc/group").write_text("root:x:0:\nplanner:x:1000:\n")
        bundle = b"".join(p.read_bytes().strip()+b"\n" for p in sorted((r/"usr/share/ca-certificates/mozilla").glob("*.crt")))
        assert len(bundle)>50000
        (r/"etc/ssl/certs/ca-certificates.crt").write_bytes(bundle)
        r.chmod(0o755)
        tar = BASE/"rootfs.tar"
        sp.run(["tar","--sort=name","--mtime=@0","--owner=0","--group=0","--numeric-owner","-cf",tar,"-C",r,"."],check=True)
    print("Rootfs SHA256",hashlib.sha256(tar.read_bytes()).hexdigest(),flush=True)
    image = cmd("docker", "import", "--change", "ENV LANG=C.UTF-8", str(tar), "imagab-ubuntu:local")
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", image)
    (BASE / "image.lock").write_text(image+"\n")
    print(image)
    print(cmd("docker","run","--rm","--network","none","--user","1000:1000","--read-only",
              "--init","--cap-drop","ALL","--security-opt","no-new-privileges:true",image,
              "/bin/bash","-ec","python -c 'import json,sys,socket,ssl,sqlite3;print(sys.version)' && git --version && rg --version && awk --version | head -1"))

if __name__ == "__main__":
    build()
