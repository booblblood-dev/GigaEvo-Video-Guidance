"""Copy one sealed run into the portable research tree and rehash every exported byte."""
import hashlib, gzip, io, json, os, re, sys, tarfile, time
from pathlib import Path, PureWindowsPath
from gigaevo_robotics.evolution.package_store import PackageStore
from gigaevo_robotics.contracts.genome import PackageSnapshot

STUDY=Path(os.environ["STUDY"]).resolve()
SESSION=Path(os.environ["SESSION"]).resolve()
RUN_ID=(SESSION/"run.id").read_text().strip()
REPO=SESSION/"repo"
RUN=(REPO/"runs"/RUN_ID).resolve()
QUEUE=(SESSION/"queue"/RUN_ID).resolve()
assert RUN.parent==REPO/"runs" and QUEUE.parent==SESSION/"queue"
assert Path.cwd().resolve()==REPO
def doc(path): return json.loads(path.read_bytes())
def js(obj): return (json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+"\n").encode()
def sha(data): return hashlib.sha256(data).hexdigest()
settings=doc(SESSION/"settings.json")
DEST=STUDY/("pilot" if settings["pilot"] else "runs")/SESSION.name
assert doc(SESSION/"final-sealed.json")["run"]==RUN_ID==doc(SESSION/"search-sealed.json")["run"]

PROHIBITED=re.compile(rb'(?i)\bBearer\s+[A-Za-z0-9_\-\.]{10,}|\bsk-[a-zA-Z0-9_-]{20,}|eyJ[a-zA-Z0-9_-]{16,}\.[a-zA-Z0-9_-]{8,}\.|(?:refresh_token|access_token|id_token|OPENAI_API_KEY|FAL_KEY|FAL_API_KEY|FAL_KEY_ID|FAL_KEY_SECRET|Authorization)["\x27\s=:]{1,6}[0-9a-zA-Z.\-_]{12,}|-----BEGIN [\w ]*PRIVATE KEY-----|\bKey\s+[a-z0-9_.-]{8,}:[a-z0-9_.-]{8,}|(?:x-amz-signature|x-goog-signature|signature)=[^ &]{10,}')
HARDWARE=re.compile(rb'GPU-[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}',re.I)
MASKED=re.compile(rb'[a-z0-9._+%-]+\*+@[a-z0-9.-]+\.[a-z]+',re.I)
HOST=os.uname().nodename.encode()
NO_NAMES={"auth.json","credentials.json",".env",".env.local","secrets.json",".fal",".netrc",".codex",".ssh",".gnupg",".docker","__pycache__"}
DIGESTS={}
REPLACED={}
NORMALIZED={}
SEEN=set()
def material(path):
    assert path.is_file() and not path.is_symlink() and NO_NAMES.isdisjoint(path.parts),str(path)
    data=path.read_bytes()
    if path.suffix not in (".mp4",".png",".jpg",".webp"):
        if PROHIBITED.search(data):
            raise RuntimeError(f"Possible confidential material, export stopped at {path.name}")
        clean=MASKED.sub(b"private-account",HARDWARE.sub(b"GPU-LOCAL",data).replace(HOST,b"study-host"))
        if clean!=data:
            data.decode("utf8")  # never modify binary material
            assert path.suffix in (".log",".jsonl",".json",".sh",".yaml",".txt",".stderr",".stdout")
            key=path.relative_to(SESSION).as_posix()
            REPLACED[key]=dict(raw_sha256=sha(data),new_sha256=sha(clean))
            data=clean
    return data

def portable(rel):
    # Numeric metric names and other POSIX punctuation can denote NTFS streams.
    path=Path(rel)
    assert not path.is_absolute() and ".." not in path.parts
    fixed=[]
    for part in path.parts:
        item=re.sub(r'[%<>:"\\|?*\x00-\x1f]',lambda m:"%"+m[0].encode("utf-8").hex(),part)
        if PureWindowsPath(item).is_reserved() or item.endswith(("."," ")):
            item="p_"+item.encode().hex()
        fixed.append(item)
    new=Path(*fixed)
    if new!=path: NORMALIZED[new.as_posix()]=path.as_posix()
    return new

def put(rel,data):
    name=portable(rel)
    key=name.as_posix()
    if key.casefold() in SEEN:
        raise ValueError(f"NTFS collision at {key}")
    SEEN.add(key.casefold())
    target=DEST/name
    assert target.resolve().is_relative_to(DEST) and not target.is_symlink()
    target.parent.mkdir(parents=True,exist_ok=True)
    digest=sha(data)
    if not target.exists():
        temp=target.with_name("."+target.name+".part")
        temp.write_bytes(data)
        temp.replace(target)
    assert sha(target.read_bytes())==digest, f"export mismatch {name}"
    DIGESTS[key]=digest

def copy(src,rel): put(rel,material(src))

def walk(src,skip=()):
    for base,directories,files in os.walk(src,followlinks=False):
        root=Path(base)
        directories[:]=sorted([d for d in directories if d not in skip and d!="__pycache__"])
        for d in directories:
            assert d not in NO_NAMES and not (root/d).is_symlink(),str(root/d)
        for f in sorted(files):
            if f.endswith(".pyc") or f in {"lock",".mutation_attempts.lock"}: continue
            p=root/f
            if p.is_socket(): continue
            if not p.is_file() and not p.is_symlink(): continue
            yield p,p.relative_to(src)

def metrics():
    # Keep Linux metric names intact in a small tarball, including ':' characters.
    stream=io.BytesIO()
    with gzip.GzipFile(fileobj=stream,mode="wb",mtime=0) as z, tarfile.open(fileobj=z,mode="w") as archive:
        for path,rel in walk(RUN/"metrics"):
            data=material(path)
            info=tarfile.TarInfo(rel.as_posix())
            info.size=len(data)
            archive.addfile(info,io.BytesIO(data))
    put("run/metrics.tar.gz",stream.getvalue())

def programs():
    store=PackageStore(RUN/"blobs")
    rows=[]
    for path in RUN.glob("storage/*/programs/*.json"):
        prog=doc(path)
        package=store.get(prog["code"])
        assert "VIDEO_PROMPT.txt" not in package.files and "HYPOTHESIS.md" not in package.files
        assert prog["id"]==path.stem and prog["metadata"].get("package_sha256") in (None,package.sha256)
        index=int(prog["iteration"])
        directory=Path("programs")/(f"{index:02d}-"+prog["id"][:8])
        for file,content in package.files.items():
            raw=content.encode("utf-8")
            assert not PROHIBITED.search(raw)
            put(directory/file,raw)
        # Compare the hash of the unpacked program with the actual blob store.
        assert PackageSnapshot.from_directory(DEST/directory).sha256==package.sha256
        rows.append(dict(iteration=index,program=prog["id"],sha256=package.sha256,
             mutation=prog["metadata"].get("mutation_id"),parents=prog["lineage"].get("parents",[]),
             path=directory.as_posix(),request=prog["metadata"].get("evaluation",{}).get("request_id")))
    assert rows
    put("programs/index.json",js(sorted(rows,key=lambda r:r["iteration"])))

def export():
    assert not DEST.is_symlink() and not (DEST/"SHA256SUMS").exists()
    if not settings["pilot"]:
        from freeze import LAB, locked, require_admission
        require_admission()
        _, rows = locked()
        assert SESSION.name in {row["id"] for row in rows}
        assert all((LAB/row["id"]/"final-sealed.json").is_file() for row in rows), "wait for all scored seals"
    root_files=("changes.patch","sandbox-id.txt","mounts.jsonl","settings.json","profile_audit.json","resolved.json","runtime-check.json","runtime-admission.json",
        "preflight.log","process-check.log","verify.log","snapshot_base.txt","upstream.txt","run.id",
        "progress.jsonl","monitor.jsonl","search-sealed.json","final-sealed.json","ready.sha256",
        "launch.log","finalize.log","finalize_pool.log","finalize-commands.jsonl","authorized.json",
        "controller.log","prepare.log","recoveries.jsonl","profile-stop.log")
    for name in root_files:
        if (SESSION/name).is_file(): copy(SESSION/name,name)
    copy(REPO/"configs/cluster/ab.local.yaml","config/cluster.yaml")
    copy(REPO/"configs/evolutions/ab.local.yaml","config/profile.yaml")
    copy(SESSION/"registry/materialized/K0/.snapshot.json","config/K0.json")
    for p,r in walk(REPO/"tasks/maniskill"/settings["task"]):copy(p,Path("config/task")/r)
    for p,r in walk(RUN,skip={"code","tb_logs","metrics","diagnosis_cache"}):
        if r.name in {"profile_live.html","frontier_success_rate.png"}: continue
        copy(p,Path("run")/r)
    for p,r in walk(QUEUE,skip={"tmp","cache"}):copy(p,Path("queue")/r)
    metrics()
    programs()
    put("EXPORT.json",js(dict(run_id=RUN_ID,pilot=settings["pilot"],schema=1,
        original_root=str(SESSION),excluded=["host","tmp","scratch","auth","registry database",
        "reproducible git clone and snapshots","caches","live dashboard","TensorBoard","ephemeral locks"],
        redactions=["machine name","GPU UUID","masked account"],gpu_and_host_redactions=REPLACED,normalized_windows_paths=NORMALIZED)))
    sums="".join(f"{h}  {p}\n" for p,h in sorted(DIGESTS.items()))
    put("SHA256SUMS",sums.encode("utf-8"))
    print(json.dumps(dict(id=SESSION.name,files=len(DIGESTS),sha256=DIGESTS["SHA256SUMS"],
                    normalized=len(NORMALIZED),machine_identifiers_removed_from=len(REPLACED))))

if __name__=="__main__": export()
