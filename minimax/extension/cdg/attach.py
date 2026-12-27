"""Install study hooks into a clean GigaEvo checkout. No runtime switches in the agent."""
import json, shutil, sys, os, subprocess
from pathlib import Path
from infra_patch import replace

def install(repo,cfg):
    assert repo.name=="repo" and repo.is_relative_to(Path(os.environ["L"]).resolve())
    assert cfg["arm"] in ("C","D","G") and isinstance(cfg["first_reference"],bool)
    assert cfg["steps"]>=1 and cfg["width"]%32==cfg["height"]%32==0
    module=repo/"src/gigaevo_robotics"
    evo=module/"evolution"
    for name in ("imagination.py","h3_prompt.py","h3_generate.py","startup.py","revisions.py"):
        content=Path(__file__).with_name(name).read_bytes()
        compile(content,name,"exec")
        (evo/name).write_bytes(content)
    if cfg["arm"] == "G":
        import hashlib
        guide = Path(os.environ["H3_GUIDE"]).read_bytes()
        if hashlib.sha256(guide).hexdigest() != "1e574f356716ad55612247ffb7bbccbcdb484ad96599d63c7dca1af186b1fab7":
            raise ValueError("Expected the registered MiniMax reference")
        (evo / "h3-ref-en.txt").write_bytes(guide)
    runtime={k:cfg[k] for k in ("arm","first_reference","steps","width","height","seed","task")}
    runtime["reference_weight"]=cfg.get("reference_weight")
    (evo/"imagination.json").write_text(json.dumps(runtime,sort_keys=True,indent=2)+"\n")
    # Count genuine no-child mutation attempts in the budget. Do not change the native
    # snapshot or the archive's counters. Infrastructure interruptions halt the run.
    replace(evo/"engine.py","    async def _notify_hook(",'''    def build_stop_context(self):
        from dataclasses import replace
        from .attempts_log import read_rows
        context = super().build_stop_context()
        run = self.mutation_operator.run_dir
        empty = sum(r.get("event") == "no_child" and r.get("reason") != "never_ingested"
                    for r in read_rows(Path(run)))
        return replace(context, total_mutants=context.total_mutants + empty)

    async def _notify_hook(''')
    replace(repo/"scripts/pool_manager.py",'ap.add_argument("--interval", type=float, default=60)',
            'ap.add_argument("--interval", type=float, default=4)')
    p=evo/"mutation.py"
    replace(p,'                exc = _Rejected("internal_error", f"{type(exc).__name__}: {exc}")',
            '''                self._log_terminal({**record, "event":"cancelled", "reason":"mutation_infrastructure",
                                    "detail": f"{type(exc).__name__}: {exc}"[:2000]})
                raise AgentUnavailable("mutation_infrastructure", f"{type(exc).__name__}: {exc}") from exc''')
    replace(p,"from . import attempts_log\n","from . import attempts_log, imagination\n")
    replace(p,'        published = _now()\n        stall_items,', '''        # All H3 work is outside the Sol timeout. Publication follows evidence creation.
        evidence_note, evidence_files = imagination.evidence(self, context_dir, parent, result, record)
        published = _now()
        stall_items,''')
    replace(p,'        if rollout_files:\n            items.append(','''        if evidence_files:
            digest = hashlib.sha256()
            for name in evidence_files:
                digest.update(name.encode() + b"\\0" + (context_dir / name).read_bytes())
            items.append(ContextItemRef(kind=ContextItemKind.DIAGNOSTIC,
                item_id="sequence:" + record["mutation_id"], version="sequence/1",
                sha256=digest.hexdigest(),published_at=published,use=ItemUse.DELIVERED))
        if rollout_files:
            items.append(''')
    replace(p,'        scrubbed = ("MEMORY.md",', '''        prompt += evidence_note
        scrubbed = ("MEMORY.md",''')
    replace(p,'        context_before = workspace_hashes(context_dir)', '''        await asyncio.to_thread(imagination.pack, context_dir, root)
        context_before = workspace_hashes(context_dir)''')
    replace(p,'        record["child_sha256"] = child.sha256', '''        record["child_sha256"] = child.sha256
        imagination.guard(imagination.SIDECAR not in child.files, "prompt in executable package")
        imagination.bind_prompt(root, record, workspace, child.files)''')
    replace(p,'        if result.status is not RunStatus.OK:\n            raise _Rejected(','''        if result.status is RunStatus.TIMEOUT and imagination.pending_disconnect(root):
            raise AgentUnavailable("sol_transport_timeout","Timeout while disconnected from provider")
        if result.status in (RunStatus.AUTH_ERROR, RunStatus.MODEL_UNAVAILABLE, RunStatus.MISSING_BINARY,
                             RunStatus.MALFORMED_OUTPUT, RunStatus.AGENT_ERROR):
            raise AgentUnavailable("sol_infrastructure", result.status.value)
        if result.status is not RunStatus.OK:
            raise _Rejected(''')
    # A coding session may fail or yield no child. Retain the actual final state in every case.
    replace(p,'        root.mkdir(parents=True)\n        (root / "knowledge_snapshot.json")', '''        root.mkdir(parents=True)
        imagination.event(self.run_dir,"mutation_start", mutation=mutation_id,parent=parent.id)
        (root / "knowledge_snapshot.json")''')
    replace(p,'        self._log_terminal(row)  # first:', '''        imagination.event(self.run_dir,"ingested",mutation=mutation_id,program=program.id,infra=infra)
        self._log_terminal(row)  # first:''')
    replace(evo/"video_inspection.py",'    images = tuple(sorted((scratch / "context").rglob("*.png")))[:6]', '''
    from .imagination import images as delivered_images
    images = delivered_images(scratch / "context", root)''')
    # Only split_workspace (official coding and qd-try) omits the non-code sidecar.
    p=module/"contracts/genome.py"
    replace(p,'def from_directory(cls, root: Path) -> PackageSnapshot:', 'def from_directory(cls, root: Path, *, omit_sidecar: bool = False) -> PackageSnapshot:')
    replace(p,'            try:\n                files[rel.as_posix()] = p.read_bytes()', '''            if omit_sidecar and rel.as_posix() == "VIDEO_PROMPT.txt":
                continue  # a regular, non-executable sidecar; no exception for links
            try:
                files[rel.as_posix()] = p.read_bytes()''')
    p=evo/"trial.py"
    replace(p,'files = dict(PackageSnapshot.from_directory(workspace).files)','files = dict(PackageSnapshot.from_directory(workspace, omit_sidecar=True).files)')
    replace(p,'        self.records.append(rec)\n        limit = min(','''        self.log_dir.mkdir(parents=True, exist_ok=True)
        # Preserve package of each actual trial independently of subsequent edits.
        package.write_to(self.log_dir / "packages" / package.sha256)
        self.records.append(rec)
        limit = min(''')
    replace(p,"        start = time.monotonic()",'''        raw_start = time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
        start = time.monotonic()''')
    replace(p,'            rec["duration_s"] = round(time.monotonic() - start, 1)', '''            rec["raw_start"] = raw_start
            rec["raw_end"] = time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
            rec["mono_start"] = start
            rec["mono_end"] = time.monotonic()
            rec["duration_s"] = round(rec["mono_end"] - start, 1)''')
    p=evo/"pipeline.py"
    replace(p,'                result = await self.client.evaluate(request, package)', '''                from .imagination import event
                event(self.evaluations_dir.parent, "evaluation_start", program=program.id, kind="development", request=request.request_id)
                try:
                    result = await self.client.evaluate(request, package)
                finally:
                    event(self.evaluations_dir.parent, "evaluation_end", program=program.id, kind="development", request=request.request_id)''')
    replace(p,'                    result = await asyncio.wait_for(self.client.evaluate(again, package), left)', '''                    from .imagination import event
                    event(self.evaluations_dir.parent, "evaluation_start", program=program.id, kind="recheck", request=again.request_id)
                    try:
                        result = await asyncio.wait_for(self.client.evaluate(again, package), left)
                    finally:
                        event(self.evaluations_dir.parent, "evaluation_end", program=program.id, kind="recheck", request=again.request_id)''')
    replace(evo/"selectors.py",'            f.write(json.dumps({"ts": datetime.now(UTC).isoformat(), **row})',
            '''            import time
            f.write(json.dumps({"ts": datetime.now(UTC).isoformat(), "mono": time.monotonic(), "raw": time.clock_gettime(time.CLOCK_MONOTONIC_RAW), **row})''')
    p=evo/"limited_run.py"
    replace(p,'            result = await self._call_under_slot(config, task, parent_snap, root, scratch, record)', '''            from .imagination import event
            event(root.parents[1],"session_requested",mutation=record["mutation_id"],attempt=tries+1)
            result = await self._call_under_slot(config, task, parent_snap, root, scratch, record)
            event(root.parents[1],"session_end",mutation=record["mutation_id"],attempt=tries+1,
                  seconds=result.duration_s,status=result.status.value,usage=result.usage.model_dump(mode="json"))''')
    replace(p,'        slot = await self.agent_slots.acquire(record["mutation_id"], config.rate_limit_max_wait_s)', '''        slot = await self.agent_slots.acquire(record["mutation_id"], config.rate_limit_max_wait_s)
        from .imagination import event
        event(root.parents[1],"session_slot",mutation=record["mutation_id"])''')
    replace(p,'            raise Rejected("agent_exception", f"{type(exc).__name__}: {exc}") from exc',
            '            raise AgentUnavailable("agent_exception", f"{type(exc).__name__}: {exc}") from exc')
    p=module/"coding_agents/backend.py"
    replace(p,'    argv = adapter.argv(config, task, exe)\n    prompt_sha =', '''    # The sole extra role has neither a code package nor trial tools.
    writer = task.task_id == "initial-picture"
    if writer:
        from ..evolution.imagination import ARM
        if not (ARM=="G" and not task.allowed_commands and len(task.image_inputs)==1 and
                task.require_image_review and not any(task.workspace.iterdir())):
            raise RuntimeError("Unexpected writer context")
    if not ((task.task_id.startswith("mutation-") or writer) and config.model=="gpt-6.1-sol"
            and config.effort=="medium" and config.confinement=="linux-docker"
            and config.isolate_user_config and config.provider.value=="codex"
            and tuple(config.extra_args)==("--disable","multi_agent","--disable","multi_agent_v2",
                                           "-c",'web_search="disabled"')):
        raise RuntimeError("Study does not allow extra coding sessions")
    argv = adapter.argv(config, task, exe)
    prompt_sha =''')
if __name__=="__main__":
    install(Path.cwd().resolve(),json.loads(Path(sys.argv[1]).read_text()))
