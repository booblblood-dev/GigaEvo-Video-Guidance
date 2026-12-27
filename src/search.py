"""Observe a single already prepared GigaEvo search. All scoring and mutations stay in the harness."""
import datetime, os, sys, time, subprocess as sp, json, traceback
from pathlib import Path
from gigaevo_robotics.runs.workspace import is_alive

HERE=Path(__file__).resolve().parent
session=Path(os.environ["SESSION"]).resolve()
repo=Path.cwd()
progress=session/"progress.jsonl"
cfg=json.loads((session/"settings.json").read_text())
assert repo==session/"repo" and session.parent==Path(os.environ["L"])
def mark(phase,**data):
    row=dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),ts=time.time(),mono=time.monotonic(),
             raw=time.clock_gettime(time.CLOCK_MONOTONIC_RAW),session=session.name,phase=phase,**data)
    with progress.open("a") as f:
        f.write(json.dumps(row)+"\n")
    print(row,flush=True)

def lines(path):
    if not path.exists():return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]

def wait(cond,seconds,msg,period=2):
    end=time.monotonic()+seconds
    while not cond():
        if time.monotonic()>end:raise TimeoutError(msg)
        time.sleep(period)

def alive(run,who):
    return is_alive(run/"pids"/f"{who}.pid")

def main():
    assert not (session/"search-sealed.json").exists()
    recovering=sys.argv[1:]==["--resume"]
    if not recovering:
        assert not progress.exists() and not list((repo/"runs").glob("ab.local-*"))
    else:
        reason=os.environ.get("RECOVERY_REASON","").strip()
        assert len(reason)>8 and progress.exists()
        run,=list((repo/"runs").glob("ab.local-*"))
        assert not any(alive(run,k) for k in ("coordinator","pool_manager","post_run","finalize"))
        assert not (run/"final/manifest.json").exists()
        complete=sum(r["event"] in ("evaluated","no_child") for r in lines(run/"mutation_attempts.jsonl"))
        assert complete<cfg["mutants"]
        with (session/"recoveries.jsonl").open("a") as out:
            out.write(json.dumps(dict(ts=time.time(),reason=reason,run=run.name,already_terminal=complete))+"\n")
        if (session/"runtime-admission.json").exists():
            (session/"runtime-admission.json").rename(session/("prior-runtime-%d.json"%time.time_ns()))
    sp.run(["sha256sum","--status","-c","../ready.sha256"],check=True)
    assert (session/"snapshot_base.txt").read_text().strip()==sp.check_output(["git","rev-parse","HEAD"],text=True).strip()
    assert not sp.check_output(["git","status","--porcelain","--untracked-files=no"])
    if cfg["pilot"]:
        from freeze import authorize_pilot
        authorize_pilot(session)
    else:
        from freeze import authorize
        authorize(session,phase="recover" if recovering else "search")
    start=lines(progress)[0]["ts"] if recovering else time.time()
    mark("resume" if recovering else "launch",pilot=cfg["pilot"],mutants=cfg["mutants"],task=cfg["task"],arm=cfg["arm"])
    mode=["resume",run.name] if recovering else ["--profile","configs/evolutions/ab.local.yaml"]
    with (session/"launch.log").open("ab" if recovering else "xb") as f:
        launch=sp.Popen(["bash","scripts/launch_evolution.sh",*mode],
                      stdin=sp.DEVNULL,stdout=f,stderr=sp.STDOUT)
        rc=launch.wait(timeout=3600)
    if rc:
        raise RuntimeError(f"launcher rc={rc}")
    run,=list((repo/"runs").glob("ab.local-*"))
    (session/"run.id").write_text(run.name+"\n")
    mark("search",run=run.name)
    wait(lambda:(run/".hydra/config.yaml").is_file() or not alive(run,"coordinator"),300,"Hydra registration")
    if (run/".hydra/config.yaml").is_file():
        with (session/"resolved.json").open("w") as f, (session/"verify.log").open("w") as err:
            verify=sp.run([sys.executable,str(HERE/"profile_giga.py"),"--verify-run",str(run)],stdout=f,stderr=err)
        mark("runtime_profile",passed=verify.returncode==0)
        if verify.returncode!=0:
            with (session/"profile-stop.log").open("ab") as log:
                sp.run(["bash","scripts/launch_evolution.sh","stop",run.name,"--reason","AK profile verification failed"],
                       check=True,stdout=log,stderr=sp.STDOUT,timeout=400)
            raise RuntimeError("Resolved search profile failed a mandatory check")
        receipt=json.loads((session/"resolved.json").read_text())
        assert receipt["ok"] and receipt["run"]==run.name
        admission=session/".runtime-admission.tmp"
        admission.write_text(json.dumps({k:receipt[k] for k in ("run","ok","config_sha256")})+"\n")
        admission.replace(session/"runtime-admission.json")
    else:
        raise RuntimeError("Coordinator failed before publishing its configuration")
    while alive(run,"coordinator"):
        time.sleep(4)
    mark("coordinator_finished")
    wait(lambda:not any(alive(run,p) for p in ("pool_manager","post_run","coordinator")),1500,"draining workers")
    attempts=lines(run/"mutation_attempts.jsonl")
    events=lines(run/"manifest_events.jsonl")
    last_start=max([i for i,r in enumerate(events) if r.get("kind") in ("start","resume")]+[0])
    flag=[r.get("kind") for r in events[last_start:] if r.get("kind") in
        {"infra_blocked","aborted","stopped","engine_error","failed"}]
    found=list((run/"storage").glob("*/run_state.json"))
    assert len(found)==1 and not flag,(len(found),flag)
    ledger=json.loads(found[0].read_text())["engine:snapshot"]
    state=json.loads(ledger) if isinstance(ledger,str) else ledger
    reason=state.get("completion_reason")
    report=dict(run=run.name,started=start,closed=time.time(),total=state["total_mutants"],reason=reason,
        children=sum(x.get("event")=="child" for x in attempts),evaluated=sum(x.get("event")=="evaluated" for x in attempts),
        no_child=sum(x.get("event")=="no_child" for x in attempts),infra=sum(x.get("event")=="infra_failure" for x in attempts))
    mark("closed",**report)
    assert reason=="max_mutants_reached",report
    assert report["total"]==report["children"] and not report["infra"] and report["children"]==report["evaluated"],report
    assert report["evaluated"]+report["no_child"]==cfg["mutants"],report
    assert not any(x.get("reason") in ("never_ingested","internal_error","context_leak","parent_unresolvable")
                   for x in attempts if x.get("event")=="no_child")
    assert len({x["mutation_id"] for x in attempts if x.get("event") in ("evaluated","no_child")})==cfg["mutants"]
    assert json.loads((session/"resolved.json").read_text())["ok"]
    sys.path.insert(0,str(HERE.parent/"checks"))
    from gate import verify as check_delivery
    report["delivery"]=check_delivery(run,cfg)
    (session/"search-sealed.json").write_text(json.dumps(report,indent=2)+"\n")
    mark("search_sealed")

if __name__=="__main__":
    try: main()
    except BaseException as e:
        mark("failed",error=type(e).__name__,detail=str(e)[:220])
        raise
