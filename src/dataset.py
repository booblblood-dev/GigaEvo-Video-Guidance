"""Build the post-seal, fresh two-arm research dataset. No benchmark or model invocations.
Run with standard Python 3.11+ and Pillow. JSON is authoritative for structured values.
"""
from pathlib import Path
import argparse,collections,csv,datetime,gzip,hashlib,io,json,math,os,re,sqlite3,sys,statistics
from collect import js,rows,read_one,records,elapsed,stamp
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/"checks"))
from audit import audit
from PIL import Image

def sha(path):
    if not path.is_file():return None
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def load(path):return js(path) if path.is_file() else {}
def read(path):return path.read_text(encoding="utf-8") if path.is_file() else None
def cast(v):
    return json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(",",":")) if isinstance(v,(dict,tuple,list)) else v
def utc(t):return datetime.datetime.fromtimestamp(stamp(t),datetime.timezone.utc).isoformat() if t is not None else None
def stats(v):
    v=[x for x in v if x is not None]
    return (len(v),min(v),statistics.mean(v),max(v)) if v else (0,None,None,None)
def duration(a,b):
    if "raw" in a and "raw" in b:return b["raw"]-a["raw"]
    return stamp(b["ts"])-stamp(a["ts"])
def histogram(entries,key):
    return dict(collections.Counter(e.get(key) for e in entries if e.get(key)!=None))
def relative(root,p):return p.relative_to(root).as_posix()
def unique(rows,cols):
    assert len(rows)==len({tuple(r[c] for c in cols) for r in rows}),cols

def enrich(root,ordinal):
    root=root.resolve()
    run=root/"run"
    queue=root/"queue"
    cfg=js(root/"settings.json")
    check=audit(root)
    series="test" if cfg["pilot"] else "AK"
    data=read_one(root)
    search,=data["searches"]
    base=dict(id=root.name,task=cfg["task"],arm=cfg["arm"],seed=cfg["seed"],pilot=cfg["pilot"])
    def add(name,**values):
        assert not (set(base)&set(values)),(name,list(set(base)&set(values)))
        data[name].append({**base,**values})
    timeline=rows(root/"progress.jsonl")
    start=timeline[0]
    journal=rows(run/"study_events.jsonl")
    log=rows(run/"mutation_attempts.jsonl")
    manifest=js(run/"final/manifest.json")
    seal=js(root/"final-sealed.json")
    prof=js(root/"profile_audit.json")
    settings=js(root/"resolved.json")
    add("audit",report=check,delivery=js(root/"search-sealed.json")["delivery"])
    folder="pilot" if cfg["pilot"] else "runs"
    prefix=f"{HERE.name}/{folder}/{root.name}"
    search.update(ordinal=ordinal,root_path=prefix,run=seal["run"],start_utc=start["utc"],
        search_close_utc=next(x["utc"] for x in reversed(timeline) if x["phase"]=="closed"),
        finish_utc=timeline[-1]["utc"],inventory_sha256=sha(root/"SHA256SUMS"),
        template_sha256=prof["seed_package_sha256"],task_digest=prof["task_sha256"],
        config_sha256=settings["config_sha256"],manifest_sha256=seal["manifest_sha256"],
        selected_sha256=seal["sha256"],restore_count=len(rows(root/"recoveries.jsonl")),
        session_usage_complete=search["missing_usage"]==0 and not search.get("incomplete_sessions"))
    add("settings",resolved=settings["resolved"],splits=settings["splits"],cfg=cfg,
        evaluator=manifest.get("evaluator_version"),runner=manifest.get("mirror_commit"),
        profile_sha256=prof["profile_sha256"],pool_sha256=prof["pool_sha256"],
        sources_sha256=sha(root/"changes.patch"),registration_sha256=None if cfg["pilot"] else sha(root.parents[1]/"data/preregistration.json"),
        registration_ready=sha(root/"ready.sha256"),core=prof["gigaevo_core"],
        environment_sha256=sha(root.parents[1]/"configs/environment.json"),image=read(root.parents[1]/"configs/image.lock").strip())
    programs={p["program"]:p for p in data["programs"]}
    attempts={a["mutation"]:a for a in data["attempts"]}
    interruptions={a["mutation"]:a for a in data.get("interruptions",[])}
    mids={**attempts,**interruptions}
    def step(mid):return mids[mid]["step"] if mid in mids else None
    for p in programs.values():
        p["py_files"]=len(list((root/p["path"]).rglob("*.py")))
        p["py_lines"]=sum(len(read(f).splitlines()) for f in (root/p["path"]).rglob("*.py"))
        p["py_bytes"]=sum(f.stat().st_size for f in (root/p["path"]).rglob("*.py"))
        p["source_path"]=prefix+"/"+p["path"]
    # Preserve the physical checkpoint rows and logical evaluator returns separately.
    checkpoints={(e["request"],e["scene"],e["attempt"]):e for e in data["episodes"] if e["stage"]!="calibration"}
    cp_by_artifact={e["video"]:e for e in data["episodes"] if e["video"] and e["stage"]!="calibration"}
    for episode in data["episodes"]:
        ep=js(root/episode["checkpoint_path"])
        actual=ep["result"]
        episode["physical_uid"]=episode["checkpoint_path"]
        episode["artifacts"]=actual["artifact_uris"]
        episode["episode_spec"]=actual["episode"]
        episode["video_file"]=prefix+"/"+episode["video"] if episode["video"] else None
        for k,v in actual.get("diagnostics",{}).items():
            if k not in episode:episode[k]=v
        if episode["video"]:
            file=root/episode["video"]
            meta=js(file.with_name("video.json"))
            episode["meta_path"]=relative(root,file.with_name("video.json"))
            for k in ("full_failure","sim_freq","control_freq","width","height","frame_ticks","render_mode","codec"):
                episode[k]=meta.get(k)
            episode["last_rgb"]=(meta.get("rgb_sha256") or [None])[-1]
    result_by_request={}
    for evaluation in data["evaluations"]:
        rid=evaluation["request"]
        f=queue/"results"/(rid+".json")
        d=js(f)
        result_by_request[rid]=d
        evaluation.update(result_path=relative(root,f),result_sha256=sha(f),
                          reason=d.get("reason"),snapshot_id=d.get("snapshot_id"),scene_specs=d["requested"])
        final=records(d["episodes"])
        for n,e in enumerate(d["episodes"],1):
            scene=e["episode"]["seed"]
            file=next(("queue/"+p for p in e["artifact_uris"] if p.endswith("/rollout.mp4")),None)
            origin=checkpoints.get((rid,scene,e["attempt"])) or cp_by_artifact.get(file)
            add("returned_episodes",request=rid,step=evaluation["step"],mutation=evaluation["mutation"],
                stage=evaluation["stage"],program=evaluation["program"],candidate=d["candidate_sha256"],
                ordinal_in_reply=n,scene=scene,attempt=e["attempt"],official_for_scene=final[scene] is e,
                outcome=e["outcome"],success=e["outcome"]=="success",error=e.get("error_class"),steps=e["steps"],
                sim_seconds=e.get("sim_seconds"),wall_s=e.get("wall_seconds"),diagnostics=e.get("diagnostics"),
                artifacts=e["artifact_uris"],video=file,origin_request=origin["request"] if origin else None,
                checkpoint_path=origin["checkpoint_path"] if origin else None,
                reused_from_other_request=(origin["request"]!=rid) if origin else None)
    for split in ("validation","heldout"):
        path,=list((run/"final"/split).glob("*.json"))
        f=js(path)
        assert f["planner_sha256"]==seal["sha256"] and f["valid"]
        add("final_checks",split=split,program=seal["chosen"],package_sha256=seal["sha256"],
            manifest_sha256=manifest["manifest_sha256"],frozen_at=manifest.get("frozen_at"),
            selection=manifest["selection"],request=f["request_id"],status=f["status"],flagged=f.get("flagged"),
            protocol=f.get("protocol"),evaluated_at=f.get("evaluated_at"),evaluator_version=f.get("evaluator_version"),
            sandbox_required=f.get("sandbox_required"),sandbox_violations=f.get("sandbox_violations"),
            seed_protocol=f.get("seed_protocol_version"),n=f["n_episodes"],wins=f["n_success"],rate=f["success_rate"],
            result_path=relative(root,path),result_sha256=sha(path))
    for j,e in enumerate(js(run/"final/heldout_ledger.json")["entries"],1):
        add("heldout_admission",entry=j,status=e.get("status"),details=e)
    # Use separate chronology for wall time, process time, machine samples and publications.
    for source,events in (("lifecycle",timeline),("experiment",journal),("archive",rows(run/"archive_events.jsonl"))):
        for j,e in enumerate(events,1):
            mid=e.get("mutation",e.get("mutation_id"))
            pid=e.get("program",e.get("program_id"))
            add("events",stream=source,ordinal=j,event=e.get("event",e.get("phase")),utc=e.get("utc") or utc(e["ts"]),
                timestamp=stamp(e["ts"]),mono=e.get("mono"),raw=e.get("raw"),wall_from_start_s=stamp(e["ts"])-stamp(start["ts"]),
                step=(step(mid) if mid else programs.get(pid,{}).get("step")),mutation=mid,program=pid,request=e.get("request"),
                status=e.get("status"),details=e)
    for j,e in enumerate(log,1):
        add("mutation_ledger",ordinal=j,event=e["event"],step=step(e["mutation_id"]),mutation=e["mutation_id"],
            utc=utc(e["ts"]),parent=e.get("parent_id"),program=e.get("program_id"),reason=e.get("reason"),
            agent_status=e.get("agent_status"),metrics=e.get("metrics"),changed_files=e.get("changed_files"),
            hypothesis=e.get("hypothesis"),raw_entry=e)
    for j,e in enumerate(rows(root/"recoveries.jsonl"),1):
        add("recoveries",ordinal=j,utc=utc(e["ts"]),details=e)
    system=rows(root/"monitor.jsonl")
    for j,v in enumerate(system,1):add("resources",sample=j,**v)
    energy=0.
    cover=0.
    for a,b in zip(system,system[1:]):
        seconds=duration(a,b)
        if 0<seconds<=30 and a.get("power_w") is not None and b.get("power_w") is not None:
            energy+=(a["power_w"]+b["power_w"])*.5*seconds/3600
            cover+=seconds
    search.update(board_wh_estimate=energy if cover else None,board_measured_seconds=cover,
        monitor_samples=len(system),longest_sample_gap_s=max((duration(a,b) for a,b in zip(system,system[1:])),default=None))
    for k in ("power_w","gpu_pct","temp_c","cpu_pct","vram_mib","wsl_available_gib","wsl_swap_used_gib",
              "wsl_free_gib","win_available_gib","win_free_gib"):
        n,lo,mean,hi=stats([r.get(k) for r in system])
        add("resource_summary",measurement=k,samples=n,minimum=lo,sample_mean=mean,maximum=hi)
    # Start/end pairing uses one search and one logical role at a time.
    opening=collections.defaultdict(list)
    for e in journal:
        event=e["event"]
        if event not in ("fal_start","fal_end","strategy_start","strategy_sealed","writer_start","writer_end","session_slot","session_end",
                        "evaluation_start","evaluation_end","evidence_start","evidence_end"):continue
        family=event.split("_")[0]
        mid=e.get("mutation") or e.get("mutation_id")
        key=(family,mid,e.get("request") if family=="evaluation" else None)
        if event.endswith(("_start","_slot")):opening[key].append(e);continue
        if not opening[key]:continue
        a=opening[key].pop(0)
        pid=e.get("program")
        j=step(mid) if mid else programs.get(pid,{}).get("step")
        role=family if family!="evaluation" else e["kind"]
        usage=e.get("usage") or {}
        total=sum(usage.get(k) or 0 for k in ("input_uncached","cache_read","output")) if usage.get("output") is not None else None
        add("intervals",role=role,step=j,mutation=mid,program=pid,attempt=e.get("attempt"),
            request=e.get("request"),status=e.get("status"),return_code=e.get("rc"),key=e.get("key"),
            start_utc=a["utc"],end_utc=e["utc"],start_ts=a["ts"],end_ts=e["ts"],
            wall_s=stamp(e["ts"])-stamp(a["ts"]),duration_s=duration(a,e),native_s=e.get("native_s",e.get("seconds")),
            interrupted=mid in interruptions,tokens=total,usage=usage or None,
            nested_in_session=family=="strategy",fal_cost_usd=e.get("cost_usd") if family=="fal" else None,
            **{k:usage.get(k) for k in ("input_uncached","cache_read","cache_write","output","reasoning","num_turns","cost_usd","cost_basis")})
    for k,v in opening.items():
        for a in v:add("intervals",role=k[0],step=step(k[1]),mutation=k[1],request=k[2],start_utc=a["utc"],start_ts=a["ts"],interrupted=True)
    # Record sessions by log, with separate facts about client retries and actual delivery.
    for s in data["sessions"]:
        reports=rows(root/s["log"])
        messages=[o.get("message","") or (o.get("item") or {}).get("message","") for o in reports
                  if o.get("type")=="error" or (o.get("item") or {}).get("type")=="error"]
        threads=[o["thread_id"] for o in reports if o.get("type")=="thread.started"]
        s.update(session_id=threads[0] if len(threads)==1 else None,threads=threads,stream_errors=sum("stream disconnected before completion" in msg for msg in messages),
            reconnect_events=sum("Reconnecting" in msg for msg in messages),
            transport_fallbacks=sum("Falling back from WebSockets" in msg for msg in messages),
            finished_turns=sum(r.get("type")=="turn.completed" for r in reports),
            failed_turns=sum(r.get("type")=="turn.failed" for r in reports),
            transcript_sha256=sha(root/s["log"]),log_file=prefix+"/"+s["log"])
        for i,v in enumerate(reports,1):
            if v.get("type")=="turn.completed":
                add("turn_usage",step=s["step"],mutation=s["mutation"],role=s["role"],log=s["log"],line=i,
                    usage=v.get("usage"),**{k:x for k,x in (v.get("usage") or {}).items() if k.endswith("_tokens")})
    search.update(stream_errors=sum(r["stream_errors"] for r in data["sessions"]),
        reconnect_events=sum(r["reconnect_events"] for r in data["sessions"]),
        transport_fallbacks=sum(r["transport_fallbacks"] for r in data["sessions"]))
    shown=collections.defaultdict(list)
    first_display=collections.defaultdict(list)
    for row in data["imagination"]:
        shown[row["prompt_sha256"]].append(row["step"])
        first_display[row["cache_key"]].append(row["step"])
    definitions=collections.defaultdict(list)
    for writer in data.get("writers",[]):
        definitions[writer["prompt_sha256"]].append(("prompt_writer",writer["mutation"],0))
    for mid,a in attempts.items():
        if a["prompt_sha256"]:definitions[a["prompt_sha256"]].append(("mutation",mid,a["step"]))
    for s in data.get("writers",[]):
        folder=run/"seed_video"
        s.update(source_image_path="run/seed_video/frame.png",request_text=read(folder/"request.txt"),
                 original=read(folder/"original.txt"),raw_sha256=sha(folder/"original.txt"),
                 description=read(folder/"description.txt"),display_steps=shown[s["prompt_sha256"]])
    for mid,a in mids.items():
        m=run/"mutations"/mid
        folder=m/"imagination"
        o=load(folder/"evidence.json")
        packet=load(folder/"delivery.json")
        mark=load(folder/"binding.json")
        context=m/"context"
        req=load(m/"coding_agent_result.json")
        prov=load(m/"provenance.json")
        j=a["step"]
        files=packet.get("images",[])
        second=load(folder/"baseline_delivery.json")
        extra=second.get("images",[])
        all_files=files+extra
        pack_s=packet.get("pack_s",0)+second.get("pack_s",0)
        baseline=m/"baseline_prompt.md"
        history=rows(context/"HISTORY.jsonl")
        runtime=[e for e in journal if (e.get("mutation") or e.get("mutation_id"))==mid]
        first=next((x for x in runtime if x["event"]=="mutation_start"),None)
        ends=[e for e in runtime if e["event"]=="session_end"]
        profile=load(context/"PARENT_EVALUATION.json")
        parent=a.get("parent")
        ref=programs.get(parent,{})
        add("contexts",step=j,mutation=mid,parent=parent,interrupted=mid in interruptions,model=req.get("backend",{}).get("model_requested"),
             session_id=req.get("session_id"),own_id_in_request=root.name in (read(m/"prompt.md") or ""),
             baseline_prompt_path=relative(root,baseline) if baseline.exists() else None,
             baseline_prompt_sha256=sha(baseline),baseline_prompt=read(baseline),
             reported_model=req.get("backend",{}).get("model_reported"),effort=req.get("backend",{}).get("effort"),
             cli=req.get("backend",{}).get("executable_version"),status=req.get("status"),exit_code=req.get("exit_code"),
             integrity_violations=req.get("integrity_violations"),permission_denials=req.get("permission_denials"),
             path=relative(root,m),request_path=relative(root,m/"prompt.md"),request=read(m/"prompt.md"),
             request_sha256=sha(m/"prompt.md"),code_diff_sha256=sha(m/"patch.diff"),changed_files=req.get("changed_files"),
             answer=req.get("final_text"),parent_metrics=profile.get("metrics"),history_records=len(history),
             memory_sha256=sha(context/"MEMORY.md"),diagnosis_sha256=sha(context/"DIAGNOSIS.md"),
             provenance_delivered=prov.get("delivery"),access_observable=prov.get("access_observable"),
             access=prov.get("access"),failed_tool_calls=prov.get("failed_tool_calls"),states=prov.get("states"),
             wall_start_s=elapsed(start,first) if first else None,wall_end_agent_s=elapsed(start,ends[-1]) if ends else None,
             file_count=len(files),native_bytes=sum(x["bytes"] for x in files),original_png_bytes=sum(x.get("png_bytes",x["bytes"]) for x in files),
             transport=packet.get("transport"),pack_s=pack_s,
             released_count=len(extra),released_bytes=sum(x["bytes"] for x in extra))
        for k,r in enumerate(history,1):
            add("parent_history",mutation=mid,step=j,parent=parent,ordinal=k,entry=r)
        for i,x in enumerate(all_files):
            k=x["order"]
            released=i>=len(files)
            assert k==(i-len(files) if released else i)
            p=context/x["file"]; original=context/x.get("png",x["file"])
            with Image.open(original) as im:
                w,h=im.size
                rgba=x.get("rgba_sha256") or hashlib.sha256(im.convert("RGBA").tobytes()).hexdigest()
            add("attachments",mutation=mid,step=j,interrupted=mid in interruptions,order_zero_based=k,
                source=original.parent.name if original.parent.name in ("sequence","demo") else "ordinary",width=w,height=h,
                channel="view_image" if released else "native",file_path=relative(root,p),file_sha256=x["sha256"],file_bytes=x["bytes"],
                native_path=relative(root,p) if not released else None,native_sha256=x["sha256"] if not released else None,
                native_bytes=x["bytes"] if not released else None,
                png_path=relative(root,original),png_sha256=x.get("png_sha256",x["sha256"]),png_bytes=original.stat().st_size,
                rgba_sha256=rgba,encoding=p.suffix.lstrip("."))
        add("bindings",step=j,mutation=mid,parent=parent,interrupted=mid in interruptions,
            binding=mark.get("status"),program=attempts.get(mid,{}).get("program"),
            program_sha256=mark.get("program_sha256"),details=mark or None)
        if mid in interruptions:continue
        origin=o.get("parent_mutation_id")
        prompt_hash=o.get("prompt_sha256")
        now=definitions[prompt_hash] if prompt_hash else []
        a.update(visible_history_count=len(history),start_wall_s=elapsed(start,first) if first else None,
            session_reply_wall_s=elapsed(start,ends[-1]) if ends else None,context_path=relative(root,context),
            patch_path=relative(root,m/"patch.diff") if (m/"patch.diff").is_file() else None,
            pack_s=pack_s,original_bytes=sum(x.get("png_bytes",x["bytes"]) for x in all_files),
            delivered_bytes=sum(x["bytes"] for x in all_files),parent_step=ref.get("step"),
            prior_parent_visits=sum(t["step"]<j and t["parent"]==parent for t in attempts.values()),
            parent_mutation=origin,first_appearance=first_display[o["cache_key"]][0] if o.get("cache_key") else None)
        if a["rate"] is not None and a["parent_rate"] is not None:
            a["delta_scenes"]=round((a["rate"]-a["parent_rate"])*len(settings["splits"]["development"]))
        else:a["delta_scenes"]=None
        add("exposures",mutation=mid,step=j,parent=parent,child=a.get("program"),status=o.get("status"),
            request=o.get("request"),parent_mutation=origin,source_index=o.get("index"),
            scene=settings["splits"]["development"][o["index"]] if o.get("index") is not None else None,
            key=o.get("cache_key"),generation=o.get("generation"),source_sha256=o.get("source_sha256"),
            picture_sha256=o.get("picture_sha256"),initial_rgb=o.get("initial_rgb") or
                (load(folder/"video.json").get("rgb_sha256") or [None])[0],rollout=relative(root,folder/"source.mp4") if (folder/"source.mp4").exists() else None,
            picture=relative(root,folder/"frame.png") if (folder/"frame.png").exists() else None,
            generated="run/"+o["alternative"] if o.get("alternative") else None,output_sha256=o.get("output_sha256"),
            shown_prompt_sha256=prompt_hash,earlier_text_matches=[d for d in now if d[2]<j],
            submitted_status=mark.get("status"),text_shown=False,writer_created=o.get("k_prompt_status"),
            fal_request_id=o.get("fal_request_id"),fal_cost_usd=o.get("cost_usd"),
            demo_page_count=len(o.get("demo_pages",[])),strategy_sha256=a["strategy_sha256"],
            evidence_time_s=o.get("duration_s"),page_count=len(o.get("pages",[])),child_delta_scenes=a["delta_scenes"])
        for page_no,page in enumerate(o.get("pages",[]),1):
            file=context/"sequence"/page["file"]
            for row_no,r in enumerate(page["rows"],1):
                add("display_frames",mutation=mid,step=j,page=page_no,row_number=row_no,
                    display_order=4*(page_no-1)+row_no,frame_zero_based=r["frame"],sim_tick=r["tick"],
                    physical_s=r["physical_s"],pts_s=r["pts_s"],key=o.get("cache_key"),
                    image_path=relative(root,file),page_sha256=page["sha256"],left_panel_sha256=page["left_sha256"],
                    simulator_tile=r["tile_sha256"][0])
        for page_no,page in enumerate(o.get("demo_pages",[]),1):
            file=context/"demo"/page["file"]
            for row_no,r in enumerate(page["rows"],1):
                add("demo_frames",mutation=mid,step=j,page=page_no,row_number=row_no,
                    display_order=4*(page_no-1)+row_no,frame_zero_based=r["frame"],pts_s=r["pts_s"],
                    key=o["cache_key"],image_path=relative(root,file),page_sha256=page["sha256"],
                    tile_sha256=r["tile_sha256"][0])
    if cfg["arm"]=="K":
        folder=run/"seed_video/fal"
        media=js(folder/"media.json")
        request=js(folder/"request.json")
        receipt=js(folder/"receipt.json")
        gen,=data["imagination"]
        k=request["key"]
        assert first_display[k]==[1] and gen["request_id"]==receipt["request_id"]
        add("clips",key=k,step=1,display_count=1,all_steps=[1],picture_only=True,
            request_id=receipt["request_id"],cost_usd=gen["cost_usd"],endpoint_id=request["endpoint_id"],
            source_sha256=request["picture_sha256"],initial_rgb=gen["initial_rgb"],last_rgb=media["rgb_sha256"][-1],
            output_sha256=receipt["output_sha256"],prompt_sha256=request["prompt_sha256"],prompt=request["prompt"],
            path=relative(root,folder/"clip.mp4"),report=relative(root,folder/"receipt.json"),
            media_path=relative(root,folder/"media.json"),source_details=request,
            status=receipt["status"],wall_s=gen["fal_wall_s"],source_frame_count=1,source_frame_ids=[0],
            **{k:media[k] for k in ("width","height","fps","frames","duration_s","sample_indices")})
        for i,rgb in enumerate(media["rgb_sha256"]):
            add("generated_frames",key=k,first_step=1,frame_zero_based=i,pts_s=media["pts_s"][i],rgb_sha256=rgb,
                shown=i in media["sample_indices"])
    for h in data.get("writers",[]):
        add("prompts",step=0,mutation=h["mutation"],role="prompt_writer",binding=h["writer_status"],
            raw_sha256=h["raw_sha256"],normalized_sha256=h["prompt_sha256"],raw_text=h["original"],
            normalized_text=h["prompt"],chars=len(h["prompt"]),future_exact_text_steps=h["display_steps"])
    grouped=collections.defaultdict(list)
    for show in data["exposures"]:
        if show["key"]:grouped[show["initial_rgb"]].append(show)
    search.update(unique_fal_starts=len(grouped),unique_fal_prompts=sum(bool(v) for v in shown.values()),
        unique_recordings_shown=len({e["source_sha256"] for e in data["imagination"]}),
        mutation_file_bytes=sum(x["native_bytes"]+x["released_bytes"] for x in data["contexts"]),
        packet_prep_s=sum(x["pack_s"] for x in data["contexts"]))
    for initial,displays in grouped.items():
        add("initial_images",rgb_sha256=initial,steps=[x["step"] for x in displays],
            show_count=len(displays),share_of_displays=len(displays)/len(data["imagination"]),
            parents=len({t["parent"] for t in displays}),generations=len({t["key"] for t in displays}),
            recordings=len({t["source_sha256"] for t in displays}),texts=len({t["shown_prompt_sha256"] for t in displays}),
            scenes=sorted({t["scene"] for t in displays}))
    for trial in data["trials"]:
        packages=run/"mutations"/trial["mutation"]/"trial_results/packages"
        if trial.get("request_id") in result_by_request:
            digest=result_by_request[trial["request_id"]]["candidate_sha256"]
            trial["trial_code_sha256"]=digest
            trial["trial_program_path"]=relative(root,packages/digest) if (packages/digest).exists() else None
    for name,rows0 in data.items():
        for r in rows0:
            assert r["id"]==root.name and r["arm"]==cfg["arm"] and r["task"]==cfg["task"],(root.name,name)
            r["series"]=series
    return data

KEYS=("id","series","arm","task","seed","pilot")
def fieldtype(items):
    values=[v for v in items if v is not None]
    k={type(x) for x in values}
    if not values:return "TEXT","unobserved"
    if k=={bool}:return "INTEGER","boolean"
    if k<={int,bool}:
        if all(-(2**63)<=x<2**63 for x in values):return "INTEGER","integer"
        return "TEXT","large_integer"
    if k<={float,int}:return "REAL","number"
    if k<={dict,list,tuple}:return "TEXT","json"
    if k=={str}:return "TEXT","text"
    return "TEXT","mixed"
def q(n):return '"'+n.replace('"','""')+'"'
def export(data,dest):
    dest.mkdir(parents=True,exist_ok=True)
    csv_root=dest/"csv"
    csv_root.mkdir(exist_ok=True)
    documents={}; schema={}
    database=dest/"gigaevo.sqlite"
    tmp=database.with_suffix(".build.sqlite")
    assert not tmp.exists() and not database.exists()
    conn=sqlite3.connect(tmp)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA user_version=1")
    protected=0
    tables=["searches"]+sorted(k for k in data if k!="searches" and data[k])
    with conn:
        for name in tables:
            rows0=data[name]
            keys=[k for k in (*KEYS,*sorted(set().union(*(set(row) for row in rows0))-set(KEYS))) if any(k in r for r in rows0)]
            assert len(keys)==len(set(k.casefold() for k in keys))
            fields={}
            for key in keys:
                vals=[r.get(key) for r in rows0]
                sql,role=fieldtype(vals)
                fields[key]=dict(type=sql,logical=role,present=sum(key in r for r in rows0),
                    nonnull=sum(x is not None for x in vals))
            schema[name]=dict(rows=len(rows0),fields=fields)
            spec=[]
            for key in keys:
                f=q(key)+" "+fields[key]["type"]
                if key=="id":f+=" PRIMARY KEY" if name=="searches" else ' NOT NULL REFERENCES searches("id")'
                spec.append(f)
            conn.execute("CREATE TABLE "+q(name)+" ("+", ".join(spec)+")")
            def as_row(row):
                return [str(v) if type(v) is int and not -(2**63)<=v<2**63 else cast(v) for v in (row.get(k) for k in keys)]
            conn.executemany("INSERT INTO "+q(name)+" VALUES("+",".join("?" for k in keys)+")",map(as_row,rows0))
            if name!="searches":
                for key in ("step","mutation","request","program","key","scene","stage"):
                    if key not in fields:continue
                    conn.execute("CREATE INDEX "+q("idx_"+name+"_"+key)+" ON "+q(name)+"(id,"+q(key)+")")
                if "step" not in fields:conn.execute("CREATE INDEX "+q("idx_"+name+"_id")+" ON "+q(name)+"(id)")
            with (csv_root/(name+".csv")).open("w",encoding="utf-8-sig",newline="") as out:
                writer=csv.writer(out,lineterminator="\r\n")
                writer.writerow(keys)
                for row in rows0:
                    vals=as_row(row)
                    for i,v in enumerate(vals):
                        if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")):
                            vals[i]="'"+v
                            protected+=1
                    writer.writerow(vals)
            assert conn.execute("SELECT COUNT(*) FROM "+q(name)).fetchone()[0]==len(rows0)
            print(name,len(rows0),flush=True)
    assert conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    conn.close()
    tmp.rename(database)
    with (dest/"tables.json.gz").open("xb") as file:
        with gzip.GzipFile(fileobj=file,mode="wb",filename="",mtime=0,compresslevel=5) as z:
            with io.TextIOWrapper(z,encoding="utf-8",newline="\n") as f:
                json.dump({t:data[t] for t in tables},f,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    (dest/"schema.json").write_text(json.dumps({"schema":1,"csv_protected_cells":protected,"tables":schema},
        ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    outputs=[database,dest/"tables.json.gz",dest/"schema.json",*sorted(csv_root.glob("*.csv"))]
    (dest/"SHA256SUMS").write_text("".join(sha(p)+"  "+relative(dest,p)+"\n" for p in outputs),encoding="utf-8",newline="\n")
    return schema

def gather(folders):
    combined=collections.defaultdict(list)
    seq=collections.Counter()
    for path in folders:
        print("Read",path.name,flush=True)
        seq[path.parents[1]]+=1
        d=enrich(path,seq[path.parents[1]])
        for t,rr in d.items():combined[t].extend(rr)
    unique(combined["searches"],("id",))
    unique(combined["programs"],("id","program"))
    unique(combined["attempts"],("id","step"))
    unique(combined["evaluations"],("id","request"))
    unique(combined["episodes"],("id","checkpoint_path"))
    unique(combined["clips"],("id","key"))
    unique(combined["events"],("id","stream","ordinal"))
    unique(combined["clips"],("request_id",))
    unique(combined["demo_frames"],("id","display_order"))
    unique(combined["strategies"],("session_id",))
    unique(combined["writers"],("session_id",))
    assert len({r["pilot"] for r in combined["searches"]})==1
    k_count=sum(r["arm"]=="K" for r in combined["searches"])
    assert len(combined["strategies"])==len(combined["writers"])==len(combined["clips"])==k_count
    assert len(combined["demo_frames"])==24*k_count
    return combined
def main():
    if not __debug__:raise RuntimeError("Run checks without -O")
    ap=argparse.ArgumentParser()
    ap.add_argument("--out",type=Path)
    ap.add_argument("--pilot",nargs="+",choices=("pilotA","pilotK","pilotToolK"))
    args=ap.parse_args()
    target=(args.out or HERE/("pilot/all" if args.pilot else "data/all")).resolve()
    assert not target.exists(),"Use a fresh destination"
    if args.pilot:
        data=gather([HERE/"pilot"/p for p in args.pilot])
        assert all(r["pilot"] for r in data["searches"])
    else:
        new=js(HERE/"data/run-index.json")
        registration=js(HERE/"data/preregistration.json")
        assert registration["schema"]==3 and registration["scope"]=="paired_A_K"
        registration_hash=sha(HERE/"data/preregistration.json")
        assert read(HERE/"data/preregistration.sha256").strip()==registration_hash+"  preregistration.json"
        for path,expected_hash in registration["sources"].items():
            source=HERE/path
            assert source.resolve().is_relative_to(HERE) and sha(source)==expected_hash,path
        order=registration["order"]
        assert order==[r["id"] for r in new] and len(set(order))==len(order)==12
        assert rows(HERE/"data/campaign.jsonl")[-1]["event"]=="all_sessions_sealed"
        assert js(HERE/"data/admission.json")["preregistration"]==registration_hash
        paths=[]
        for entry in new:
            p=HERE/"runs"/entry["id"]
            assert p.parent==HERE/"runs" and sha(p/"SHA256SUMS")==entry["sha256"]
            assert js(p/"final-sealed.json")["run"]==entry["run"]
            assert js(p/"settings.json")==js(HERE/"configs/runs"/(entry["id"]+".json"))
            prep=registration["prepared"][entry["id"]]
            assert sha(p/"ready.sha256")==prep["ready"]
            assert read(p/"sandbox-id.txt").strip()==prep["sandbox_id"]
            assert read(p/"snapshot_base.txt").strip()==prep["commit"]
            assert js(p/"authorized.json")==dict(id=entry["id"],sha256=registration_hash,ready=prep["ready"])
            paths.append(p)
        data=gather(paths)
        assert len(data["searches"])==12 and len(data["attempts"])==72
        assert not any(r["pilot"] for r in data["searches"])
        plan=registration["plan"]
        expected={(task,seed,arm) for task in plan["tasks"] for seed in plan["search_seeds"] for arm in "AK"}
        assert {(r["task"],r["seed"],r["arm"]) for r in data["searches"]}==expected
        assert len(data["final_checks"])==24 and len(data["clips"])==6
        assert len(data["progress"])==108
        for stage,total in (("validation",120),("heldout",240)):
            assert sum(x["stage"]==stage and x["official_for_scene"] for x in data["returned_episodes"])==total
            assert sum(x["n"] for x in data["final_checks"] if x["split"]==stage)==total
    names=export(data,target)
    print("Validated",len(names),"tables")
if __name__=="__main__":main()
