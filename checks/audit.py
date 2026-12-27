"""Independent, read-only tests of an exported run. No imports from a coding agent or planner."""
from pathlib import Path
from PIL import Image
import argparse, ast, json, hashlib, re, collections, math
if __package__:
    from .gate import verify as verify_delivery
else:
    from gate import verify as verify_delivery
BASE=Path(__file__).resolve().parents[1]
def js(p): return json.loads(p.read_bytes())
def rows(p): return [json.loads(x) for x in p.read_bytes().splitlines() if x.strip()] if p.exists() else []
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,"sha256").hexdigest()
def pix(img):return hashlib.sha256(img.tobytes()).hexdigest()
def split_seeds(v):return [r["seed"] for r in v["requested"]]
def finals(result):
    actual={x["episode"]["seed"]:x for x in sorted(result["episodes"],key=lambda x:x["attempt"])}
    return [actual[seed] for seed in split_seeds(result)]
def check_hashes(root):
    listed=set()
    for line in (root/"SHA256SUMS").read_text(encoding="utf-8").splitlines():
        expected,name=line.split("  ",1)
        p=root/name
        assert p.resolve().is_relative_to(root.resolve()) and not p.is_symlink() and sha(p)==expected,name
        assert name not in listed and p.relative_to(root).as_posix()==name
        listed.add(name)
    actual=set()
    for path in root.rglob("*"):
        assert not path.is_symlink()
        if path.is_file(): actual.add(path.relative_to(root).as_posix())
    assert len(listed)>20 and actual==listed|{"SHA256SUMS"},actual.symmetric_difference(listed)
    return len(listed)

def strict(path,run_id):
    probe=(BASE/"checks/isolation-markers.json")
    labels=list(js(probe).values())+[run_id]
    report=js(path/"context/PARENT_EVALUATION.json")
    assert set(report["metrics"])<={"success_rate","program_errors","is_valid","bd_gripper_events","bd_base_travel"}
    private=re.compile(r'"(?:audit_[^"]+|scene_seed|subgoal_progress|next_subgoal_progress|subgoals_verified|'
                       r'furthest_subgoal|next_subgoal|bd_grasp_fraction|bd_furthest_subgoal|grasp_steps|'
                       r'world_state|object_world_pose|scene_configuration|heldout|validation)"\s*:')
    inspected=0
    for folder in ("context","trials","videoframes"):
        for p in (path/folder).rglob("*"):
            if p.suffix in (".json",".jsonl",".md",".txt") and p.is_file():
                text=p.read_text(encoding="utf-8")
                assert private.search(text) is None,p
                assert not any(mark in text for mark in labels),p
                inspected+=1
    for name in ("prompt.md","baseline_prompt.md"):
        if (path/name).is_file():
            text=(path/name).read_text(encoding="utf-8")
            assert not any(mark in text for mark in labels)
            assert "VIDEO_PROMPT.txt" not in text
    assert not (path/"context/library").exists()
    knowledge=js(path/"knowledge_snapshot.json")
    assert knowledge["mode"]=="frozen" and knowledge["snapshot_id"]=="K0"
    assert knowledge["manifest_sha256"]==hashlib.sha256(b"").hexdigest()
    return inspected

def check_delivery(path,evidence,sandbox):
    delivery=js(path/"imagination/delivery.json")["images"]
    ctx=path/"context"
    baseline=js(path/"imagination/baseline_delivery.json")["images"] if evidence["status"]=="paired" else []
    all_images=delivery+baseline
    assert sorted(x["png"] for x in all_images)==sorted(p.relative_to(ctx).as_posix() for p in ctx.rglob("*.png"))
    assert sorted(x["file"] for x in all_images if x["file"].endswith(".webp"))==sorted(
        p.relative_to(ctx).as_posix() for p in ctx.rglob("*.webp"))
    for x in all_images:
        assert (ctx/x["file"]).stat().st_size==x["bytes"]
        assert (ctx/x["png"]).stat().st_size==x["png_bytes"]
        with Image.open(ctx/x["file"]) as encoded,Image.open(ctx/x["png"]) as orig:
            assert orig.format=="PNG" and list(orig.size)==x["size"]==list(encoded.size)
            assert encoded.format==("PNG" if x["file"]==x["png"] else "WEBP")
            assert pix(orig.convert("RGBA"))==pix(encoded.convert("RGBA"))==x["rgba_sha256"]
    result=js(path/"coding_agent_result.json")
    assert sha(path/"prompt.md")==result["prompt_sha256"]
    backend=result["backend"]
    assert backend["model_requested"]=="gpt-6.1-sol" and backend["effort"]=="medium"
    assert backend.get("model_reported") in (None,"gpt-6.1-sol")
    args=backend["argv_redacted"]
    assert "--ephemeral" in args and "--ignore-user-config" in args and "--ignore-rules" in args
    assert 'web_search="disabled"' in args
    assert all(args[args.index(f)-1]=="--disable" for f in ("multi_agent","multi_agent_v2"))
    args_images=[args[i+1] for i,v in enumerate(args) if v=="--image"]
    assert len(args_images)==len(delivery)
    assert all(p.endswith("/context/"+x["file"]) for p,x in zip(args_images,delivery))
    assert all("/sc/"+sandbox+"/" in p for p in args_images)
    receipts=list((path/"agent").glob("*.images.json"))
    assert receipts or result["status"]!="ok"
    for p in receipts:
        rec=js(p)
        assert [x["sha256"] for x in rec["images"]]==[x["sha256"] for x in delivery]
        assert all(x["delivery"]=="native_attachment" for x in rec["images"])
    pages=evidence["pages"]
    assert [x["png_sha256"] for x in all_images if x["png"].startswith("sequence/")]==[p["sha256"] for p in pages]
    if not pages:return len(delivery)
    assert len(pages)==6
    ids=[j["frame"] for p in pages for j in p["rows"]]
    meta=js(path/"imagination/video.json")
    assert ids==[round(i*(meta["frames"]-1)/23) for i in range(24)]
    for page in pages:
        with Image.open(ctx/"sequence"/page["file"]) as f:
            assert f.mode=="RGB" and list(f.size)==page["size"]
            width,height=f.size
            assert pix(f)==page["left_sha256"]
            assert height<=2048 and width<=2048 and math.ceil(width/32)*math.ceil(height/32)<=2500
            assert len(page["rows"])==4
            for j,row in enumerate(page["rows"]):
                frame=row["frame"]
                assert row["tick"]==meta["frame_ticks"][frame] and row["physical_s"]==row["tick"]/meta["sim_freq"]
                assert row["pts_s"]==frame/24
                tile=f.crop((0,j*height//4+28,width,(j+1)*height//4))
                assert [pix(tile)]==row["tile_sha256"] and tile.width*meta["height"]==tile.height*meta["width"]
    for page in evidence.get("demo_pages",[]):
        source=ctx/"demo"/page["file"]
        assert sha(source)==page["sha256"]
        with Image.open(source) as image:
            assert image.mode=="RGB" and list(image.size)==page["size"]
            width,height=image.size
            assert width<=690 and height<=4*(391+28) and height%4==0
            for row,entry in enumerate(page["rows"]):
                tile=image.crop((0,row*height//4+28,width,(row+1)*height//4))
                assert [pix(tile)]==entry["tile_sha256"]
    return len(delivery)

def check_source(path,run,queue,evidence,parent,cfg,official):
    media=path/"imagination"
    assert evidence["arm"]==cfg["arm"] and evidence["mutation_id"]==path.name
    assert parent["sha256"]==evidence["parent_sha256"] and parent["program"]==evidence["parent_id"]
    assert parent["mutation"]==evidence["parent_mutation_id"]
    launch=cfg["arm"]=="K" and evidence["step"]==1
    failed=(0,finals(official)[0]) if launch else next(((i,x) for i,x in enumerate(finals(official)) if x["outcome"]!="success"),None)
    if failed is None:
        assert evidence["status"]=="no_failure" and not evidence["pages"]
        return
    i,episode=failed
    assert i==evidence["index"] and evidence["request"]==parent["request"]
    if not evidence["pages"]:
        assert evidence["status"] in ("missing_recording","incomplete_recording","first_failure_without_complete_execution")
        assert "alternative" not in evidence
        return
    assert episode["outcome"]=="task_failure"
    uri,=[v for v in episode["artifact_uris"] if v.endswith("/rollout.mp4")]
    src=queue/uri
    assert sha(src)==evidence["source_sha256"]==sha(media/"source.mp4")
    assert sha(src.with_name("video.json"))==sha(media/"video.json")
    real=js(media/"video.json")
    assert real["video_sha256"]==sha(src) and real["full_failure"]
    assert (real["width"],real["height"],real["fps"])==(cfg["width"],cfg["height"],24)
    assert real["frames"]==120 and real["physical_s"]==5
    assert real["frame_ticks"]==[round(i*5*real["sim_freq"]/119) for i in range(120)]
    with Image.open(media/"frame.png") as frame:
        assert pix(frame.convert("RGB"))==real["rgb_sha256"][0]==evidence["initial_rgb"]
    assert sha(media/"frame.png")==evidence["picture_sha256"]
    if launch:
        assert evidence["status"]=="paired" and i==0 and parent["mutation"] is None
        assert sha(run/"seed_video/frame.png")==evidence["picture_sha256"]
    else:
        assert evidence["status"]=="baseline" and not evidence.get("alternative")


def check_mounts(root,cfg):
    log=rows(root/"mounts.jsonl")
    assert sum(r["task_id"].startswith("mutation-") for r in log)>=cfg["mutants"]
    assert any(r["task_id"]=="initial-picture" for r in log)==(cfg["arm"]=="K")
    for r in log:
        assert r["markers_checked"]==3 and not r["other_searches_mounted"] and not r["study_mounted"]
        counts=r["counts"]
        assert sum(counts.values())==r["mounts"] and counts["run_scratch"]>=2 and counts["codex_binary"]==1
        assert set(counts)<={"run_scratch","run_temp","python_env","codex_binary","interpreter","standard_library"}
    return len(log)


def template(filename,label):
    """Read the frozen text literals without executing the experiment's modules."""
    tree=ast.parse((BASE/"src"/filename).read_bytes())
    item,=[node.value for node in tree.body if isinstance(node,ast.Assign)
           and any(isinstance(t,ast.Name) and t.id==label for t in node.targets)]
    return ast.literal_eval(item)


def check_stage(path,run,events_m):
    evidence=js(path/"imagination/stage.json")
    assert evidence["initial_context"]==["demo"] and evidence["initial_workspace"]==[]
    assert sha(path/"context/BASELINE_REQUEST.md")==sha(path/"baseline_prompt.md")
    description=(run/"seed_video/description.txt").read_text(encoding="utf-8")
    initial=(path/"prompt.md").read_text(encoding="utf-8")
    assert initial==template("stage.py","INTRO").format(description=description)
    guide=BASE/"configs/kling-guide.txt"
    assert sha(guide)==js(run/"seed_video/receipt.json")["binding"]["guide_sha256"]
    request=(template("startup.py","HEADER")+description+"\n\nKling technical reference:\n"
             +guide.read_bytes().decode("utf-8")+template("startup.py","FOOTER"))
    assert request.encode()==(run/"seed_video/request.txt").read_bytes()
    events=[e for e in events_m if e["event"] in ("strategy_start","strategy_sealed","context_unlocked","strategy_end")]
    assert [e["event"] for e in events]==["strategy_start","strategy_sealed","context_unlocked","strategy_end"]
    assert events[1]["strategy_sha256"]==evidence["strategy_sha256"]
    assert events[3]["status"]=="ok"
    assert evidence["started_raw"]<=events[0]["raw"]<=evidence["sealed_raw"]<=events[1]["raw"]
    assert events[1]["raw"]<=evidence["unlocked_raw"]<=events[2]["raw"]<=evidence["ended_raw"]<=events[3]["raw"]
    assert any(e["event"]=="session_slot" and e["raw"]<=evidence["started_raw"] for e in events_m)
    assert any(e["event"]=="session_end" and e["raw"]>=evidence["ended_raw"] for e in events_m)
    logs=[e for p in (path/"agent").glob("*.stdout") for e in rows(p)]
    viewed=[e for e in logs if e.get("type")=="item.completed" and (e.get("item") or {}).get("tool")=="view_image"]
    assert len(viewed)==evidence["view_image_calls"]
    threads=[e["thread_id"] for e in logs if e.get("type")=="thread.started"]
    assert threads==[evidence["session_id"]],threads
    return len(evidence["views"])


def audit(root,verify=True):
    if not __debug__:raise RuntimeError("Run checks without -O")
    root=root.resolve()
    run=root/"run"
    queue=root/"queue"
    count=check_hashes(root) if verify else None
    cfg=js(root/"settings.json")
    mounts=check_mounts(root,cfg)
    sandbox=(root/"sandbox-id.txt").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"[a-zA-Z0-9]{10}",sandbox)
    delivery=verify_delivery(run,cfg)
    assert delivery==js(root/"search-sealed.json")["delivery"]
    assert js(root/"EXPORT.json")["run_id"]==js(root/"final-sealed.json")["run"]==js(root/"search-sealed.json")["run"]
    lock=js(root/"profile_audit.json")
    runtime=js(root/"resolved.json")
    assert runtime["ok"] and runtime["resolved"]==lock["resolved"]
    assert sha(run/".hydra/config.yaml")==runtime["config_sha256"]
    flags=runtime["resolved"]
    assert all(not flags[k] for k in ("visual_analysis","insights","library","library_search","services",
                   "capabilities","stall","phase_cutoff","fitness_threshold","arena"))
    assert flags["feedback"]=="strict" and flags["sandbox"]=="landlock+seccomp" and flags["paired_gate"]
    assert flags["max_in_flight"]==1
    splits=runtime["splits"]
    seeds=sum(splits.values(),[])
    assert len(seeds)==len(set(seeds))
    assert js(run/"experience/snapshot.json")["members"] in ([],{})
    assert js(run/"post_run.json")["insights"]["rows"]==0 and js(run/"post_run.json")["skills"]["status"]=="skipped"
    attempts=rows(run/"mutation_attempts.jsonl")
    events=rows(run/"study_events.jsonl")
    programs={p["program"]:p for p in js(root/"programs/index.json")}
    seed,=[p for p in programs.values() if not p["parents"]]
    assert seed["sha256"]==lock["seed_package_sha256"]
    evalues={}
    for p in programs.values():
        assert not (root/p["path"]/"VIDEO_PROMPT.txt").exists()
        ev=js(queue/"results"/(p["request"]+".json"))
        assert ev["candidate_sha256"]==p["sha256"] and ev["split"]=="development"
        assert split_seeds(ev)==splits["development"]
        assert ev["status"] in ("completed","rejected")
        evalues[p["program"]]=ev
    first=[x for x in attempts if x["event"] in ("no_child","child")]
    assert len(first)==cfg["mutants"]
    assert len(programs)==1+sum(x["event"]=="child" for x in first)
    assert not any(x["event"]=="infra_failure" for x in attempts)
    assert js(root/"search-sealed.json")["reason"]=="max_mutants_reached"
    totals=collections.Counter()
    exposures=collections.Counter()
    generations=set()
    sessions=set()
    if cfg["arm"]=="K":
        seed_video=run/"seed_video"
        writer=js(seed_video/"receipt.json")
        assert writer["model"]=="gpt-6.1-sol" and writer["effort"]=="medium"
        assert writer.get("reported") in (None,writer["model"])
        assert writer["session_id"]
        sessions.add(writer["session_id"])
        transcripts=[e for p in seed_video.glob("call-*/agent/*.stdout") for e in rows(p)]
        assert not any((e.get("item") or {}).get("type") in ("command_execution","tool_call","file_change","mcp_tool_call")
                       for e in transcripts)
        assert writer["session_id"] in [e.get("thread_id") for e in transcripts if e.get("type")=="thread.started"]
    for item in first:
        mid=item["mutation_id"]
        path=run/"mutations"/mid
        events_m=[e for e in events if (e.get("mutation") or e.get("mutation_id"))==mid]
        types=[e["event"] for e in events_m]
        assert types.index("evidence_end")<types.index("session_requested")<types.index("session_end")
        assert types.count("session_requested")==types.count("session_end")
        assert sum(e["event"]=="session_end" and e["status"]!="rate_limited" for e in events_m)==1
        totals["sessions"]+=types.count("session_end")
        totals["rate_limit_retries"]+=types.count("session_end")-1
        totals["visible_files_inspected"]+=strict(path,root.name)
        res=js(path/"coding_agent_result.json")
        if res.get("session_id"):
            assert res["session_id"] not in sessions
            sessions.add(res["session_id"])
        ev=js(path/"imagination/evidence.json")
        exposures[ev["status"]]+=1
        check_source(path,run,queue,ev,programs[item["parent_id"]],cfg,evalues[item["parent_id"]])
        totals["images_attached"]+=check_delivery(path,ev,sandbox)
        if ev["status"]=="paired":
            generations.add(ev["cache_key"])
            assert types.count("fal_start")==types.count("fal_end")==1
            assert types.index("fal_end")<types.index("session_requested")
            totals["real_images_opened"]+=check_stage(path,run,events_m)
            totals["synthetic_tiles"]+=sum(len(p["rows"]) for p in ev["demo_pages"])
        else:
            assert not set(types).intersection(("fal_start","strategy_start","writer_start"))
        if item["event"]=="child":
            totals["children"]+=1
            child,=[p for p in programs.values() if p["mutation"]==mid]
            assert child["parents"]==[item["parent_id"]] and child["sha256"]==item["child_sha256"]
            assert types.index("session_end")<types.index("program_sealed")<types.index("ingested")
            if not cfg["pilot"] or any(e["event"]=="evaluation_start" for e in events):
                binding_event=next(e for e in events_m if e["event"]=="program_sealed")
                official_start=next(e for e in events if e["event"]=="evaluation_start" and e["program"]==child["program"])
                assert binding_event["mono"]<official_start["mono"]
            binding=js(path/"imagination/binding.json")
            assert binding==item["sidecar"] and child["sha256"]==binding["program_sha256"]
            assert binding["mutation_id"]==mid
            assert binding["status"]=="not_requested"
    assert len(generations)==delivery["clips"]==int(cfg["arm"]=="K")
    manifest=js(run/"final/manifest.json")
    chosen=manifest["planner"]
    seal=js(root/"final-sealed.json")
    assert manifest["manifest_sha256"]==seal["manifest_sha256"]
    assert chosen["package_sha256"]==seal["sha256"]==programs[chosen["program_id"]]["sha256"]
    assert len(manifest["selection"]["candidates"])==1
    archive_ids={item for p in run.glob("storage/*/archives/*.json") for item in js(p).values()}
    assert chosen["program_id"] in archive_ids
    def rank(pid):
        pr=js(next(run.glob("storage/*/programs/"+pid+".json")))
        m=pr["metrics"]
        return (m.get("is_valid",0), m.get("success_rate",0), m.get("subgoal_progress",0),
                m.get("next_subgoal_progress",0), -m.get("program_errors",0), pr["created_at"])
    assert chosen["program_id"]==max(sorted(archive_ids),key=rank)
    for split in ("validation","heldout"):
        f,=list((run/"final"/split).glob("*.json"))
        d=js(f)
        assert d["valid"] and d["status"]=="completed" and not d["sandbox_violations"]
        assert sha(f)==seal["splits"][split]["sha256"] and d["planner_sha256"]==seal["sha256"]
        assert split_seeds(d["evaluation_result"])==splits[split]
        assert d["n_success"]==sum(e["outcome"]=="success" for e in finals(d["evaluation_result"]))
    ledger=js(run/"final/heldout_ledger.json")["entries"]
    assert sum(x["status"]=="completed" for x in ledger)==1
    for p in (queue/"episode_checkpoints").glob("**/*.result.json"):
        rec=js(p)
        ep=rec["result"]
        if ep["outcome"] in ("success","task_failure"):
            assert ep["diagnostics"]["sandbox"]=="landlock+seccomp"
            for u in ep["artifact_uris"]:
                assert u.startswith("work/") and (queue/u).is_file(),u
        totals["physical_episode_attempts"]+=1
    return dict(passed=True,id=root.name,pilot=cfg["pilot"],files_checked=count,
                mutations=len(first),exposures=dict(exposures),generated=len(generations),
                request_id=delivery["request_id"],cost_usd=delivery["cost_usd"],mounts=mounts,**totals)

if __name__=="__main__":
    assert __debug__
    ap=argparse.ArgumentParser()
    ap.add_argument("folders",nargs="+",type=Path)
    ap.add_argument("--out",type=Path)
    args=ap.parse_args()
    reports=[]
    for f in args.folders:
        report=audit(f)
        print(report,flush=True)
        reports.append(report)
    if args.out:args.out.write_text(json.dumps(reports,indent=2)+"\n")
