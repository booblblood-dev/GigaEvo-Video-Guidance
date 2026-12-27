"""Top-1 development archive candidate, validation, immutable manifest, held-out once."""
from pathlib import Path
import hashlib, os, json, sys, time, subprocess as sp, yaml, fcntl
from search import cfg, session, mark, wait, lines, repo, alive
from gigaevo_robotics.launcher.command import pool_argv, pythonpath
from gigaevo_robotics.final.manifest import dev_candidates, load_manifest
from gigaevo_robotics.evolution.problem import load_task

def doc(p):
    return json.loads(p.read_bytes())

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def start(cmd, log, snapshot, env):
    with (session/log).open("ab", buffering=0) as stream:
        return sp.Popen(cmd, stdin=sp.DEVNULL, stdout=stream, stderr=sp.STDOUT, env=env, cwd=snapshot)

def main(registry):
    name=(session/"run.id").read_text().strip()
    run=(repo/"runs"/name).resolve()
    assert run.parent==repo/"runs" and name==doc(session/"search-sealed.json")["run"]
    assert not any(alive(run,p) for p in ("finalize","pool_manager","post_run","coordinator"))
    assert not (session/"final-sealed.json").exists()
    if cfg["pilot"]:
        from freeze import authorize_pilot
        authorize_pilot(session)
    else:
        from freeze import authorize
        authorize(session,phase="finalization")
    pool=yaml.safe_load((run/"pool.yaml").read_text())
    queue=Path(pool["queue"]).resolve()
    assert queue.parent==(session/"queue").resolve() and queue.name==name
    snapshot=run/"code"/pool["expected_snapshot"]
    assert (snapshot/".snapshot_id").read_text().strip()==pool["expected_snapshot"]
    hydra=yaml.safe_load((run/".hydra/config.yaml").read_text())
    problem=Path(hydra["problem"]["dir"])
    if not problem.is_absolute():
        problem=(snapshot/problem).resolve()
    task=load_task(problem)
    final=run/"final"
    planner=dev_candidates(run)[0]
    validations=list((final/"validation").glob("*.json"))
    heldouts=list((final/"heldout").glob("*.json"))
    frozen=(final/"manifest.json").is_file()
    records=lines(registry)
    other=[x for x in records if x.get("task")==task.simulator_config_sha256 and x.get("run")!=str(run)]
    own=[x for x in records if x.get("run")==str(run)]
    # An already complete held-out is never submitted again, even on process recovery.
    begun=time.time()
    if not heldouts:
        if own and any(x["event"]=="heldout_start" for x in own):
            assert frozen and list((final/"heldout").glob("*.json.partial")), "inspect incomplete admission"
            last=[x for x in own if x["event"]=="heldout_start"][-1]
            assert any(x["event"]=="heldout_end" and x["start_id"]==last["start_id"] and
                x["status"]=="incomplete" for x in records)
        if frozen:
            assert len(validations)==1 and load_manifest(final)["planner"]["package_sha256"]==planner.package.sha256
            only="heldout"
        else:
            assert not validations and not list((final/"validation").glob("*.partial")), "inspect interrupted validation"
            only="all"
        py=sys.executable
        env=dict(os.environ,VERA_SNAPSHOT=str(snapshot),PYTHONPATH=pythonpath(snapshot))
        cmd=[py,str(snapshot/"scripts/finalize_evolution.py"),str(run),"--queue-root",str(queue),
             "--protocol",str(snapshot/"configs/eval_protocols/known_asset_variable_pose.yaml"),
             "--top-k","1","--only",only,"--registry",str(registry),"--deadline-s","3600",
             "--required-sandbox","landlock+seccomp"]
        if other:
            reason=("Separate unscored technical pilot" if cfg["pilot"] else
                    "Independent search in the registered A/K acquisition series")
            cmd+=["--override-reason",reason+" "+session.name+". Same fixed task and protocol. One held-out per frozen search."]
        mark("finalization_start",stage=only,paired_admission=bool(other))
        with (session/"finalize-commands.jsonl").open("a") as f:
            f.write(json.dumps(cmd)+"\n")
        owner=start(cmd,"finalize.log",snapshot,env)
        wait(lambda:owner.poll() is not None or alive(run,"finalize"),120,"finalize registration",.4)
        manager=None
        if owner.poll() is None:
            manager=start(pool_argv(py,snapshot,run,"finalize")+["--interval","4","--orphan-exit-s","8"],
                          "finalize_pool.log",snapshot,env)
        rc=owner.wait(timeout=7500)
        if manager:
            assert owner.poll() is not None and queue.parent==(session/"queue").resolve()
            (queue/"STOP").touch()
            assert manager.wait(timeout=500)==0
        assert rc==0, f"finalizer rc={rc}"
    manifest=load_manifest(final)
    assert manifest["planner"]["package_sha256"]==planner.package.sha256
    seal=dict(start=begun,run=name,chosen=planner.program_id,sha256=planner.package.sha256,
              manifest_sha256=manifest["manifest_sha256"],splits={})
    for split,count in (("validation",10),("heldout",20)):
        path,=list((final/split).glob("*.json"))
        rec=doc(path)
        assert rec["valid"] and rec["status"]=="completed" and rec["n_episodes"]==(2 if cfg["pilot"] else count)
        assert rec["planner_sha256"]==planner.package.sha256 and rec["split"]==split
        assert rec["sandbox_required"]=="landlock+seccomp" and not rec["sandbox_violations"]
        assert rec["code_snapshot"]==rec["worker_snapshot"]==pool["expected_snapshot"]
        assert rec["evaluation_result"]["requested"]==[e.model_dump(mode="json") for e in getattr(task.seed_protocol,split)]
        seal["splits"][split]=dict(file=path.name,sha256=digest(path),episodes=rec["n_episodes"])
    ledger=lines(registry)
    tickets={x["start_id"] for x in ledger if x["event"]=="heldout_start" and x["run"]==str(run)
             and x["manifest"]==manifest["manifest_sha256"]}
    official=[x for x in ledger if x["event"]=="heldout_end" and x["status"]=="completed"
              and x["start_id"] in tickets]
    assert len(official)==1
    seal["end"]=time.time()
    (session/"final-sealed.json").write_text(json.dumps(seal, indent=2)+"\n")
    mark("final_sealed",valid=True,seconds=round(seal["end"]-begun,2))

if __name__=="__main__":
    base=session.parent/"admission"/("pilot" if cfg["pilot"] else "scored")
    base.mkdir(parents=True,exist_ok=True)
    with (base/"owner.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            main(base/"heldout_ledger.jsonl")
        except BaseException as exc:
            mark("finalize_failed",error=type(exc).__name__,detail=str(exc)[:220])
            raise
