"""Series III. Prepare local visual evidence without choosing parents or judging the robot."""
from __future__ import annotations
import hashlib, json, time
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from gigaevo_robotics.coding_agents.limiter import AgentUnavailable
from gigaevo_robotics.contracts.evaluation import Outcome, Split
from gigaevo_robotics.contracts.feedback import AgentVisibleResult, FeedbackMode
from gigaevo_robotics.evaluation.artifacts import agent_source
from gigaevo_robotics.evaluation.video import decode_frames, find_ffmpeg

HERE = Path(__file__).resolve().parent
SIDECAR = "VIDEO_PROMPT.txt"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
CONFIG = json.loads((HERE/"imagination.json").read_text())
ARM = CONFIG["arm"]
assert ARM in ("A","K")


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def store(p: Path, x: dict):
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_name("."+p.name+".partial")
    tmp.write_text(json.dumps(x, indent=2, sort_keys=True, ensure_ascii=False)+"\n")
    tmp.replace(p)


def event(run: Path, name: str, **kw):
    row={"utc":utc(), "ts":time.time(), "mono":time.monotonic(),
         "raw":time.clock_gettime(time.CLOCK_MONOTONIC_RAW), "event":name, **kw}
    with (run/"study_events.jsonl").open("a") as log:
        log.write(json.dumps(row, sort_keys=True)+"\n")


def guard(check, reason):
    if not check:
        raise AgentUnavailable("study_integrity", reason)


def bind_prompt(root, record, workspace, files=None):
    """Neither arm places any prompt or strategy in the executable package."""
    binding=dict(mutation_id=record["mutation_id"], task_id=record["task_id"],
                 program_sha256=record["child_sha256"],parent_id=record["parent_id"],
                 arm=ARM,recorded_at=utc(),status="not_requested")
    record["sidecar"]=binding
    store(root/"imagination/binding.json",binding)
    event(root.parents[1],"program_sealed",**binding)


def first_failure(view):
    """The first officially unsuccessful development attempt, including an unusable failure."""
    if view is None:
        return None
    guard(isinstance(view,AgentVisibleResult) and view.feedback_mode is FeedbackMode.STRICT and
          view.split is Split.DEVELOPMENT and view.selectable,"only the strict development view may enter evidence")
    finals=view.final_attempts()
    for i,spec in enumerate(view.requested):
        ep=finals[spec]
        if ep.outcome is not Outcome.SUCCESS:
            return i,ep
    return None


def page_images(video, meta, dest):
    """Common sampling, compositing and encoding. Both arms use exactly the same real tiles."""
    n,w,h=meta["frames"],meta["width"],meta["height"]
    ids=[round(i*(n-1)/23) for i in range(24)]
    guard(len(set(ids))==24 and ids[0]==0 and ids[-1]==n-1,"incomplete timeline")
    exe=find_ffmpeg()
    guard(exe,"no ffmpeg")
    frames=decode_frames(exe,video,ids,(w,h))
    guard(list(frames)==ids,"decoder missed a frame")
    for i in ids:
        guard(sha(frames[i].tobytes())==meta["rgb_sha256"][i],"unexpected real pixels")
    # Integer scale factor in 1/32 units preserves the aspect ratio exactly.
    num=min(32, 704*32//w, 400*32//h)
    tw,th=w*num//32, h*num//32
    band=28
    ph=4*(th+band)
    guard(tw*h==th*w and ph<=2048 and ((tw+31)//32)*((ph+31)//32)<=2500,"invalid page canvas")
    dest.mkdir(exist_ok=False)
    font=ImageFont.truetype(FONT,17)
    pages=[]
    for j in range(6):
        page=Image.new("RGB",(tw,ph),"#122235")
        canvas=ImageDraw.Draw(page)
        rows=[]
        for r,i in enumerate(ids[4*j:4*j+4]):
            tick=meta["frame_ticks"][i]
            sim=tick/meta["sim_freq"]
            row={"frame":i,"tick":tick,"physical_s":sim,"pts_s":i/24,"tile_sha256":[]}
            y=r*(th+band)
            canvas.text((9,y+3),f"SIMULATION    frame {i:03d}    {sim:.2f} s",font=font,fill="#F1FAFF")
            tile=Image.fromarray(frames[i]).resize((tw,th),Image.Resampling.LANCZOS)
            page.paste(tile,(0,y+band))
            row["tile_sha256"].append(sha(tile.tobytes()))
            rows.append(row)
        path=dest/f"sequence_{j+1:02d}.png"
        page.save(path,compress_level=4)
        pages.append(dict(file=path.name,sha256=sha(path.read_bytes()),size=list(page.size),
                          left_sha256=sha(page.crop((0,0,tw,ph)).tobytes()),rows=rows))
    return pages


def picture_of(video,meta,folder):
    w,h=meta["width"],meta["height"]
    frame=decode_frames(find_ffmpeg(),video,[0],(w,h))[0]
    guard(sha(frame.tobytes())==meta["rgb_sha256"][0],"changed initial frame")
    path=folder/"frame.png"
    Image.fromarray(frame).save(path,compress_level=4)
    return path


def _media(op, view, chosen, parent_mid, audit, root, dest, completed):
    if chosen is None:
        return "no_failure" if view is not None else "no_measurement"
    index,ep=chosen
    guard(view.candidate_sha256==audit["parent_sha256"],"evaluation belongs to another package")
    guard(tuple(view.requested)==tuple(op.task.seed_protocol.development),"development order mismatch")
    audit.update(index=index,request=view.request_id,steps=ep.steps,outcome=ep.outcome.value)
    if ep.outcome is not Outcome.TASK_FAILURE:
        return "first_failure_without_complete_execution"
    source=agent_source(op.artifact_source,view)
    def get(name):
        uri=next((u for u in ep.artifact_uris if u.rsplit("/",1)[-1]==name),None)
        return source.read(uri) if source and uri else None
    movie,data=get("rollout.mp4"),get("video.json")
    if not movie or not data:
        return "missing_recording"
    meta=json.loads(data)
    if not meta.get("full_failure"):
        return "incomplete_recording"
    n=meta["frames"]
    ticks=meta["frame_ticks"]
    guard((meta["width"],meta["height"],meta["fps"])==(CONFIG["width"],CONFIG["height"],24) and
          sha(movie)==meta["video_sha256"] and len(meta["rgb_sha256"])==len(ticks)==n==120 and
          ticks[-1]*meta["control_freq"]==ep.steps*meta["sim_freq"] and
          ticks==[round(i*5*meta["sim_freq"]/(n-1)) for i in range(n)],
          "recording checksum or timing mismatch")
    audit.update(source_sha256=sha(movie),physical_s=meta["physical_s"],frames=n,fps=meta["fps"])
    video=root/"source.mp4"
    video.write_bytes(movie)
    (root/"video.json").write_bytes(data)
    reason="baseline"
    audit.update(initial_rgb=meta["rgb_sha256"][0],n_dev=len(view.requested),
                 parent_wins=round(view.success_rate*len(view.requested)))
    picture=picture_of(video,meta,root)
    audit.update(picture_sha256=sha(picture.read_bytes()))
    if ARM=="K" and not completed:
        guard(parent_mid is None and index==0,"startup requires initial template scene 0")
        from .startup import start_prompt
        from .kling import request_clip, sheets
        prompt=start_prompt(op,picture,audit,event,store,guard)
        clip=request_clip(op.run_dir,audit,picture,prompt)
        sheets(clip,picture,dest.parent/"demo",audit)
        reason="paired"
    pages=page_images(video,meta,dest)
    audit["pages"]=pages
    return reason


def evidence(op,ctx,parent,view,record):
    """Generate before acquiring the Sol slot. The ordinary context guard still runs afterwards."""
    run=op.run_dir
    mid=record["mutation_id"]
    root=run/"mutations"/mid/"imagination"
    root.mkdir(parents=True,exist_ok=False)
    # The launcher has an asynchronous coordinator. Require verification of the
    # actual resolved configuration, including its registry, before any CLI starts.
    admission=Path(run).resolve().parents[2]/"runtime-admission.json"
    limit=time.monotonic()+300
    while not admission.is_file() and time.monotonic()<limit:
        time.sleep(0.5)
    guard(admission.is_file(),"unverified runtime profile")
    checked=json.loads(admission.read_text())
    guard(checked["run"]==run.name and checked["ok"] and
          checked["config_sha256"]==sha((run/".hydra/config.yaml").read_bytes()),
          "runtime drift")
    pmid=parent.get_metadata("mutation_id")
    guard(op.feedback.strict and op._images() and op.interactive and op.config.model=="gpt-6.1-sol"
          and op.config.effort=="medium" and op.config.confinement=="linux-docker","unsafe or unexpected profile")
    audit=dict(arm=CONFIG["arm"],task=op.task.task_id,mutation_id=mid,parent_id=parent.id,
               parent_mutation_id=pmid,parent_sha256=record["parent_snapshot_sha256"],fal_s=0.,
               started=utc(),status="pending",pages=[])
    event(run,"evidence_start",mutation=mid,parent=parent.id)
    t=time.monotonic()
    try:
        from .attempts_log import read_rows
        completed=[r for r in read_rows(run) if r.get("event") in ("evaluated","no_child")
                   and r.get("reason")!="never_ingested"]
        audit.update(step=len(completed)+1)
        chosen=first_failure(view)
        if ARM=="K" and not completed:
            # Always the first registered scene. No search for a suitable failure.
            guard(view is not None and pmid is None,"expected the universal template")
            chosen=(0,view.final_attempts()[view.requested[0]])
        audit["status"]=_media(op,view,chosen,pmid,audit,root,ctx/"sequence",completed)
        if ARM=="K" and not completed:
            guard(audit["status"]=="paired","missing initial display")
    except BaseException as e:
        audit.update(status="infrastructure_error",error=type(e).__name__,detail=str(e)[:400])
        if not isinstance(e,Exception):
            raise
        raise AgentUnavailable("evidence_infrastructure",f"{type(e).__name__}: {e}") from e
    finally:
        audit.update(ended=utc(),duration_s=round(time.monotonic()-t,3))
        store(root/"evidence.json",audit)
        record["imagination"]={k:v for k,v in audit.items() if k not in ("pages","demo_pages")}
        record["imagination"]["page_sha256"]=[p["sha256"] for p in audit["pages"]]
        event(run,"evidence_end",**record["imagination"])
    note=""
    if audit["pages"]:
        note=("\nThe six sequence sheets show the same failed parent execution in chronological order, "
              "four rows per sheet. Labels give elapsed simulation time. Compare events across the sequence. ")
        note+="The images show the actual execution in the simulator.\n"
    return note,[f"sequence/{p['file']}" for p in audit["pages"]]


def original_order(ctx,root):
    ordinary=tuple(sorted(p for p in ctx.rglob("*.png") if p.parent not in (ctx/"sequence",ctx/"demo")))
    seq=tuple(sorted((ctx/"sequence").glob("*.png")))
    paths=ordinary+seq
    guard(all(p.resolve().is_relative_to(ctx.resolve()) and not p.is_symlink() for p in paths),"image path escape")
    audit=json.loads((root/"imagination/evidence.json").read_text())
    guard([sha(p.read_bytes()) for p in seq]==[p["sha256"] for p in audit["pages"]],"missing evidence page")
    return paths


def _demo_paths(ctx,root):
    audit=json.loads((root/"imagination/evidence.json").read_text())
    if audit["status"]!="paired":
        guard(not (ctx/"demo").exists(),"unexpected video in control mutation")
        return ()
    demo=ctx/"demo"
    pages=tuple(sorted(p for p in demo.glob("*.png") if p.name!="frame.png"))
    frame=demo/"frame.png"
    guard(ARM=="K" and audit["step"]==1 and len(pages)==6
          and sha(frame.read_bytes())==audit["picture_sha256"]
          and [sha(p.read_bytes()) for p in pages]==[p["sha256"] for p in audit["demo_pages"]],
          "mismatched demo")
    return (frame,*pages)


def _encode(ctx, paths, folder, dest, demo=False):
    t0=time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    rows=[]
    for i,src in enumerate(paths):
        path=src if demo and i==0 else folder/f"{i:02d}.webp"
        folder.mkdir(exist_ok=True)
        guard(path.resolve().is_relative_to(ctx.resolve()) and not path.is_symlink(),
              "invalid attachment path")
        with Image.open(src) as orig:
            guard(orig.format=="PNG" and orig.mode in ("RGB","RGBA") and not getattr(orig,"is_animated",False),
                  "unexpected source mode")
            if path!=src:
                guard(not path.exists(),"attachment already present")
                orig.save(path,"WEBP",lossless=True,quality=100,method=5,exact=True)
                with Image.open(path) as decoded:
                    guard(decoded.format=="WEBP" and decoded.size==orig.size and
                          decoded.convert("RGBA").tobytes()==orig.convert("RGBA").tobytes(),
                          "lossless roundtrip failed")
            rows.append(dict(order=i,png=src.relative_to(ctx).as_posix(),png_sha256=sha(src.read_bytes()),
                             png_bytes=src.stat().st_size,rgba_sha256=sha(orig.convert("RGBA").tobytes()),
                             size=list(orig.size),file=path.relative_to(ctx).as_posix(),
                             sha256=sha(path.read_bytes()),bytes=path.stat().st_size))
    store(dest,dict(images=rows,created=utc(),transport="png-and-lossless-webp" if demo else "lossless-webp",
                    pack_s=time.clock_gettime(time.CLOCK_MONOTONIC_RAW)-t0))


def pack(ctx: Path,root: Path):
    demo=_demo_paths(ctx,root)
    base=root/"imagination"
    _encode(ctx, original_order(ctx,root),ctx/"attachments",
            base/("baseline_delivery.json" if demo else "delivery.json"))
    if demo:
        _encode(ctx,demo,ctx/"demo",base/"delivery.json",True)


def _checked(ctx, manifest, originals):
    rows=json.loads(manifest.read_text())["images"]
    guard([p.relative_to(ctx).as_posix() for p in originals]==[v["png"] for v in rows],"PNG order")
    guard([sha(p.read_bytes()) for p in originals]==[v["png_sha256"] for v in rows],"PNG changed")
    attached=tuple(ctx/v["file"] for v in rows)
    guard(all(p.resolve().is_relative_to(ctx.resolve()) and not p.is_symlink() for p in attached),
          "image path escape")
    guard([sha(p.read_bytes()) for p in attached]==[v["sha256"] for v in rows],"transport bytes changed")
    return attached


def images(ctx: Path,root: Path):
    demo=_demo_paths(ctx,root)
    base=root/"imagination"
    if demo:
        _checked(ctx,base/"baseline_delivery.json",original_order(ctx,root))
    return _checked(ctx,base/"delivery.json",demo or original_order(ctx,root))


def pending_disconnect(root: Path):
    """Distinguish a proven unresolved provider interruption from an ordinary task timeout."""
    logs=sorted((root/"agent").glob("*.stdout"),key=lambda p:p.stat().st_mtime_ns)
    if not logs:return False
    interrupted=False
    for line in logs[-1].read_text(errors="replace").splitlines():
        try: d=json.loads(line)
        except ValueError: continue
        if not isinstance(d,dict):continue
        item=d.get("item") or {}
        if d.get("type")=="error" or item.get("type")=="error":
            msg=str(d.get("message",item.get("message",""))).lower()
            if "stream disconnected before completion" in msg or "error sending request" in msg:
                interrupted=True
        elif d.get("type") in ("item.started","item.completed","turn.completed"):
            interrupted=False
    return interrupted
