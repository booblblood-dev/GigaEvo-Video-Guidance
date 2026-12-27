"""Verify local rollout logs, match single-episode checkpoints and decode RGB streams.
No planner execution. Use with the ManiSkill Python in Linux. Accepts one completed
package or the entire transfer study. The export only contains public columns.
"""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import time

from run import HERE, ROOT, N, ORDER, TREE, PLAN, digest, js, once, verify

sys.path.insert(0,str(ROOT/"checks"))
import render_media as media
from render_sync import frame_schedule

def output_rows(rows):
    f = io.StringIO(newline="")
    writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return f.getvalue().encode("utf-8")


def process(work,cfg,tag):
    from gigaevo_robotics.contracts._base import canonical_sha256
    from gigaevo_robotics.contracts.evaluation import EvaluationRequest, EvaluationResult
    root = work/tag
    pkg = cfg["programs"][tag]
    request = EvaluationRequest.model_validate(js(root/"request.json"))
    result = EvaluationResult.model_validate(js(root/"result.json"))
    assert result.status=="completed" and request.split==result.split=="heldout"
    assert request.request_id==result.request_id
    assert request.task_id==result.task_id=="PullCubeTool"
    assert request.protocol_version==request.evaluator_version==cfg["protocol"]
    assert request.candidate_sha256==result.candidate_sha256==pkg["sha256"]
    assert request.simulator_config_sha256==pkg["simulator_config_sha256"]
    assert request.episodes==result.requested and [r.seed for r in request.episodes]==cfg["scenes"]
    assert len(result.episodes)==N and all(e.error_class is None for e in result.episodes)
    journal = [json.loads(x) for x in (work/"journal.jsonl").read_text().splitlines()]
    receipt, = [e for e in journal if e["event"]=="completed" and e["tag"]==tag]
    assert receipt["sha256"]==digest(root/"result.json") and receipt["request"]==request.request_id
    checkpoints={}
    files=list((root/"episode_checkpoints"/TREE).glob("*/*.result.json"))
    assert len(files)==N==len(list((root/"episode_checkpoints"/TREE).glob("*/*.started.json")))
    for path in files:
        assert path.name=="attempt_0.result.json"
        q=js(path)
        key=q["episode"]["seed"]
        assert key not in checkpoints
        start=js(path.with_name("attempt_0.started.json"))
        for e in (start,q):
            assert e["sha256"]==canonical_sha256({k:v for k,v in e.items() if k!="sha256"})
            assert e["schema"]=="episode-checkpoint/1" and e["attempt"]==0
            assert e["source_request_id"]==result.request_id and e["episode"]==q["episode"]
            assert e["candidate_sha256"]==pkg["sha256"] and e["simulator_config_sha256"]==pkg["simulator_config_sha256"]
        assert start["identity"]==q["identity"]
        checkpoints[key]=q
    clips=set(root.glob("work/*/*/video.json"))
    assert len(clips)==N
    t0=time.monotonic()
    rows=[]
    for ix,ep in enumerate(result.episodes):
        scene=ep.episode.seed
        check=checkpoints[scene]
        obj=ep.model_dump(mode="json")
        assert check["result"]==obj
        d=ep.diagnostics
        assert ep.attempt==0 and ep.outcome in ("success","task_failure") and ep.error_class is None
        win=ep.outcome=="success"
        assert win==(d["audit_cube_base_xy_m"] < 0.6)
        assert d["sandbox"]=="landlock+seccomp" and d["audit_hz"]==100
        assert not any(e in d for e in ("render_sync_error","audit_error"))
        assert d["audit_samples"]==ep.steps*5==d["render_sync_ticks"]
        assert (ep.steps==100 or win) and 1<=ep.steps<=100
        relative,=[s for s in ep.artifact_uris if s.endswith("/video.json")]
        meta=root/relative
        assert meta in clips and meta.resolve().is_relative_to(root)
        clips.remove(meta)
        raw=js(meta)
        assert raw["frames"]==d["render_sync_frames"] and bool(raw["full_failure"]) == (not win)
        ticks=[t for t in frame_schedule(100,20,100) if t<=5*ep.steps]
        if ticks[-1]<5*ep.steps: ticks.append(5*ep.steps)
        assert raw["frame_ticks"]==ticks and raw["physical_s"]==ep.steps/20
        assert (raw["width"],raw["height"],raw["sim_freq"],raw["control_freq"],raw["fps"])==(960,544,100,20,24)
        verified=media.verify(meta)
        assert all(verified[k] for k in ("physical_ticks_verified","pts_verified","rgb_verified"))
        r=dict(id=tag,search_seed=pkg["seed"],arm=tag[-1],selected_step=pkg["step"],scene=scene,
            outcome=ep.outcome.value,success=int(win),steps=ep.steps,sim_s=ep.steps/20,
            attempt=ep.attempt,sandbox=d["sandbox"],candidate_sha256=pkg["sha256"],request_id=request.request_id,
            checkpoint_sha256=check["sha256"],initial_rgb=raw["rgb_sha256"][0],
            video_sha256=verified["video_sha256"],frames=verified["frames"],rgb_verified=1,pts_verified=1,ticks_verified=1)
        for k in sorted(d):
            if k.startswith("audit_"):
                r[k]=d[k]
        rows.append(r)
        if (ix+1)%25==0:
            print(tag,ix+1,"verified",round(time.monotonic()-t0,1),"s",flush=True)
    assert not clips and len({r["scene"] for r in rows})==N and len({r["initial_rgb"] for r in rows})==N
    order={s:i for i,s in enumerate(cfg["scenes"])}
    rows.sort(key=lambda r:order[r["scene"]])
    path=work/tag/"verified.csv"
    blob=output_rows(rows)
    once(path,blob)
    summary=dict(id=tag,request_id=request.request_id,request_sha256=digest(root/"request.json"),
        result_sha256=receipt["sha256"],elapsed_s=receipt["elapsed_s"],checkpoints=N,
        verified_videos=len(rows),verified_frames=sum(r["frames"] for r in rows),
        verified_table_sha256=hashlib.sha256(blob).hexdigest(),
        outcomes=dict(sorted(Counter(r["outcome"] for r in rows).items())))
    once(root/"verified.json",summary)
    return summary


def export(work,cfg,dest):
    seal=js(work/"done.json")
    assert seal["protocol"]==digest(PLAN)
    package_results={}
    data=[]
    for tag in ORDER:
        report=js(work/tag/"verified.json")
        assert report["result_sha256"]==seal["results"][tag]==digest(work/tag/"result.json")
        assert report["verified_table_sha256"]==digest(work/tag/"verified.csv")
        with (work/tag/"verified.csv").open(newline="",encoding="utf-8") as f:
            part=list(csv.DictReader(f))
        assert [int(r["scene"]) for r in part]==cfg["scenes"] and {r["id"] for r in part}=={tag}
        assert report["id"]==tag
        package_results[tag]=report
        data.extend(part)
    assert len(data)==N*6
    for scene in cfg["scenes"]:
        g=[r for r in data if int(r["scene"])==scene]
        assert len(g)==6 and len({r["initial_rgb"] for r in g})==1
        assert len({r["audit_cube_base_initial_xy_m"] for r in g})==1
    assert len({r["initial_rgb"] for r in data})==N
    dest.mkdir(exist_ok=True,parents=True)
    once(dest/"episodes.csv",output_rows(data))
    once(dest/"journal.jsonl",(work/"journal.jsonl").read_bytes())
    proof=dict(protocol_sha256=digest(PLAN),episodes_sha256=digest(dest/"episodes.csv"),
        journal_sha256=digest(dest/"journal.jsonl"),programs=package_results,
        same_initial_rgb_all_six=N,distinct_initial_rgb=N,
        episodes=len(data),videos=len(data),decoded_frames=sum(int(r["frames"]) for r in data),
        all_fair_sandboxes=True,all_ticks_checked=True,all_pixels_checked=True,
        activation_calls_to_models=0,extra_fal_cost_usd=0)
    once(dest/"audit.json",proof)
    print("Transfer verified",proof["episodes"],"episodes,",proof["decoded_frames"],"decoded frames.")


if __name__=="__main__":
    if not __debug__: raise RuntimeError("Enable assertions")
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path,required=True,help="Local directory produced by run.py")
    cli.add_argument("--tag",choices=list(ORDER),help="Only verify one completed package")
    cli.add_argument("--export-only",action="store_true",help="Collect all previously verified tables")
    cli.add_argument("--dest",type=Path,default=HERE/"data")
    a=cli.parse_args()
    work=a.out.resolve()
    cfg=verify()
    assert digest(work/"protocol.json")==digest(PLAN)
    sys.path[:0]=[str(work/"repo/src"),str(work/"repo/third_party/gigaevo-core")]
    if a.tag:
        assert not a.export_only
        process(work,cfg,a.tag)
    else:
        if not a.export_only:
            for tag in ORDER: process(work,cfg,tag)
        export(work,cfg,a.dest)
