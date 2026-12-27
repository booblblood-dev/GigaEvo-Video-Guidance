"""Lock code, tasks, order, budgets and paired configurations before the first scored search."""
import datetime, fcntl, hashlib, json, os, re, subprocess as sp, sys
from pathlib import Path
from contextlib import contextmanager

STUDY=Path(__file__).resolve().parents[1]
LAB=Path(os.environ["L"]).resolve()
PLAN=STUDY/"configs/plan.json"
LOCK=STUDY/"data/preregistration.json"
PRIVATE=LAB/"preregistered.json"
CORE="2fccecc62481b4b9c5d4be9b2f1a6d2cf84769e4"
ROBOTICS="674ea74eb03ea479f43dd3b74aedca557fb67ddb"
TREE="a4892570d89c844f0f46d1aff04f50b15b3f08a0"
TASKS={"peg_insertion_side":"peg", "pull_cube_tool":"tool"}
ADMISSION=STUDY/"data/admission.json"
PRIVATE_ADMISSION=LAB/"admission.json"
PILOTS={"pilotA":("pilot_A","A","peg_insertion_side",972000),
        "pilotK":("pilot_K","K","peg_insertion_side",972000),
        "pilotToolK":("pilot_tool_K","K","pull_cube_tool",973000)}
FILES=("environment.py","attach.py","clock_guard.py","env.sh","finalize.py","finalize.sh","freeze.py",
    "imagination.py","infra_patch.py","prepare.sh","profile_giga.py","render_sync.py",
    "search.py","search.sh","task_setup.py","win_transport.py","campaign.py","monitor.py","study.sh",
    "startup.py","stage.py","kling.py","fal_broker.py","pilots.py","mount_guard.py",
    "release.py","export.py","collect.py","dataset.py","results.py","bootstrap.sh","keep-runtime.sh","docker-local.sh","image.py")
SUPPLEMENT=("PROTOCOL.md","configs/base_giga.yaml","configs/image.lock","configs/plan.json",
    "configs/kling-guide.txt","checks/process_test.py","checks/test_statistics.py","checks/isolation-markers.json",
    "checks/render_media.py","checks/gate.py","checks/audit.py","checks/render_sources.sha256",
    "configs/image-packages.json","configs/environment.json",
    "configs/packages-engine.lock","configs/packages-worker.lock","configs/packages-launcher.lock")
if not __debug__:
    raise RuntimeError("run the experiment without Python optimization")

@contextmanager
def controller():
    with (LAB/"controller.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def hashbytes(data):return hashlib.sha256(data).hexdigest()
def digest(path):return hashbytes(path.read_bytes())
def doc(path):return json.loads(Path(path).read_bytes())
def blob(data):return (json.dumps(data,ensure_ascii=False,indent=2,sort_keys=True)+"\n").encode()
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def once(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    b=data if isinstance(data,bytes) else blob(data)
    if path.exists():assert path.read_bytes()==b,f"frozen object changed {path}"
    else:
        with path.open("xb") as f:f.write(b)

def planned(plan):
    common=plan["settings"]
    seeds=plan["search_seeds"]
    assert list(plan["tasks"])==list(TASKS)
    assert seeds==[3107,5197,7901] and plan["base_repeats"]==3
    assert common==dict(width=960,height=544,mutants=6,parallel=10,agent_timeout=1200,trial_calls=4,trial_episodes=3)
    assert plan["kling"]==dict(endpoint_id="kling/v4.5-preview/image-to-video",resolution="480p",
        duration=5,price_cap_usd=0.33,technical_requests=2,scored_requests=6,requests=8,total_cap_usd=2.64)
    assert plan["order"]==["peg01AK","tool01KA","tool02AK","peg02KA","peg03AK","tool03KA"]
    result=[]
    for block in plan["order"]:
        prefix,repeat,arms=block[:-4],int(block[-4:-2]),block[-2:]
        task=next(t for t,v in TASKS.items() if v==prefix)
        assert sorted(arms)==list("AK")
        for arm in arms:
            tag=f"{prefix}{repeat:02d}{arm}"
            cfg=dict(**common,pilot=False,arm=arm,task=task,seed=seeds[repeat-1])
            result.append(dict(id=tag,repeat=repeat,optional=False,settings=cfg))
    assert len({r["id"] for r in result})==12
    assert [b[-2] for b in plan["order"]].count("A")==3
    for task in TASKS:
        blocks=[b[-2:] for b in plan["order"] if b.startswith(TASKS[task])]
        assert set(blocks)=={"AK","KA"}
    return result

def pilot_entry(tag):
    name,arm,task,seed=PILOTS[tag]
    file=STUDY/"configs"/(name+".json")
    cfg=dict(doc(PLAN)["settings"],pilot=True,pilot_seed=seed,arm=arm,task=task,mutants=1,parallel=2,seed=443)
    assert doc(file)==cfg
    return file,dict(id=tag,settings=cfg)

def guard_markers():
    markers=doc(STUDY/"checks/isolation-markers.json")
    assert set(markers)=={"sibling","historical","withheld"} and len(set(markers.values()))==3
    for key,value in markers.items():
        once(LAB/"guard"/key/"unavailable.txt",(value+"\n").encode())

def entry_path(item):
    return STUDY/"configs/runs"/(item["id"]+".json")

def inputs(rows):
    paths=[STUDY/"src"/name for name in FILES]+[STUDY/name for name in SUPPLEMENT]
    paths.extend(p for p in (STUDY/"configs/pull_cube_tool").iterdir() if p.is_file())
    paths.extend(pilot_entry(tag)[0] for tag in PILOTS)
    paths.extend(entry_path(row) for row in rows)
    assert all(p.is_file() and not p.is_symlink() for p in paths),[str(p) for p in paths if not p.is_file()]
    return {p.relative_to(STUDY).as_posix():digest(p) for p in sorted(paths)}

def checkout_record(folder,item):
    repo=folder/"repo"
    assert folder.parent==LAB and folder.name==item["id"] and not folder.is_symlink()
    assert doc(folder/"settings.json")==item["settings"]
    parent=(folder/"upstream.txt").read_text().strip()
    assert re.fullmatch("[0-9a-f]{40}",parent)
    def git(*args):
        return sp.check_output(["git",*args],cwd=repo)
    assert git("rev-parse","HEAD").decode().strip()==(folder/"snapshot_base.txt").read_text().strip()
    assert not git("status","--porcelain","--untracked-files=no")
    assert git("rev-parse","HEAD^").decode().strip()==parent
    assert git("rev-parse",parent+"^{tree}").decode().strip()==TREE
    assert git("diff","--binary",parent,"HEAD")== (folder/"changes.patch").read_bytes()
    sp.run(["sha256sum","--status","-c","../ready.sha256"],check=True,cwd=repo)
    info=doc(folder/"profile_audit.json")
    cfg=item["settings"]
    assert info["gigaevo_core"]==CORE and info["pilot"] is cfg["pilot"]
    if cfg["pilot"]:
        base=cfg["pilot_seed"]
        for i,split in enumerate(("development","validation","heldout")):
            assert info["splits"][split]==[base+i*10,base+i*10+1]
        assert info["splits"]["scratch"]==list(range(base+30,base+34))
    else:
        base=7100 if cfg["task"]=="peg_insertion_side" else 8100
        for i,(split,n) in enumerate((("development",10),("validation",10),("heldout",20))):
            assert info["splits"][split]==list(range(base+i*100,base+i*100+n))
        assert info["splits"]["scratch"]==list(range(base+300,base+312))
    sid=(folder/"sandbox-id.txt").read_text().strip()
    assert re.fullmatch("[A-Za-z0-9]{10}",sid)
    scratch=LAB/"sc"/sid
    assert scratch.is_dir() and scratch.resolve()==scratch
    rel="src/gigaevo_robotics/evolution/imagination.json"
    hook=doc(repo/rel)
    assert hook["arm"]==cfg["arm"] and hook=={k:item["settings"][k] for k in hook}
    def norm(p):return p.read_text().replace(str(folder),"$SESSION").replace(str(scratch),"$SCRATCH")
    profile=(repo/"configs/evolutions/ab.local.yaml")
    pool=(repo/"configs/cluster/ab.local.yaml")
    # Full content of every tracked file except the single runtime JSON. This also covers
    # the K0 integration, seed code, sensors, simulator, scoring and archive implementation.
    entries=git("ls-tree","-r","-z","HEAD").split(b"\0")
    selected=[line for line in entries if not line.endswith(b"\t"+rel.encode())]
    assert len(entries)-len(selected)==1
    tree=b"\0".join(selected)
    assert b"src/gigaevo_robotics/evolution/imagination.py" in tree and rel.encode() not in tree
    normalized=dict(tree_sha256=hashbytes(tree),profile=hashbytes(norm(profile).encode()),
        pool=hashbytes(norm(pool).encode()),seed=info["seed_package_sha256"],task=info["task_sha256"],
        hook_without_arm={k:v for k,v in hook.items() if k!="arm"})
    return dict(parent=parent,sandbox_id=sid,ready=digest(folder/"ready.sha256"),commit=git("rev-parse","HEAD").decode().strip(),
        diff=digest(folder/"changes.patch"),normalized=normalized)

def prepare_one(row,path):
    directory=LAB/row["id"]
    assert directory.resolve()==directory
    if not (directory/"ready.sha256").exists():
        assert not (directory/"progress.jsonl").exists()
        directory.mkdir(exist_ok=True,mode=0o700)
        with (directory/"prepare.log").open("ab") as log:
            sp.run(["bash",str(STUDY/"src/prepare.sh"),row["id"],str(path)],
                cwd=STUDY,stdout=log,stderr=sp.STDOUT,check=True)
    return checkout_record(directory,row)

def prepare():
    assert not PRIVATE.exists() and not LOCK.exists()
    sp.run([sys.executable,"-B",str(STUDY/"src/environment.py")],check=True)
    guard_markers()
    plan=doc(PLAN)
    rows=planned(plan)
    for row in rows:once(entry_path(row),row["settings"])
    baseline=inputs(rows)
    records={}
    for row in rows:
        assert not (LAB/row["id"]/"progress.jsonl").exists()
        records[row["id"]]=prepare_one(row,entry_path(row))
        print(now(),row["id"],"ready",flush=True)
    parent,={r["parent"] for r in records.values()}
    assert len({r["sandbox_id"] for r in records.values()})==len(rows)
    for i in range(0,len(rows),2):
        left,right=rows[i:i+2]
        a,b=left["id"],right["id"]
        assert {a[-1],b[-1]}=={"A","K"} and a[:-1]==b[:-1]
        assert records[a]["normalized"]==records[b]["normalized"],f"asymmetric configuration {a},{b}"
        assert {**left["settings"],"arm":b[-1]}==right["settings"]
    assert len({r["normalized"]["seed"] for r in records.values()})==1
    assert baseline==inputs(rows)
    assert (LAB/"provision/image.lock").read_text().strip()==(STUDY/"configs/image.lock").read_text().strip()
    body=blob(dict(schema=3,scope="paired_A_K",pilot_ids=list(PILOTS),admission_required=True,created_utc=now(),
        git=dict(reference_robotics=ROBOTICS,upstream_commit=parent,tree=TREE,core=CORE),
        plan=plan,order=[r["id"] for r in rows],sources=baseline,prepared=records))
    once(LOCK,body)
    once(PRIVATE,body)
    once(STUDY/"data/preregistration.sha256",(hashbytes(body)+"  preregistration.json\n").encode())
    for row in rows:
        once(LAB/row["id"]/"authorized.json",dict(id=row["id"],sha256=hashbytes(body),
               ready=records[row["id"]]["ready"]))
    print("LOCKED",hashbytes(body),now(),flush=True)

def locked():
    assert PRIVATE.read_bytes()==LOCK.read_bytes()
    data=doc(LOCK)
    rows=planned(data["plan"])
    assert data["order"]==[r["id"] for r in rows]
    assert data["sources"]==inputs(rows),"research inputs changed after lock"
    return data,rows

def branchrows(rows):
    assert len(rows)==12 and not any(r["optional"] for r in rows)
    return rows

def pilot_proof(tag):
    assert tag in PILOTS
    return STUDY/f"checks/pilot-{tag}.json"

def authorize_pilot(session):
    assert not ADMISSION.exists() and not PRIVATE_ADMISSION.exists()
    _,row=pilot_entry(session.name)
    assert doc(session/"settings.json")==row["settings"] and session.parent==LAB
    rows=planned(doc(PLAN))
    sources=inputs(rows)
    if PRIVATE.exists() or LOCK.exists():assert locked()[0]["sources"]==sources
    assert not any((LAB/r["id"]/"progress.jsonl").exists() for r in rows)
    ticket=doc(session/"pilot-authorization.json")
    assert ticket["sources"]==sources and ticket["checkout"]==checkout_record(session,row)

def require_admission():
    assert PRIVATE_ADMISSION.is_file() and ADMISSION.is_file(),"complete and admit all technical pilots first"
    assert PRIVATE_ADMISSION.read_bytes()==ADMISSION.read_bytes()
    receipt=doc(ADMISSION)
    assert receipt["preregistration"]==digest(LOCK) and receipt["review"].strip()
    assert receipt["checks"]=={tag:digest(pilot_proof(tag)) for tag in PILOTS}
    for tag in PILOTS:
        proof=doc(pilot_proof(tag))
        assert proof["media"]==digest(STUDY/f"checks/media-{tag}.json")
        assert proof["archive"]==digest(STUDY/f"pilot/{tag}/SHA256SUMS")

def authorize(session,phase):
    assert phase in ("search","recover","finalization")
    data,rows=locked()
    require_admission()
    tag=session.name
    assert session==LAB/tag and doc(session/"authorized.json")==dict(id=tag,sha256=digest(LOCK),
                ready=data["prepared"][tag]["ready"])
    order=branchrows(rows)
    step=next(i for i,row in enumerate(order) if row["id"]==tag)
    assert data["prepared"][tag]==checkout_record(session,order[step])
    for prior in order[:step]:
        # Only readiness is checked. No programs, clips, outcomes or logs cross the boundary.
        assert (LAB/prior["id"]/"final-sealed.json").is_file()
    assert not any((LAB/r["id"]/"progress.jsonl").exists() for r in order[step+1:])
    assert not (session/"final-sealed.json").exists()
    assert (session/"search-sealed.json").is_file()==(phase=="finalization")

if __name__=="__main__":
    if sys.argv[1:]==["prepare"]:
        with controller():prepare()
    elif sys.argv[1:]==["verify"]:print(locked()[0]["created_utc"],digest(LOCK))
    else: raise SystemExit("use prepare or verify")
