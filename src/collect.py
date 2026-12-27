"""Reconstruct lineages, costs, physical episodes and progress from verified delivery files.

No search code, planner code, source-program import or simulation is run by this script.
"""
from pathlib import Path
import argparse, csv, json, statistics, re, hashlib, sys, datetime, collections, math
from difflib import SequenceMatcher

ROOT=Path(__file__).resolve().parents[1]
def js(p):return json.loads(p.read_bytes())
def rows(p):
    return [json.loads(b) for b in p.read_bytes().splitlines() if b.strip()] if p.is_file() else []
def stamp(t):return datetime.datetime.fromisoformat(t.replace("Z","+00:00")).timestamp() if isinstance(t,str) else float(t)
def elapsed(a,b):return round(stamp(b["ts"])-stamp(a["ts"]),6)
def records(episodes):
    d={}
    for e in sorted(episodes,key=lambda r:r["attempt"]):d[e["episode"]["seed"]]=e
    return d

def tabulate(target,items):
    target.parent.mkdir(parents=True,exist_ok=True)
    names=list(dict.fromkeys(k for row in items for k in row))
    def cell(value):
        if isinstance(value,(dict,list,tuple)):
            return json.dumps(value,ensure_ascii=False)
        if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")):
            return "'"+value
        return value
    with target.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=names,lineterminator="\n")
        writer.writeheader()
        for row in items:
            writer.writerow({k:cell(v) for k,v in row.items()})

def direct_events(events,mid):
    return [e for e in events if (e.get("mutation") or e.get("mutation_id"))==mid]

def sum_time(events,kind):
    starts=[e for e in events if e["event"]==kind+"_start"]
    ends=[e for e in events if e["event"]==kind+"_end"]
    assert len(starts)==len(ends),kind
    return sum(b.get("raw",b.get("mono",b["ts"]))-a.get("raw",a.get("mono",a["ts"])) for a,b in zip(starts,ends))

def event_cost(events):
    totals=collections.Counter()
    for e in events:
        if e["event"]!="session_end":continue
        totals["sessions"]+=1
        if e["status"]=="rate_limited":totals["rate_limits"]+=1
        usage=e["usage"]
        for k in ("cache_read","cache_write","input_uncached","output","reasoning","num_turns"):
            totals[k]+=int(usage.get(k) or 0)
        if not usage.get("num_turns") and not usage.get("output"):totals["missing_usage"]+=1
        totals["sol_elapsed_s"]+=e["seconds"]
    totals["native_sol_s"]=totals["sol_elapsed_s"]
    starts=[e for e in events if e["event"]=="session_slot"]
    ends=[e for e in events if e["event"]=="session_end"]
    if starts and len(starts)==len(ends):
        requested=[e for e in events if e["event"]=="session_requested"]
        assert len(requested)==len(starts)
        totals["sol_elapsed_s"]=sum(b["raw"]-a["raw"] for a,b in zip(starts,ends))
        totals["slot_raw_s"]=sum(a["raw"]-q["raw"] for q,a in zip(requested,starts))
        totals["retry_s"]=sum(b["raw"]-a["raw"] for a,b in zip(starts[1:],ends[1:]))
        totals["rate_limited_call_s"]=sum(b["raw"]-a["raw"] for a,b in zip(starts,ends) if b["status"]=="rate_limited")
        totals["between_calls_s"]=sum(q["raw"]-b["raw"] for b,q in zip(ends,requested[1:]))
    # Separate writer session in K is charged exactly once, with separate accounting.
    totals["mutation_sessions"]=totals["sessions"]
    writer=[e for e in events if e["event"]=="writer_end"]
    if writer:
        totals["writer_elapsed_s"]=sum_time(events,"writer")
        totals["sol_elapsed_s"]+=totals["writer_elapsed_s"]
    for e in writer:
        totals["native_sol_s"]+=e["native_s"]
        totals["writer_sessions"]+=1
        totals["sessions"]+=1
        if e["status"]=="rate_limited":totals["rate_limits"]+=1
        u=e["usage"]
        for k in ("cache_read","cache_write","input_uncached","output","reasoning","num_turns"):
            totals[k]+=int(u.get(k) or 0)
            totals["writer_"+k]+=int(u.get(k) or 0)
        if not u.get("num_turns") and not u.get("output"):totals["missing_usage"]+=1
    totals["writer_tokens"]=totals["writer_cache_read"]+totals["writer_input_uncached"]+totals["writer_output"]
    totals["tokens"]=totals["input_uncached"]+totals["cache_read"]+totals["output"]
    totals["input_total"]=totals["input_uncached"]+totals["cache_read"]
    return totals

def show_cost(c):
    return {k:c[k] for k in ("sessions","num_turns","tokens","input_total","input_uncached","cache_read","cache_write",
                             "output","reasoning","missing_usage","rate_limits","slot_raw_s","retry_s",
                              "rate_limited_call_s","between_calls_s","mutation_sessions","writer_sessions","writer_tokens",
                             "writer_elapsed_s","writer_cache_read","writer_cache_write","writer_input_uncached",
                             "writer_output","writer_reasoning","writer_num_turns")}

def changed(path):
    if not path.exists():return (None,None)
    lines=path.read_text(encoding="utf-8").splitlines()
    def n(char):return sum(l.startswith(char) and not l.startswith(char*3+" ") for l in lines)
    return n("+"),n("-")

def quant(items,method):
    v=[x for x in items if x is not None]
    return round(method(v),5) if v else None

def physical(top,classification):
    """Match the first owning request to each paid simulator attempt; checkpoint reuses cost zero."""
    out=[]
    for group,folder in (("normal",top/"episode_checkpoints"),("calibration",top/"calibration")):
        mask="**/attempt_*.result.json"
        for path in sorted(folder.glob(mask)):
            d=js(path)
            e=d["result"]
            rid=d["source_request_id"]
            stage,j,mid,program=classification.get(rid,("unassigned",None,None,None))
            if group=="calibration":stage,j,mid,program="calibration",None,None,None
            assert stage!="unassigned",(top,rid)
            diag=e.get("diagnostics",{})
            video=next((u for u in e["artifact_uris"] if u.endswith("/rollout.mp4")),None)
            if video and group=="calibration":video="calibration/"+path.relative_to(folder).parts[0]+"/"+video
            meta=js((top/video).with_name("video.json")) if video else {}
            row=dict(stage=stage,step=j,mutation=mid,program=program,request=rid,episode_uid=d["identity"]["request_id"],
                     candidate=d["candidate_sha256"],scene=e["episode"]["seed"],attempt=e["attempt"],
                     outcome=e["outcome"],success=int(e["outcome"]=="success"),steps=e["steps"],
                     physical_s=meta.get("physical_s",e.get("sim_seconds")),elapsed_s=e["wall_seconds"],
                     error=e.get("error_class"),video=("queue/"+video if video else None),
                     sha256=meta.get("video_sha256"),frames=meta.get("frames"),fps=meta.get("fps"))
            row.update(checkpoint_path="queue/"+path.relative_to(top).as_posix(),diagnostics=diag,
                       initial_rgb=(meta.get("rgb_sha256") or [None])[0],sim_seconds=e.get("sim_seconds"),
                       trace_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            for k,v in diag.items():
                if k.startswith("audit_") or k in ("planner_act_s","planner_act_max_s","render_sync_capture_s",
                    "last_stage","subgoals_verified","subgoal_progress","next_subgoal_progress","failure_category",
                    "furthest_subgoal","next_subgoal","grasp_steps","gripper_close_events","sandbox"):
                    row[k]=v
            out.append(row)
    return out

def read_one(root):
    if not __debug__:raise RuntimeError("Run checks without -O")
    root=root.resolve()
    run=root/"run"
    queue=root/"queue"
    cfg=js(root/"settings.json")
    assert cfg["arm"] in ("A","K")
    key=dict(id=root.name,task=cfg["task"],seed=cfg["seed"],arm=cfg["arm"],pilot=cfg["pilot"])
    data=collections.defaultdict(list)
    def add(table,**row):data[table].append({**key,**row})
    timeline=rows(root/"progress.jsonl")
    launch=timeline[0]
    close=next(x for x in reversed(timeline) if x["phase"]=="closed" and x["reason"]=="max_mutants_reached")
    assert launch["phase"]=="launch"
    search_s=elapsed(launch,close)
    mono_s=close["raw"]-launch["raw"] if "raw" in launch else search_s
    journal=rows(run/"study_events.jsonl")
    ledger=rows(run/"mutation_attempts.jsonl")
    archive=rows(run/"archive_events.jsonl")
    changes=[a for a in archive if a["event"]=="archive_add"]
    added={a["program_id"]:a for a in changes}
    chosen=js(root/"final-sealed.json")["chosen"]
    information=js(root/"resolved.json")
    split_order=information["splits"]["development"]
    programs={p["program"]:p for p in js(root/"programs/index.json")}
    seed,=[pid for pid,p in programs.items() if not p["parents"]]
    state={p["id"]:p for p in (js(f) for f in run.glob("storage/*/programs/*.json"))}
    assert set(programs)==set(state)
    actions=[a for a in ledger if a["event"] in ("child","no_child")]
    actions.sort(key=lambda x:next(j for j,e in enumerate(journal) if e["event"]=="mutation_start" and e["mutation"]==x["mutation_id"]))
    assert len(actions)==cfg["mutants"]
    mid_to_prog={p["mutation"]:pid for pid,p in programs.items()}
    at={a["mutation_id"]:i for i,a in enumerate(actions,1)}
    at[None]=0
    # Infrastructure retries are costs of the same unspent step. They never add a child
    # or become a zero score. A separate table retains the original interruption identity.
    cancelled={a["mutation_id"]:a for a in ledger if a["event"]=="cancelled"}
    before=collections.defaultdict(list)
    position=1
    for event in journal:
        if event["event"]!="mutation_start":continue
        remote=event["mutation"]
        if remote in cancelled:
            assert position<=len(actions)
            before[position].append(cancelled[remote])
            at[remote]=position
        else:
            assert at[remote]==position
            position+=1
    assert position==len(actions)+1 and set(cancelled)<=set(at)
    where={}
    for pid,p in programs.items():
        mid=p["mutation"]
        where[p["request"]]=("development",at[mid],mid,pid)
        for rid in (state[pid]["metadata"].get("recheck") or {}).get("request_ids",[]):
            where[rid]=("recheck",at[mid],mid,pid)
    for x in journal:
        if x["event"]=="evaluation_start" and x["kind"]=="recheck":
            m=programs[x["program"]]["mutation"]
            where[x["request"]]=("recheck",at[m],m,x["program"])
    def trials(a):return list(a.get("rate_limited_trials",[]))+list(a.get("trial_evaluations",[]))
    for a in sorted([a for a in ledger if a["event"] in ("child","no_child","cancelled")],key=lambda v:v["ts"]):
        m=a["mutation_id"]
        for t in trials(a):
            if t.get("request_id"): where.setdefault(t["request_id"],("trial",at.get(m),m,None))
    final={}
    for name in ("validation","heldout"):
        rec=js(next((run/"final"/name).glob("*.json")))
        final[name]=rec
        where[rec["request_id"]]=(name,None,None,chosen)
    episodes=physical(queue,where)
    for ep in episodes:add("episodes",**ep)
    phys=collections.Counter(e["request"] for e in episodes)
    by_stage=collections.Counter(e["stage"] for e in episodes)
    by_attempt=collections.Counter(e["step"] for e in episodes if e["step"] is not None)
    if not cfg["pilot"]:
        assert not any(e["step"] is None and e["stage"] in ("development","recheck","trial") for e in episodes), "charge cancelled attempts separately"
    evaluation={}
    for p in sorted((queue/"results").glob("ev-*.json")):
        d=js(p)
        rid=d["request_id"]
        kind,k,m,pid=where[rid]
        vals=records(d["episodes"])
        success=sum(x["outcome"]=="success" for x in vals.values())
        row=dict(stage=kind,step=k,mutation=m,program=pid,request=rid,sha256=d["candidate_sha256"],
            status=d["status"],requested=len(d["requested"]),physical_attempts=phys[rid],episodes=len(vals),
            successes=success,rate=success/len(vals) if vals and d["status"]=="completed" else None,
            program_errors=sum(e["outcome"] not in ("success","task_failure") for e in vals.values()),
            scenes=[e["seed"] for e in d["requested"]],success_ids=[i for i,e in vals.items() if e["outcome"]=="success"])
        add("evaluations",**row)
        evaluation[rid]=row
    successes={pid:set(evaluation[p["request"]]["success_ids"]) for pid,p in programs.items()}
    rates={pid:evaluation[p["request"]]["rate"] for pid,p in programs.items()}
    heldout=final["heldout"]
    for row in changes:
        pid=row["program_id"]
        add("archive",step=at[programs[pid]["mutation"]],program=pid,ts=row["ts"],accepted=row["accepted"],
             island=row["island"],gate=row.get("gate"),added=row["added"],removed=row["removed"])
    elite_ids={item for path in run.glob("storage/*/archives/*.json") for item in js(path).values()}
    depths={seed:0}
    for pid,p in sorted(programs.items(),key=lambda z:z[1]["iteration"]):
        parent=p["parents"][0] if p["parents"] else None
        if parent:depths[pid]=depths[parent]+1
        a=added.get(pid,{})
        add("programs",step=at[p["mutation"]],depth=depths[pid],parent=parent,selected=chosen==pid,
            final_elite=pid in elite_ids,accepted=a.get("accepted",False),island=a.get("island"),
            gate=a.get("gate"),**p,**state[pid]["metrics"])
    aggregate=collections.Counter()
    evaluated=0
    used=0
    best=0.
    best_id=None
    archive_best=0.
    first=None
    best_steps=[]
    max_subgoal=0.
    best_subgoal_steps=[]
    current=set()
    fresh=set()
    # For the registered time-to-result, the development score is available before
    # a possible acceptance recheck. Keep the distinction visible in both currencies.
    by_recheck=collections.Counter(e["step"] for e in episodes if e["stage"]=="recheck")
    completed_dev={e["program"]:e for e in journal if e["event"]=="evaluation_end" and e["kind"]=="development"}
    def curve(i,wall,kind,selection=None):
        nonlocal first
        values=dict(step=i,point=kind,programs=evaluated,simulations=used,wall_s=round(wall,4),
                    tokens=aggregate["tokens"],sessions=aggregate["sessions"],best_dev=best,
                    mutation_sessions=aggregate["mutation_sessions"],writer_sessions=aggregate["writer_sessions"],
                    writer_tokens=aggregate["writer_tokens"],strategy_s=aggregate["strategy_s"],
                    fal_cost_usd=aggregate["fal_cost_usd"],fal_s=aggregate["fal_elapsed_s"],trial_s=aggregate["trial_s"],
                    best_id=best_id,current_archive_best=archive_best,max_dev_subgoal=max_subgoal)
        if not cfg["pilot"]:
            pending=by_recheck[i] if kind in ("seed","child") else 0
            values.update(simulations=used-pending,selection_simulations=used,
                          selection_wall_s=round(wall if selection is None else selection,4),
                          recheck_after_result=pending)
        add("progress",**values)
        if best>0 and first is None:first=values.copy()
    curve(0,0,"origin")
    for j,item in enumerate([None,*actions]):
        mid=item["mutation_id"] if item else None
        pid=mid_to_prog.get(mid)
        path=run/"mutations"/mid if mid else None
        used+=by_attempt[j]
        if pid:
            evaluated+=1
            r=rates[pid]
            a=added.get(pid,{})
            terminal=next((e for e in ledger if e["event"]=="evaluated" and e.get("program_id")==pid),None)
            selection=elapsed(launch,a or terminal)
            wall=selection
            if not cfg["pilot"]:
                result_event=completed_dev[pid]
                assert result_event["request"]==programs[pid]["request"]
                wall=elapsed(launch,result_event)
                assert wall<=selection+0.001
                assert all(e["ts"]>=result_event["ts"] for e in journal if e["event"]=="evaluation_start"
                           and e["kind"]=="recheck" and e["program"]==pid)
            if r is not None and (best_id is None or r>best):best,best_id=r,pid
            if r is not None and state[pid]["metrics"].get("subgoal_progress") is not None:
                max_subgoal=max(max_subgoal,state[pid]["metrics"]["subgoal_progress"])
            current.difference_update(a.get("removed",[]))
            current.update(a.get("added",[]))
            archive_best=max([rates[p] or 0. for p in current]+[0.])
        else:
            assert item["event"]=="no_child"
            r=None
            a={}
            selection=wall=elapsed(launch,item)
        if j==0:
            curve(j,wall,"seed",selection)
            continue
        for stopped in before[j]:
            old=stopped["mutation_id"]
            orig=run/"mutations"/old
            previous=direct_events(journal,old)
            fee=event_cost(previous)
            spent=sum_time(previous,"fal")
            prior_trials=trials(stopped)
            dur=sum(t["raw_end"]-t["raw_start"] if "raw_start" in t else t.get("duration_s",0) for t in prior_trials)
            delivered=orig/"imagination/delivery.json"
            nb=len(js(delivered)["images"]) if delivered.is_file() else 0
            aggregate.update(fee)
            aggregate["fal_elapsed_s"]+=spent
            aggregate["trial_s"]+=dur
            aggregate["trial_calls"]+=sum(bool(t.get("request_id")) for t in prior_trials)
            aggregate["trial_refused"]+=sum(bool(t.get("refused")) for t in prior_trials)
            aggregate["images"]+=nb
            for t in prior_trials:
                rid=t.get("request_id")
                reused=rid in fresh if rid else None
                if rid:fresh.add(rid)
                add("trials",step=j,mutation=old,interrupted=True,cache_reused_request=reused,physical_new=phys[rid] if rid and not reused else 0,**t)
            for log in sorted(orig.glob("agent*/*.stdout")):
                reports=rows(log)
                counts=collections.Counter(o["item"]["type"] for o in reports if o["type"]=="item.completed")
                add("sessions",step=j,mutation=old,role="interrupted",log=log.relative_to(root).as_posix(),
                    turns=sum(x["type"]=="turn.completed" for x in reports),commands=counts["command_execution"],
                    tool_events=counts["tool_call"],messages=counts["agent_message"],
                    warnings=sum((x.get("item") or {}).get("severity")=="warning" for x in reports))
            add("interruptions",step=j,mutation=old,resumed_mutation=mid,parent=stopped["parent_id"],
                reason=stopped.get("reason"),agent_status=stopped.get("agent_status"),sol_s=fee["sol_elapsed_s"],
                fal_s=spent,images=nb,trial_s=dur,**show_cost(fee))
        evs=direct_events(journal,mid)
        ev=js(path/"imagination/evidence.json")
        cost=event_cost(evs)
        aggregate.update(cost)
        parent=item["parent_id"]
        mom=rates[parent]
        delta=round(r-mom,5) if r is not None else None
        won=sorted(successes[pid]-successes[parent]) if r is not None else []
        lost=sorted(successes[parent]-successes[pid]) if r is not None else []
        plus,minus=changed(path/"patch.diff")
        calls=trials(item)
        trial_s=sum(t["raw_end"]-t["raw_start"] if "raw_start" in t else t.get("duration_s",0) for t in calls)
        for t in calls:
            rid=t.get("request_id")
            reused=rid in fresh if rid else None
            if rid:fresh.add(rid)
            add("trials",step=j,mutation=mid,cache_reused_request=reused,physical_new=phys[rid] if rid and not reused else 0,**t)
        aggregate["trial_s"]+=trial_s
        aggregate["trial_calls"]+=sum(bool(t.get("request_id")) for t in calls)
        aggregate["trial_refused"]+=sum(bool(t.get("refused")) for t in calls)
        fal_elapsed=sum_time(evs,"fal")
        aggregate["fal_elapsed_s"]+=fal_elapsed
        if j==1 and cfg["arm"]=="K":
            wr=run/"seed_video"
            receipt=js(wr/"receipt.json")
            writer_events=[e for e in journal if e["event"] in ("writer_start","writer_end")]
            writer_cost=event_cost(writer_events)
            writer_id=next(e["mutation"] for e in writer_events if e["event"]=="writer_end" and e["status"]=="ok")
            for f in sorted(wr.glob("call-*/agent/*.stdout")):
                reports=rows(f)
                counts=collections.Counter(o["item"]["type"] for o in reports if o["type"]=="item.completed")
                attempt_no=int(f.parents[1].name.split("-")[-1])
                wr_mid=next(e["mutation"] for e in writer_events if e["event"]=="writer_start" and e["attempt"]==attempt_no)
                add("sessions",step=j,mutation=wr_mid,role="prompt_writer",log=f.relative_to(root).as_posix(),
                    turns=sum(x["type"]=="turn.completed" for x in reports),commands=counts["command_execution"],
                    tool_events=counts["tool_call"],messages=counts["agent_message"],
                    warnings=sum((x.get("item") or {}).get("severity")=="warning" for x in reports))
            evidence=dict(receipt["binding"])
            evidence["writer_task_id"]=evidence.pop("task")
            add("writers",step=j,mutation=writer_id,delivered_mutation=mid,**evidence,prompt_sha256=receipt["normalized_sha256"],
                prompt=(wr/"prompt.txt").read_text(encoding="utf-8"),role="prompt_writer",session_id=receipt["session_id"],
                request_path="run/seed_video/request.txt",writer_status=receipt["status"],**show_cost(writer_cost))
            aggregate["images"]+=writer_cost["writer_sessions"]
        aggregate["images"]+=len(js(path/"imagination/delivery.json")["images"])
        responses=[]
        for stdout in sorted(path.glob("agent*/*.stdout")):
            provider=rows(stdout)
            counts=collections.Counter(x["item"]["type"] for x in provider if x["type"]=="item.completed")
            responses.extend(x["item"].get("text","") for x in provider if x["type"]=="item.completed" and x["item"]["type"]=="agent_message")
            add("sessions",step=j,mutation=mid,role="mutation",log=stdout.relative_to(root).as_posix(),turns=sum(x["type"]=="turn.completed" for x in provider),
                commands=counts["command_execution"],tool_events=counts["tool_call"],messages=counts["agent_message"],
                warnings=sum((x.get("item") or {}).get("severity")=="warning" for x in provider))
        binding=js(path/"imagination/binding.json") if (path/"imagination/binding.json").exists() else {}
        diagnostic=item.get("hypothesis","") or ""
        summary="\n".join([diagnostic,*responses])
        marker=bool(re.search(r"\b(?:generated|imagin(?:ed|ary)|synthetic|demonstration)\b",summary,re.I))
        row=dict(step=j,mutation=mid,parent=parent,program=pid,child_sha256=programs[pid]["sha256"] if pid else None,
                status=item["event"],agent_status=item.get("agent_status"),reason=item.get("reason"),
                parent_rate=mom,rate=r,delta=delta,won=won,lost=lost,won_n=len(won),lost_n=len(lost),
                better=int(delta>0) if delta is not None else None,gate=a.get("gate"),admitted=a.get("accepted",False),
                island=a.get("island"),elite_count=len(current),best=best,archive_best=archive_best,
                added_lines=plus,removed_lines=minus,wall_s=round(wall,5),sol_s=round(cost["sol_elapsed_s"],4),
                slot_s=item.get("slot_wait_s"),trial_s=round(trial_s,4),trial_calls=sum("request_id" in t for t in calls),
                qd_video=len(item.get("video_inspections",[])),images=len(js(path/"imagination/delivery.json")["images"]),
                initial_rgb=ev.get("initial_rgb"),shown_prompt_sha256=ev.get("prompt_sha256"),
                exposure=ev["status"],generation=ev.get("generation"),source_index=ev.get("index"),source_sha256=ev.get("source_sha256"),
                cache_key=ev.get("cache_key"),fal_s=round(fal_elapsed,4),fal_native_s=ev.get("fal_s",0),prompt_state=binding.get("status"),prompt_sha256=binding.get("prompt_sha256"),
                mention_screen=marker,explanation=diagnostic,**show_cost(cost))
        stage=js(path/"imagination/stage.json") if ev.get("alternative") else {}
        row.update(session_id=js(path/"coding_agent_result.json").get("session_id"),
                   strategy_s=stage["sealed_raw"]-stage["started_raw"] if stage else 0,
                   strategy_sha256=stage.get("strategy_sha256"),baseline_views=len(stage.get("views",[])),
                   fal_request_id=ev.get("fal_request_id"),fal_cost_usd=ev.get("cost_usd",0))
        aggregate["strategy_s"]+=row["strategy_s"]
        aggregate["fal_cost_usd"]+=row["fal_cost_usd"]
        if not any(x["event"]=="session_slot" for x in evs):
            row["slot_raw_s"]=None
        if not cfg["pilot"]:row["selection_wall_s"]=round(selection,5)
        add("attempts",**row)
        if ev.get("alternative"):
            video=run/ev["alternative"]
            spec=js(video.with_name("request.json"))
            g=js(video.with_name("media.json"))
            add("imagination",step=j,mutation=mid,parent=parent,child=pid,kind=ev["generation"],cache_key=ev["cache_key"],
                source="run/mutations/"+mid+"/imagination/source.mp4",alternative=video.relative_to(root).as_posix(),
                source_sha256=ev["source_sha256"],output_sha256=ev["output_sha256"],prompt_sha256=ev["prompt_sha256"],
                initial_rgb=ev["initial_rgb"],picture_sha256=ev["picture_sha256"],prompt=spec["prompt"],
                source_frame_count=1,condition_kinds=["image"],source_frame_ids=[0],
                endpoint_id=spec["endpoint_id"],resolution=spec["resolution"],duration_requested_s=spec["duration"],
                request_id=ev["fal_request_id"],cost_usd=ev["cost_usd"],fal_wall_s=aggregate["fal_elapsed_s"],
                fal_native_s=ev["fal_s"],frames=g["frames"],fps=g["fps"],duration_s=g["duration_s"],
                size=[g["width"],g["height"]],sample_indices=g["sample_indices"],
                source_physical_s=ev["physical_s"],source_frames=ev["frames"],source_fps=ev["fps"],
                rate=r,delta=delta,accepted=a.get("accepted",False))
            # Nested within the first coding session. CLI usage is session-wide.
            add("strategies",step=j,mutation=mid,session_id=stage["session_id"],strategy_s=row["strategy_s"],
                strategy_sha256=stage["strategy_sha256"],initial_prompt_sha256=stage["initial_prompt_sha256"],
                baseline_prompt_sha256=stage["baseline_prompt_sha256"],strategy_path="run/mutations/"+mid+"/imagination/strategy.txt",
                baseline_views=len(stage["views"]),view_image_calls=stage["view_image_calls"],
                strategy=(path/"imagination/strategy.txt").read_text(encoding="utf-8"),
                **{k:stage[k] for k in ("started_raw","sealed_raw","unlocked_raw","ended_raw")})
        curve(j,wall,"child" if pid else "no_child",selection)
        best_steps.append(best)
        best_subgoal_steps.append(max_subgoal)
    assert used==sum(by_stage[t] for t in ("development","trial","recheck"))
    assert len(actions)==cfg["mutants"]
    assert current==elite_ids,(current,elite_ids)
    curve(len(actions),search_s,"closed")

    # A user-facing wall-clock total includes calibration, startup and normal queue drain.
    # Duration partitions live in the monotonic domain. qd-try is nested in coding sessions.
    official_s=sum_time(journal,"evaluation") if any(e["event"]=="evaluation_end" for e in journal) else None
    fal_s=aggregate["fal_elapsed_s"]
    model_s=aggregate["sol_elapsed_s"]
    trial_s=aggregate["trial_s"]
    overhead=mono_s-model_s-fal_s-official_s if official_s is not None else None
    split_time=elapsed(close,timeline[-1])
    intervals=dict(search_wall_s=search_s,search_raw_clock_s=round(mono_s,5) if "raw" in launch else None,
            search_mono_s=close["mono"]-launch["mono"] if "mono" in launch else None,final_wall_s=split_time,
            sol_native_s=aggregate["native_sol_s"],strategy_s=aggregate["strategy_s"],
            mutation_s_incl_trial=model_s-aggregate["writer_elapsed_s"],
            coding_tokens=aggregate["tokens"]-aggregate["writer_tokens"],fal_cost_usd=aggregate["fal_cost_usd"],
            baseline_views=sum(a["baseline_views"] for a in data["attempts"]),
            all_wall_s=elapsed(launch,timeline[-1]),fal_s=round(fal_s,4),trial_s=round(trial_s,4),
            sol_incl_trial_s=round(model_s,4),sol_excl_trial_s=round(model_s-trial_s,4),
            official_s=round(official_s,4) if official_s is not None else None,
            overhead_s=round(overhead,4) if overhead is not None else None)
    if not cfg["pilot"]:
        assert official_s is not None and min(model_s-trial_s,overhead)>-1
    monitor=rows(root/"monitor.jsonl")
    resources={}
    for col,method in [("gpu_pct",statistics.mean),("vram_mib",max),("temp_c",max),("power_w",max),
            ("win_available_gib",min),("wsl_available_gib",min),("win_free_gib",min)]:
        resources[method.__name__+"_"+col]=quant([r.get(col) for r in monitor],method)
    gains=data["attempts"]
    accepted=sum(x["admitted"] for x in gains)
    valid_children=[x for x in gains if x["delta"] is not None]
    improvement=sum(x["delta"]>0 for x in valid_children)
    # Average pairwise line similarity is a descriptive measure, independent of the archive.
    sources=[]
    for p in programs.values():
        folder=root/p["path"]
        sources.append([line for f in sorted(folder.rglob("*.py")) for line in f.read_text(encoding="utf-8").splitlines()])
    distances=[1-(SequenceMatcher(None,a,b,autojunk=False).ratio()+SequenceMatcher(None,b,a,autojunk=False).ratio())/2
               for i,a in enumerate(sources) for b in sources[i+1:]]
    archive_delta=round(rates[chosen]-best,6)
    def final_progress(split):
        group=records(final[split]["evaluation_result"]["episodes"])
        values=[e.get("diagnostics",{}).get("subgoal_progress") for e in group.values()]
        return statistics.mean(values) if values and all(v is not None for v in values) else None
    stalled=[x for x in gains if x["delta"]==0]
    exposure_types=collections.Counter(x["exposure"] for x in gains)
    data_use=dict(max_dev_subgoal=max_subgoal,selected_dev_subgoal=state[chosen]["metrics"].get("subgoal_progress"),
        mean_best_subgoal=statistics.mean(best_subgoal_steps),validation_subgoal=final_progress("validation"),
        heldout_subgoal=final_progress("heldout"),ties=len(stalled),program_error_episodes=sum(
            e["outcome"] not in ("success","task_failure") for e in episodes if e["stage"]=="development"),
        generations_reused=sum(x["generation"]=="same_run_reuse" for x in gains),
        coverage=exposure_types["paired"]/len(actions),evidence_counts=dict(exposure_types),
        accepted_better=sum(x["admitted"] and x["delta"]>0 for x in valid_children),
        accepted_equal=sum(x["admitted"] for x in stalled),
        accepted_worse=sum(x["admitted"] and x["delta"]<0 for x in valid_children),
        max_trial_episodes=cfg["trial_calls"]*cfg["trial_episodes"]*cfg["mutants"])
    first_consumption={f"first_{k}":first[k] if first else None for k in ("step","programs","simulations","sessions","tokens","wall_s")}
    row=dict(attempts=len(actions),children=evaluated-1,valid_children=len(valid_children),no_child=len(actions)+1-evaluated,
            interrupted_attempts=len(cancelled),incomplete_sessions=sum(x["event"]=="session_slot" for x in journal)-
                sum(x["event"]=="session_end" for x in journal) if any(x["event"]=="session_slot" for x in journal) else None,
            initial=rates[seed],best_dev=best,ever_program=best_id,selected_dev=rates[chosen],selected_program=chosen,
            selected_minus_best=archive_delta,validation=final["validation"]["success_rate"],heldout=heldout["success_rate"],
            heldout_count=heldout["n_episodes"],heldout_wins=heldout["n_success"],heldout_flag=heldout.get("flagged"),
            heldout_minus_dev=round(heldout["success_rate"]-rates[chosen],6),mean_best=statistics.mean(best_steps),
            first_observed=bool(first),**first_consumption,
            improvements=improvement,improvement_fraction=improvement/len(valid_children) if valid_children else None,
            regressions=sum(bool(x["lost"]) for x in gains),lost_scenes=sum(x["lost_n"] for x in gains),
            won_scenes=sum(x["won_n"] for x in gains),worse=sum(x["delta"]<0 for x in valid_children),
            accepted=accepted,acceptance=accepted/len(actions),final_elites=len(elite_ids),
            unique_parents=len(set(a["parent_id"] for a in actions)),unique_packages=len({p["sha256"] for p in programs.values()}),
            mean_pair_line_distance=quant(distances,statistics.mean),depth=max(depths.values()),
            generations=len(set(x["cache_key"] for x in data["imagination"])),paired_exposures=len(data["imagination"]),
            prompt_count=len(data["writers"]),
            duration_programs_per_h=evaluated*3600/search_s,mutations_per_h=len(actions)*3600/search_s,
            paid_evaluations=used,dev_attempts=by_stage["development"],recheck_attempts=by_stage["recheck"],
            trial_attempts=by_stage["trial"],trial_calls=aggregate["trial_calls"],refused_trials=aggregate["trial_refused"],
            validation_attempts=by_stage["validation"],heldout_attempts=by_stage["heldout"],
            calibration_attempts=by_stage["calibration"],all_attempts=len(episodes),
            images=aggregate["images"],session_reports=len(data["sessions"]),**show_cost(aggregate),**intervals,**resources,**data_use)
    if not any(x["event"]=="session_slot" for x in journal):row["slot_raw_s"]=None
    add("searches",**row)
    return data

def aggregate(folders,target):
    joined=collections.defaultdict(list)
    import sys
    sys.path.insert(0,str(ROOT/"checks"))
    from audit import audit
    for folder in folders:
        audit(folder)
        one=read_one(folder)
        for k,v in one.items():joined[k].extend(v)
    flags={x["pilot"] for x in joined["searches"]}
    assert len(flags)==1 and (target.name!="data" or flags=={False})
    requests=[r["request_id"] for r in joined["imagination"]]
    assert len(requests)==len(set(requests))==sum(r["arm"]=="K" for r in joined["searches"])
    for k,v in joined.items():tabulate(target/(k+".csv"),v)
    (target/"tables.json").write_text(json.dumps(joined,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print({k:len(v) for k,v in joined.items()})
    return joined

if __name__=="__main__":
    if not __debug__:raise RuntimeError("Run checks without -O")
    ap=argparse.ArgumentParser()
    ap.add_argument("--pilot",nargs="+",choices=("pilotA","pilotK","pilotToolK"),help="unscored session identifiers")
    args=ap.parse_args()
    if args.pilot:aggregate([ROOT/"pilot"/p for p in args.pilot],ROOT/"pilot/measurements")
    else:
        prereg=js(ROOT/"data/preregistration.json")
        folders=[ROOT/"runs"/tag for tag in prereg["order"]]
        assert len(folders)==12 and len(set(folders))==12
        aggregate(folders,ROOT/"data")
