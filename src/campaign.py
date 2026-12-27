"""Serial owner of preregistered independent searches. Reads technical data only."""
import json, os, shutil, subprocess as sp, sys, time
from freeze import STUDY, LAB, LOCK, digest, now, locked, branchrows, require_admission, controller
from monitor import clocks, watch

def records(path):
    if not path.is_file():return []
    rows=[]
    for line in path.read_bytes().splitlines():
        try: rows.append(json.loads(line))
        except ValueError: pass
    return rows

def note(event,**kwargs):
    row={**clocks(),"event":event,**kwargs}
    print(row["utc"],event,kwargs,flush=True)
    target="pilot-events.jsonl" if kwargs.get("session","").startswith("pilot") else "campaign.jsonl"
    with (LAB/target).open("a") as out:out.write(json.dumps(row)+"\n")

def elapsed(session):
    marks=records(session/"progress.jsonl")
    assert marks[0]["phase"]=="launch" and marks[-1]["phase"]=="final_sealed"
    return marks[-1]["ts"]-marks[0]["ts"]

def status():
    print(now(),flush=True)
    study,rows=locked()
    print("pilots admitted" if (LAB/"admission.json").is_file() else "awaiting admission", flush=True)
    for row in branchrows(rows):
        tag=row["id"]
        root=LAB/tag
        marks=records(root/"progress.jsonl")
        if not marks:continue
        terminal=marks[-1]["phase"]
        if terminal=="final_sealed":
            print(tag,terminal,round(elapsed(root)/60,1),"min")
            continue
        events=[]
        for path in (root/"repo/runs").glob("ab.local-*/study_events.jsonl"):
            events.extend(records(path))
        names=[x["event"] for x in events]
        msgs=[tag,terminal,"mutations_started",names.count("mutation_start"),
              "sessions_ended",names.count("session_end")]
        if events:
            msgs+=["last_event",names[-1],"age_s",round(time.time()-events[-1]["ts"])]
        print(*msgs)
        telemetry=records(root/"monitor.jsonl")
        if telemetry: print(telemetry[-1])
    all_events=records(LAB/"campaign.jsonl")
    if all_events:print("controller",all_events[-1])

def execute(tag,recovery=False):
    base=LAB/tag
    if (base/"final-sealed.json").is_file():return
    if shutil.disk_usage("/mnt/c").free<18*2**30:raise RuntimeError("Insufficient free data disk")
    def phase(stage,argv):
        note(stage,session=tag)
        with (base/"controller.log").open("ab") as log:
            proc=sp.run(["bash",str(STUDY/"src"/argv[0]),tag,*argv[1:]],cwd=STUDY,
                        stdin=sp.DEVNULL,stdout=log,stderr=sp.STDOUT)
        if proc.returncode:
            note("needs_recovery",session=tag,phase=stage,rc=proc.returncode)
            raise SystemExit(proc.returncode)
    with watch(base/"monitor.jsonl"):
        if not (base/"search-sealed.json").exists():
            args=["search.sh"]
            if (base/"progress.jsonl").exists():
                if not recovery:
                    raise RuntimeError(f"interrupted session {tag}, use documented recovery")
                args+=["--resume"]
            phase("search",args)
        assert (base/"search-sealed.json").exists()
        phase("finalization",["finalize.sh"])
        assert (base/"final-sealed.json").exists()
    note("session_sealed",session=tag,seconds=round(elapsed(base),3))

def run(recover=None):
    if recover:
        assert os.environ.get("RECOVERY_REASON","").strip()
        assert (LAB/recover/"progress.jsonl").is_file()
    study,rows=locked()
    require_admission()
    sp.run([sys.executable,"-B",str(STUDY/"src/environment.py")],check=True)
    note("controller_start",lock=digest(LOCK),recovery=recover)
    for row in rows:
        tag=row["id"]
        if row not in branchrows(rows):continue
        if (LAB/tag/"final-sealed.json").is_file():continue
        if recover is not None and tag!=recover:
            raise RuntimeError("recovery id is not the first incomplete search")
        execute(tag,recover==tag)
        recover=None
    note("all_sessions_sealed",count=len(branchrows(rows)))

if __name__=="__main__":
    if sys.argv[1:]==["status"]:status()
    else:
        with controller():
            if sys.argv[1:]==["run"]:run()
            elif len(sys.argv)==3 and sys.argv[1]=="resume":run(sys.argv[2])
            else:raise SystemExit("use run, status or resume ID")
