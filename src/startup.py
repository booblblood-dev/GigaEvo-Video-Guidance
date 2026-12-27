"""One isolated Kling I2V writer before the first K mutation. No access to motion or code."""
import hashlib
import json
import re
import shutil
import tempfile
import time
from pathlib import Path

from gigaevo_robotics.contracts.coding_agent import CodingTask, RunStatus, PermissionPolicy
from gigaevo_robotics.coding_agents.backend import closed_scratch

HEADER = """Write one English image-to-video generation prompt for Kling 4.5 Preview.
Use the single attached simulator RGB image as the starting frame. Inspect it
and ground your prompt in the visible scene. Show the robot completing the
public task in one continuous five-second shot, moving promptly and confidently.
Keep the camera fixed, the same geometry, initial arrangement, object identities
and simulator rendering. Decide for yourself how to describe the visible action
and the successful end state. Use the technical guidance below.
Do not use tools, write files, supply program code, or explain your reasoning.
Public task:
"""
FOOTER = """
Return only the final English prompt as plain text with no surrounding quotes
or markdown. Use @image_1 for the starting frame and no other references.
Use at most 4000 characters. No shot cuts or sound directions."""


def validate_prompt(text):
    """Check the wire format only. Never complete the writer's answer for it."""
    prompt = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not 1 <= len(prompt) <= 4000 or "\x00" in prompt or "```" in prompt:
        raise ValueError("invalid I2V prompt")
    if set(re.findall(r"@[\w-]+", prompt)) != {"@image_1"}:
        raise ValueError("exactly one start-image reference required")
    return prompt


def start_prompt(op, picture, audit, event, store, guard):
    sha=lambda b:hashlib.sha256(b).hexdigest()
    run=op.run_dir
    folder=run/"seed_video"
    folder.mkdir(exist_ok=True)
    guide=Path(__file__).with_name("kling-guide.txt").read_bytes()
    guard(bool(guide.strip()), "empty model guide")
    description=op.task.description
    text=HEADER+description+"\n\nKling technical reference:\n"+guide.decode("utf-8")+FOOTER
    binding=dict(schema=1,task=op.task.task_id,picture_sha256=sha(picture.read_bytes()),
                 guide_sha256=sha(guide),description_sha256=sha(description.encode()),request_sha256=sha(text.encode()))
    out=folder/"prompt.txt"
    receipt=folder/"receipt.json"
    if receipt.exists():
        saved=json.loads(receipt.read_text())
        guard(saved["binding"]==binding and sha(out.read_bytes())==saved["normalized_sha256"],
              "startup input or output changed")
        audit["k_prompt_status"]="restored"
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
                        image_inputs=(frame,),require_image_review=True,scratch=scratch,permission=PermissionPolicy.READ_ONLY)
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
        transcript,=(attempt/"agent").glob("*.stdout")
        entries=[json.loads(line) for line in transcript.read_text().splitlines() if line.strip()]
        guard(not any((e.get("item") or {}).get("type") in ("command_execution","tool_call","file_change","mcp_tool_call")
                      for e in entries), "the writer invoked a tool")
        guard(result.session_id and result.usage.num_turns==1, "writer must be a single session")
        (folder/"original.txt").write_text(result.final_text or "")
        store(success,record)
    record=json.loads(success.read_text())
    raw=(folder/"original.txt").read_bytes()
    guard(sha(raw)==record["final_sha256"] and record["binding"]==binding,"writer response mismatch")
    prompt=validate_prompt(raw.decode("utf-8"))
    out.write_text(prompt)
    store(receipt,dict(**record,normalized_sha256=sha(out.read_bytes())))
    audit["k_prompt_status"]="created"
    return out
