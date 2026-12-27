"""Series II. Prepare local visual evidence without choosing parents or judging the robot."""
from __future__ import annotations
import hashlib, json, os, re, subprocess, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from PIL import Image, ImageDraw, ImageFont
from gigaevo_robotics.coding_agents.limiter import AgentUnavailable
from gigaevo_robotics.contracts.evaluation import Outcome, Split
from gigaevo_robotics.contracts.feedback import AgentVisibleResult, FeedbackMode
from gigaevo_robotics.evaluation.artifacts import agent_source
from gigaevo_robotics.evaluation.video import decode_frames, find_ffmpeg
from .h3_prompt import prompt_guide, validate_prompt

HERE = Path(__file__).resolve().parent
SIDECAR = "VIDEO_PROMPT.txt"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
CONFIG = json.loads((HERE/"imagination.json").read_text())
ARM = CONFIG["arm"]
assert ARM in ("C","D","G") and CONFIG["first_reference"]
WRITES_PROMPT = ARM in ("C","D")
FIRST = CONFIG["first_reference"]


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
    """Called once after the coding sandbox has closed, before the child can be evaluated."""
    p=workspace/SIDECAR
    evidence=root/"imagination"
    binding=dict(mutation_id=record["mutation_id"], task_id=record["task_id"], program_sha256=record["child_sha256"],
                 parent_id=record["parent_id"], arm=CONFIG["arm"], recorded_at=utc(),
                 status="not_requested" if not WRITES_PROMPT else "missing_prompt")
    # Only read a regular file. GigaEvo's standard integrity check runs first.
    if WRITES_PROMPT and p.is_file() and not p.is_symlink():
        raw=p.read_bytes()
        if files:
            latest=max((workspace/path).stat().st_mtime_ns for path in files)
            binding.update(prompt_mtime_ns=p.stat().st_mtime_ns,code_mtime_ns=latest,
                           prompt_written_after_code=p.stat().st_mtime_ns>=latest)
        binding["raw_sha256"]=sha(raw)
        (evidence/"sol-original.txt").write_bytes(raw)
        try:
            prompt=validate_prompt(raw.decode("utf-8"), FIRST)
        except (ValueError, UnicodeError) as e:
            binding.update(status="invalid_prompt",reason=str(e)[:150])
        else:
            b=prompt.encode()
            (evidence/"prompt.txt").write_bytes(b)
            binding.update(status="valid" if binding.get("prompt_written_after_code",True)
                           else "prompt_precedes_last_code_edit",prompt_sha256=sha(b))
    if not WRITES_PROMPT and p.exists():
        binding["unrequested_sidecar_ignored"]=True
    record["sidecar"]=binding
    store(evidence/"binding.json",binding)
    event(root.parents[1],"program_sealed",**binding)


def parent_prompt(run, mid, psha, task):
    if mid is None:
        return None,"template_has_no_prompt"
    guard(isinstance(mid,str) and re.fullmatch("[0-9a-f]{32}",mid),"bad parent mutation id")
    base=run/"mutations"/mid/"imagination"
    if not (base/"binding.json").exists():
        return None,"missing_binding"
    binding=json.loads((base/"binding.json").read_text())
    guard((binding["program_sha256"],binding["mutation_id"],binding["task_id"],binding["arm"])==
          (psha,mid,task,ARM),"sidecar belongs to a different program")
    if binding["status"]!="valid":
        return None,binding["status"]
    prompt=base/"prompt.txt"
    guard(sha(prompt.read_bytes())==binding["prompt_sha256"],"prompt changed")
    return prompt,None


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


def page_images(video, alternative, meta, dest):
    """Common sampling, compositing and encoding. Both arms use exactly the same real tiles."""
    n,w,h=meta["frames"],meta["width"],meta["height"]
    ids=[round(i*(n-1)/23) for i in range(24)]
    guard(len(set(ids))==24 and ids[0]==0 and ids[-1]==n-1,"incomplete timeline")
    exe=find_ffmpeg()
    guard(exe,"no ffmpeg")
    videos=[video] if alternative is None else [video,alternative]
    arrays=[decode_frames(exe,p,ids,(w,h)) for p in videos]
    guard(all(list(a)==ids for a in arrays),"decoder missed a frame")
    for i in ids:
        guard(sha(arrays[0][i].tobytes())==meta["rgb_sha256"][i],"unexpected real pixels")
    # Integer scale factor in 1/32 units preserves the aspect ratio exactly.
    num=min(32, 704*32//w, 400*32//h)
    tw,th=w*num//32, h*num//32
    band=28
    ph=4*(th+band)
    guard(tw*h==th*w and ph<=2048 and ((2*tw+31)//32)*((ph+31)//32)<=2500,"invalid page canvas")
    dest.mkdir(exist_ok=False)
    font=ImageFont.truetype(FONT,17)
    pages=[]
    for j in range(6):
        page=Image.new("RGB",(tw*len(arrays),ph),"#122235")
        canvas=ImageDraw.Draw(page)
        rows=[]
        for r,i in enumerate(ids[4*j:4*j+4]):
            tick=meta["frame_ticks"][i]
            sim=tick/meta["sim_freq"]
            row={"frame":i,"tick":tick,"physical_s":sim,"pts_s":i/24,"tile_sha256":[]}
            y=r*(th+band)
            for col,frames in enumerate(arrays):
                x=col*tw
                label=("SIMULATION","GENERATED")[col]
                canvas.text((x+9,y+3),f"{label}    frame {i:03d}    {sim:.2f} s",font=font,fill=("#F1FAFF","#FFCF84")[col])
                tile=Image.fromarray(frames[i]).resize((tw,th),Image.Resampling.LANCZOS)
                page.paste(tile,(x,y+band))
                row["tile_sha256"].append(sha(tile.tobytes()))
            rows.append(row)
        path=dest/f"sequence_{j+1:02d}.png"
        page.save(path,compress_level=4)
        pages.append(dict(file=path.name,sha256=sha(path.read_bytes()),size=list(page.size),
                          left_sha256=sha(page.crop((0,0,tw,ph)).tobytes()),rows=rows))
    return pages


def generate(run, audit, prompt, picture, meta, held_seed=None):
    """One alternative per source, shared only on a repeat draw inside the very same run."""
    key_data=dict(program=audit["parent_sha256"], request=audit["request"], index=audit["index"],
                  rgb=sha("".join(meta["rgb_sha256"]).encode()),prompt=sha(prompt.read_bytes()),
                  config=CONFIG)
    if ARM=="G":
        # No outcome, motion, program or full-recording hash conditions a G demonstration.
        key_data=dict(rgb=audit["initial_rgb"],prompt=key_data["prompt"],config=CONFIG)
    key=sha(json.dumps(key_data,sort_keys=True).encode())
    seed=int(key[:15],16) if held_seed is None else held_seed
    if ARM=="G":
        fixed=run/"seed_video/h3-key.json"
        if not fixed.exists():store(fixed,dict(key=key,seed=seed))
        guard(json.loads(fixed.read_text())==dict(key=key,seed=seed),"different second G request")
    root=run/"imagined"/key
    audit.update(cache_key=key,seed=seed,seed_string=str(seed),seed_low32=seed & 0xFFFFFFFF,
                 prompt_sha256=key_data["prompt"])
    runtime=Path(os.environ["IMAG_H3_RUNTIME"]).resolve(strict=True)
    guard(runtime.is_dir(),"no H3 runtime")
    basecmd=[str(runtime/"videoenv/bin/python"),"-B","-u",str(HERE/"h3_generate.py"),
             "--runtime",str(runtime),"--source",str(picture),"--prompt",str(prompt),
             "--steps",str(CONFIG["steps"]),"--seed",str(seed)]
    if FIRST:
        basecmd.append("--first-reference")
    if CONFIG.get("reference_weight") is not None:
        basecmd.extend(["--reference-weight",str(CONFIG["reference_weight"])])
    root.mkdir(parents=True,exist_ok=True)
    if not (root/"source.json").exists():
        store(root/"source.json",key_data)
    guard(json.loads((root/"source.json").read_text())==key_data,"cache provenance mismatch")
    output=root/"result"
    env={k:v for k,v in os.environ.items() if k in {"PATH","LANG","LD_LIBRARY_PATH","CUDA_VISIBLE_DEVICES","TMPDIR","HOME"}}
    env.update(HF_HUB_OFFLINE="1",PYTHONNOUSERSITE="1",OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="4")
    if not output.exists():
        for attempt in ((1,) if ARM=="G" else (1,2)):
            work=root/("attempt_%d"%attempt)
            if work.exists():
                if (work/"generation.json").exists() and json.loads((work/"generation.json").read_text())["status"]=="ok":
                    work.rename(output)
                    audit.update(generation="recovered")
                    break
                continue
            event(run,"h3_start",mutation=audit["mutation_id"],key=key,seed=seed,attempt=attempt)
            t=time.monotonic()
            with (root/f"process_{attempt}.log").open("xb") as log:
                proc=subprocess.run([*basecmd,"--out",str(work)],env=env,cwd=root,
                                    stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
            elapsed=round(time.monotonic()-t,3)
            audit["h3_s"]+=elapsed
            event(run,"h3_end",mutation=audit["mutation_id"],key=key,attempt=attempt,seconds=elapsed,rc=proc.returncode)
            if proc.returncode==0:
                work.rename(output)
                audit.update(generation="new")
                break
            audit.setdefault("generator_errors",[]).append(dict(attempt=attempt,rc=proc.returncode,seconds=elapsed))
            # Never render a second candidate if a clip was already produced.
            if (work/"edited.mp4").exists():
                break
            if attempt==1 and ARM!="G":
                time.sleep(15)
        if not output.exists():
            raise AgentUnavailable("h3_infrastructure","generation unavailable; no completed alternative")
    else:
        audit.update(generation="same_run_reuse")
    rec=json.loads((output/"generation.json").read_text())
    out=output/"edited.mp4"
    guard(rec["status"]=="ok" and not rec["loras"] and rec["picture_rgb_equal"] and
          rec["condition_kinds"]==["image"] and rec["qwen_frame_ids"]==[0] and rec["qwen_video_count"]==0 and
          rec["source_frame_count"]==1 and rec["source_sha256"]==sha(picture.read_bytes()) and
          rec["dit_reference_shapes"]==[rec["picture_ref_latent"]] and "video_vae_input" not in rec and
          rec.get("reference_weight_requested")==CONFIG.get("reference_weight") and
          rec["reserve_vram_gib"]=={"encoder":4.0,"sampler":3.0} and
          rec["script_sha256"]==sha((HERE/"h3_generate.py").read_bytes()) and
          rec["prompt_parser_sha256"]==sha((HERE/"h3_prompt.py").read_bytes()) and
          rec["dit_calls_checked"]==CONFIG["steps"] and rec["dit_reference_seed"]==seed and
          rec["steps"]==CONFIG["steps"] and rec["first_reference"]==FIRST and rec["seed"]==seed and
          rec["prompt_sha256"]==key_data["prompt"] and rec["output_sha256"]==sha(out.read_bytes()) and
          rec["source"]["rgb_sha256"]==meta["rgb_sha256"][:1] and rec["source_frame_ids"]==[0] and
          rec["output"]["pts_verified"] and (rec["output"]["width"],rec["output"]["height"],
          rec["output"]["length"],rec["output"]["fps"])==(meta["width"],meta["height"],meta["frames"],24),
          "H3 temporal or provenance mismatch")
    audit.update(alternative=out.relative_to(run).as_posix(),output_sha256=rec["output_sha256"])
    return out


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
    if not meta.get("h3_eligible"):
        return "incomplete_recording"
    n=meta["frames"]
    ticks=meta["frame_ticks"]
    guard((meta["width"],meta["height"],meta["fps"])==(CONFIG["width"],CONFIG["height"],24) and
          sha(movie)==meta["video_sha256"] and len(meta["rgb_sha256"])==len(ticks)==n and n%17==5 and
          ticks[0]==0 and ticks[-1]*meta["control_freq"]==ep.steps*meta["sim_freq"] and
          all(b>a for a,b in zip(ticks,ticks[1:])),"recording checksum or timing mismatch")
    audit.update(source_sha256=sha(movie),physical_s=meta["physical_s"],frames=n,fps=meta["fps"])
    video=root/"source.mp4"
    video.write_bytes(movie)
    (root/"video.json").write_bytes(data)
    alternative=None
    reason="baseline"
    audit.update(initial_rgb=meta["rgb_sha256"][0],n_dev=len(view.requested),
                 parent_wins=round(view.success_rate*len(view.requested)))
    picture=picture_of(video,meta,root)
    audit.update(picture_sha256=sha(picture.read_bytes()))
    prompt=held_seed=None
    if WRITES_PROMPT:
        prompt,reason=parent_prompt(op.run_dir,parent_mid,audit["parent_sha256"],audit["task"])
        if prompt is not None and ARM=="D":
            from .revisions import propose
            prompt,held_seed=propose(op.run_dir,audit,prompt,completed,guard)
    elif not completed:
        guard(parent_mid is None and index==0 and n==124,"startup requires initial template scene 0")
        from .startup import start_prompt
        prompt=start_prompt(op,picture,audit,event,store,guard)
    if prompt is not None:
        alternative=generate(op.run_dir,audit,prompt,picture,meta,held_seed)
        reason="paired"
    pages=page_images(video,alternative,meta,dest)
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
               parent_mutation_id=pmid,parent_sha256=record["parent_snapshot_sha256"],h3_s=0.,
               started=utc(),status="pending",pages=[])
    event(run,"evidence_start",mutation=mid,parent=parent.id)
    t=time.monotonic()
    try:
        from .attempts_log import read_rows
        completed=[r for r in read_rows(run) if r.get("event") in ("evaluated","no_child")
                   and r.get("reason")!="never_ingested"]
        audit.update(step=len(completed)+1)
        chosen=first_failure(view)
        if ARM=="G" and not completed:
            # Always the first registered scene. No search for a suitable failure.
            guard(view is not None and pmid is None,"expected the universal template")
            chosen=(0,view.final_attempts()[view.requested[0]])
        audit["status"]=_media(op,view,chosen,pmid,audit,root,ctx/"sequence",completed)
        if ARM=="G" and not completed:
            guard(audit["status"]=="paired","missing initial display")
        if ARM=="D" and audit["status"]=="paired":
            from .revisions import message
            d_note=message(run,audit)
            audit["revision"]["visible_sha256"]=sha(d_note.encode())
    except BaseException as e:
        audit.update(status="infrastructure_error",error=type(e).__name__,detail=str(e)[:400])
        if not isinstance(e,Exception):
            raise
        raise AgentUnavailable("evidence_infrastructure",f"{type(e).__name__}: {e}") from e
    finally:
        audit.update(ended=utc(),duration_s=round(time.monotonic()-t,3))
        store(root/"evidence.json",audit)
        record["imagination"]={k:v for k,v in audit.items() if k!="pages"}
        record["imagination"]["page_sha256"]=[p["sha256"] for p in audit["pages"]]
        event(run,"evidence_end",**record["imagination"])
    note=""
    if audit["pages"]:
        note=("\nThe six sequence sheets show the same failed parent execution in chronological order, "
              "four rows per sheet. Labels give elapsed simulation time. Compare events across the sequence. ")
        if audit["status"]=="paired":
            note+=("The left column shows the actual execution in the simulator. The right column shows "
                   "a generated alternative intended to achieve the task in the same scene. Corresponding "
                   "rows represent the same elapsed time. Events can occur at different times. Compare the "
                   "executions and use any relevant differences to develop a more successful robot control "
                   "program. The generated sequence is a visual hypothesis. The simulator determines success.\n")
        else:
            note+="The images show the actual execution in the simulator.\n"
    if WRITES_PROMPT:
        note+=("\nAdditional output for this same session. Along with HYPOTHESIS.md, write VIDEO_PROMPT.txt "
               "in the working directory after your last code edit, describing your final version. "
               "This separate text file is explicitly permitted and excluded from the executable package. "
               "Keep the prompt separate from the Python code and HYPOTHESIS.md. "
               +prompt_guide(FIRST)+"\n")
    if ARM=="D" and audit["status"]=="paired":
        note+=d_note
    if ARM=="G" and audit["status"]=="paired":
        note=("\nThe six sheets are in chronological order. Left: the simulator execution. "
              "Right: an AI-generated video of one possible solution from the initial scene. "
              "The generated example is a visual hypothesis. Only the simulator determines success.\n")
    return note,[f"sequence/{p['file']}" for p in audit["pages"]]


def original_order(ctx,root):
    ordinary=tuple(sorted(p for p in ctx.rglob("*.png") if p.parent!=ctx/"sequence"))
    seq=tuple(sorted((ctx/"sequence").glob("*.png")))
    paths=ordinary+seq
    guard(all(p.resolve().is_relative_to(ctx.resolve()) and not p.is_symlink() for p in paths),"image path escape")
    audit=json.loads((root/"imagination/evidence.json").read_text())
    guard([sha(p.read_bytes()) for p in seq]==[p["sha256"] for p in audit["pages"]],"missing evidence page")
    return paths


def pack(ctx: Path,root: Path):
    """Only transport encoding differs. Keep the original PNGs, preserve all pixels and order."""
    t0=time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    rows=[]
    for i,src in enumerate(original_order(ctx,root)):
        out=ctx/"attachments"/f"{i:02d}.webp"
        out.parent.mkdir(exist_ok=True)
        guard(not out.exists() and out.resolve().is_relative_to(ctx.resolve()),"attachment already present")
        with Image.open(src) as orig:
            guard(orig.format=="PNG" and orig.mode in ("RGB","RGBA") and not getattr(orig,"is_animated",False),
                  "unexpected source mode")
            orig.save(out,"WEBP",lossless=True,quality=100,method=5,exact=True)
            with Image.open(out) as decoded:
                guard(decoded.format=="WEBP" and decoded.size==orig.size and
                      decoded.convert("RGBA").tobytes()==orig.convert("RGBA").tobytes(),"lossless roundtrip failed")
            rows.append(dict(order=i,png=src.relative_to(ctx).as_posix(),png_sha256=sha(src.read_bytes()),
                             png_bytes=src.stat().st_size,rgba_sha256=sha(orig.convert("RGBA").tobytes()),
                             size=list(orig.size),file=out.relative_to(ctx).as_posix(),
                             sha256=sha(out.read_bytes()),bytes=out.stat().st_size))
    store(root/"imagination/delivery.json",dict(images=rows,created=utc(),transport="lossless-webp",
        pack_s=time.clock_gettime(time.CLOCK_MONOTONIC_RAW)-t0))


def images(ctx: Path,root: Path):
    """Check the complete manifest on each opening, including provider retries."""
    rows=json.loads((root/"imagination/delivery.json").read_text())["images"]
    original=original_order(ctx,root)
    guard([p.relative_to(ctx).as_posix() for p in original]==[v["png"] for v in rows],"PNG order")
    guard([sha(p.read_bytes()) for p in original]==[v["png_sha256"] for v in rows],"PNG changed")
    attached=tuple(ctx/"attachments"/f"{i:02d}.webp" for i in range(len(rows)))
    guard([p.relative_to(ctx).as_posix() for p in attached]==[v["file"] for v in rows],"attachment order")
    guard(all(p.resolve().is_relative_to(ctx.resolve()) and not p.is_symlink() for p in attached),"image path escape")
    guard([sha(p.read_bytes()) for p in attached]==[v["sha256"] for v in rows],"transport bytes changed")
    return attached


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
