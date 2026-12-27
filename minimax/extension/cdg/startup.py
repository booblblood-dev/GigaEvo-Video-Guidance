"""G only. A single isolated, image-conditioned writing session before mutation 1."""
import json, hashlib, shutil, tempfile, time
from pathlib import Path
from gigaevo_robotics.contracts.coding_agent import CodingTask, RunStatus
from gigaevo_robotics.coding_agents.backend import closed_scratch
from .h3_prompt import validate_prompt

GUIDE_SHA = "1e574f356716ad55612247ffb7bbccbcdb484ad96599d63c7dca1af186b1fab7"
HEADER = """You are writing the one English generation prompt for MiniMax H3 Base Ref2VA.
Your entire task is to deliver the final prompt as plain text in your final answer.
Use the single attached simulator RGB frame as <Picture 1>, the exact starting
layout of [Shot 1]. Look at it carefully. The desired video is a silent,
continuous five-second successful execution of the public task below by this
robot. Ground every referent in the scene. Decide how to convey the visible
interaction and its successful end state. Keep the scene, identities,
fixed viewpoint and simulator rendering. Make the motion easy to follow.
Use the technical reference below for the single-image keyframe completion
case. Ignore unrelated examples, other input modes and any dialogue.
Do not use tools, write any files, supply program code or discuss your reasoning.
Public task:
"""
FOOTER = """
Return only the six sections (plain text, one heading per line, each with a colon):
subject_definitions, summary, retention_analysis, detailed_description,
overall_soundscape, non_diegetic_music. Use one <Picture 1> and no video or
audio references. Define the robot as <Subject 1> and the other relevant
subjects. Begin summary with [keyframe completion]. Use the documented
preservation markers and [Shot 1] in detailed_description. Silent simulation.
Check all references and make sure the complete goal is shown before you answer."""

def start_prompt(op, picture, audit, event, store, guard):
    sha=lambda b:hashlib.sha256(b).hexdigest()
    run=op.run_dir
    folder=run/"seed_video"
    folder.mkdir(exist_ok=True)
    guide=Path(__file__).with_name("h3-ref-en.txt").read_bytes()
    guard(sha(guide)==GUIDE_SHA, "H3 documentation changed")
    description=op.task.description
    text=HEADER+description+"\n\nMiniMax technical reference:\n"+guide.decode("utf-8")+FOOTER
    binding=dict(schema=1,task=op.task.task_id,picture_sha256=sha(picture.read_bytes()),
                 guide_sha256=GUIDE_SHA,description_sha256=sha(description.encode()),request_sha256=sha(text.encode()))
    out=folder/"prompt.txt"
    receipt=folder/"receipt.json"
    if receipt.exists():
        saved=json.loads(receipt.read_text())
        guard(saved["binding"]==binding and sha(out.read_bytes())==saved["normalized_sha256"],
              "startup input or output changed")
        audit["g_prompt_status"]="restored"
        return out
    (folder/"request.txt").write_text(text)
    (folder/"description.txt").write_text(description)
    (folder/"frame.png").write_bytes(picture.read_bytes())
    # No prior outputs, performance information, controller files or robot code in this context.
    # An interrupted transport before a valid response may be resumed. Never sample alternatives.
    success=folder/"completed.json"
    if not success.exists():
        prev=list(folder.glob("call-*"))
        attempt=folder/("call-%02d"%(len(prev)+1))
        attempt.mkdir()
        scratch=Path(tempfile.mkdtemp(prefix="frame-writer-",dir=op.workspace_root))
        workspace=scratch/"workspace"
        ctx=scratch/"context"
        workspace.mkdir()
        ctx.mkdir()
        frame=ctx/"picture.png"
        shutil.copyfile(picture,frame)
        task=CodingTask(task_id="initial-picture",prompt=text,workspace=workspace,read_only_dirs=(ctx,),
                        image_inputs=(frame,),require_image_review=True,scratch=scratch)
        cfg=op.config.model_copy(update={"artifact_dir":str(attempt/"agent"),"retries":0})
        event(run,"writer_start",mutation=audit["mutation_id"],attempt=len(prev)+1,**binding)
        before=time.monotonic()
        try:
            result=op._run_cli(cfg,task)
        finally:
            # Only the unique disposable scratch, never the study data or the actual home.
            closed=closed_scratch(scratch)
            for item in (closed,scratch):
                if item.is_dir() and not item.is_symlink() and item.parent==scratch.parent and item.name.startswith("frame-writer-"):
                    shutil.rmtree(item)
        elapsed=time.monotonic()-before
        record=dict(status=result.status.value,usage=result.usage.model_dump(mode="json"),seconds=elapsed,
                    native_s=result.duration_s,attempts=result.attempts,model=cfg.model,effort=cfg.effort,
                    reported=result.backend.model_reported,session_id=result.session_id,
                    final_sha256=sha((result.final_text or "").encode()),binding=binding)
        store(attempt/"report.json",record)
        event(run,"writer_end",mutation=audit["mutation_id"],attempt=len(prev)+1,**record)
        guard(result.status is RunStatus.OK and not result.integrity_violations and not result.changed_files,
              "startup writer infrastructure: "+result.status.value)
        delivery=json.loads((attempt/"agent/initial-picture.attempt1.images.json").read_text())
        guard(delivery["review_requirement_satisfied"] and
              [i["sha256"] for i in delivery["images"]]==[binding["picture_sha256"]],"writer image not delivered")
        (folder/"original.txt").write_text(result.final_text or "")
        store(success,record)
    record=json.loads(success.read_text())
    raw=(folder/"original.txt").read_bytes()
    guard(sha(raw)==record["final_sha256"] and record["binding"]==binding,"writer response mismatch")
    prompt=validate_prompt(raw.decode("utf-8"),True)
    out.write_text(prompt)
    store(receipt,dict(**record,normalized_sha256=sha(out.read_bytes())))
    audit["g_prompt_status"]="created"
    return out
