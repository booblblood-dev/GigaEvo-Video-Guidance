#!/usr/bin/env python3
"""Build a strict serial robotics profile in a new private Linux clone, or audit a run.

Usage from the clone root with the engine Python (3.12)
  python profile_giga.py --task-dir peg_insertion_side --mutants 6 --seed 42 --image sha256:...
  python profile_giga.py --verify-run runs/ab.local-...
This command never launches a search, a worker, Docker, or a language model.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import yaml

BASE = Path(__file__).resolve().parents[1] / "configs/base_giga.yaml"
PROFILE = Path("configs/evolutions/ab.local.yaml")
POOL = Path("configs/cluster/ab.local.yaml")
CORE = Path("third_party/gigaevo-core")
MODEL = "gpt-6.1-sol"
EXTRA_ARGS = ["--disable", "multi_agent", "--disable", "multi_agent_v2", "-c",
              'web_search="disabled"']
SPLITS = ("development", "validation", "heldout")
PIN = "2fccecc62481b4b9c5d4be9b2f1a6d2cf84769e4"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def put(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if path.exists():
        check(path.read_text() == text, f"Existing file differs: {path}")
    else:
        path.write_text(text)


def replace_once(path, before, after):
    source = path.read_text()
    if source.count(after) == 1:
        return
    check(source.count(before) == 1, f"Unexpected upstream code at {path}, {before!r}")
    source = source.replace(before, after)
    compile(source, str(path), "exec")
    path.write_text(source)


def apply_serial_profile(repo):
    """Minimal coordinator adaptations, identical in both arms. No changes to the core."""
    g = repo / "src/gigaevo_robotics"
    engine = g / "evolution/engine.py"
    replace_once(engine,
        "        if not hasattr(self.strategy, \"busy_ids\"):",
        """        # Serial profile: one producer plus one queued DAG is still asynchronous.
        # The ingestor releases this slot AFTER scoring, routing and recording a child.
        # No other producer can interleave until this one releases the producer slot.
        if self._ss_config.max_in_flight == 1:
            async with self._buffer_sema:
                self._recent_draws = {}  # no concurrent producer, no 120 s grace window
        if not hasattr(self.strategy, "busy_ids"):""")
    # RandomEliteSelector for the novelty island uses Python's module-level RNG.
    # The main tournament, cell replacement and paired gate have their own Hydra seeds.
    replace_once(g / "evolution/selectors.py",
        "        self._gate_rng = random.Random(gate_seed)",
        """        self._gate_rng = random.Random(gate_seed)
        if gate_seed is not None:
            random.seed(gate_seed + 1)  # upstream RandomEliteSelector, one coordinator""")
    # The standard skill_writeback switch does not normally guard automatic planner shelving.
    replace_once(g / "experience/library_save.py",
        "    planners = run_planners(run_dir, _results_by_program(run_dir))",
        """    if load_manifest(run_dir).get("launch", {}).get("skill_writeback") is False:
        return None  # frozen isolated search, no local library updates
    planners = run_planners(run_dir, _results_by_program(run_dir))""")
    # finalize_evolution.py runs from a read-only snapshot. Keep the optional local
    # export inside the private final folder, downstream of the official scores.
    replace_once(repo / "scripts/finalize_evolution.py",
                 "record_result(args.run_dir, ROOT)",
                 "record_result(args.run_dir, args.run_dir.resolve() / 'final' / 'catalogue')")
    # Remove references to unavailable helpers and unavailable subgoal labels in BOTH arms.
    parts = g / "evolution/mutation_parts.py"
    replace_once(parts,
        '''            + "stage timelines, verified subgoals per episode), then fix that stage end to "
            "end: you may change several functions, and prefer the vendored skills in skills/ "
            f"(see {self._skills_entry(context_dir)}) over hand-written geometry; keep the "''',
        '''            + "stage timelines, episode outcomes), then fix that stage end to "
            "end. You may change several functions. Keep the "''')
    replace_once(parts, "verified subgoals per episode from your trials",
                        "observable evidence per episode from your trials")
    replace_once(parts, "plus the advertised qd-lib, qd-video and qd-capability helpers ",
                        "plus the advertised qd-video helper ")
    # A two-scene pilot has no episode 3. Use a valid single-index syntax for every run.
    replace_once(parts, "{QD_TRY} --episodes 0,3" + chr(96), "{QD_TRY} --episodes 0" + chr(96))


def get_splits(task):
    return {**{k: [int(row["seed"]) for row in task["seed_protocol"][k]] for k in SPLITS},
            "scratch": list(task.get("scratch_seeds", []))}


def check_splits(splits):
    all_seeds = [s for rows in splits.values() for s in rows]
    check(all(splits[k] for k in SPLITS), "empty primary split")
    check(len(set(all_seeds)) == len(all_seeds), "duplicate/overlapping scenario seeds")


def task_for_run(repo, args):
    check(re.fullmatch(r"[a-z0-9_]+", args.task_dir), "invalid task directory")
    folder = repo / "tasks/maniskill" / args.task_dir
    check(folder.resolve() == folder, "task must live in private clone")
    task_json = folder / "task.json"
    task = read(task_json)
    spec = task["simulator_task"]
    check(spec["simulator"] == "maniskill" and spec["robot"] in {"panda_wristcam", "panda"},
          "task binding")
    check(spec["depth"] and spec["control_freq"] == 20, "expected Panda RGB-D at 20 Hz")
    check(spec["horizon"] == spec["env_kwargs"]["max_episode_steps"], "inconsistent horizon")
    check(not (folder / "demos/DEMOS.md").exists(), "human demonstrations would enter mutation")
    check(not (folder / "PINNED.md").exists() or args.pilot, "unexpected task-specific hints")
    splits = get_splits(task)
    check_splits(splits)
    if args.pilot:
        base = args.pilot_seed
        planned = {name: [base + i * 10, base + i * 10 + 1] for i, name in enumerate(SPLITS)}
        planned["scratch"] = list(range(base + 30, base + 34))
        check_splits(planned)
        if splits != planned:
            check(not set(sum(planned.values(), [])).intersection(sum(splits.values(), [])),
                  "pilot would overlap official scenes")
            for key in SPLITS:
                task["seed_protocol"][key] = [{"seed": s} for s in planned[key]]
            task["seed_protocol"]["version"] = f"imagination-pilot-{args.task_dir}-{base}-v1"
            task["scratch_seeds"] = planned["scratch"]
            task_json.write_text(json.dumps(task, indent=1) + "\n")
        check(get_splits(read(task_json)) == planned, "pilot seed assignment")
    else:
        check(not task["seed_protocol"]["version"].startswith("imagination-pilot"), "pilot clone")
        check([len(splits[k]) for k in SPLITS] == [10, 10, 20], "expected 10/10/20 scenes")
        check(args.task_dir not in {"stack_cube", "stack_pyramid"}, "use --pilot for warm-ups")
    return task


def make_configs(repo, args, task):
    home = repo.parent
    queue = home / "queue"
    profile = yaml.safe_load(BASE.read_text())
    parallel = min(args.parallel, len(task["seed_protocol"]["development"]))
    pool = dict(backend="local", ssh_host="local", mirror=str(repo),
                queue=str(queue), queue_root=str(queue), snapshot_root=str(queue / "snapshots"),
                allow_local_compute=True, job_description_prefix="gigaevo-robotics",
                worker_python=args.worker_python, simulators=["maniskill"],
                motion_every=5, resource_benchmark={"candidates": [parallel]})
    pool["worker_env"] = dict(
        RUNNER="gigaevo_robotics.evaluation.episode:run_episode",
        VK_ICD_FILENAMES="/usr/share/vulkan/icd.d/lvp_icd.json",
        __EGL_VENDOR_LIBRARY_FILENAMES="/usr/share/glvnd/egl_vendor.d/50_mesa.json",
        OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="2", LP_NUM_THREADS="4",
        GIGAEVO_VIDEO="all", GIGAEVO_VIDEO_STRIDE="1")
    limits = dict(max_jobs=1, parallel_episodes=parallel, idle_exit_s=7200, job_max_s=30000)
    pool.update(limits)
    profile.update(task=task["simulator_task"]["task_id"], task_dir_name=args.task_dir,
                   robot=task["simulator_task"]["robot"],
                   pool=limits, mutants=args.mutants, smoke=bool(args.pilot))
    if args.allow_no_subgoals:
        profile["allow_no_subgoals"] = True
    profile["coding_agent"].update(executable=args.codex, container_image=args.image)
    profile["overrides"].extend([
        "coding_agent.extra_args=" + repr(EXTRA_ARGS),
        f"archive_selector.seed={args.seed}",
        f"+islands.0.elite_selector.seed={args.seed + 1}",
        f"+evolution_strategy.gate_seed={args.seed + 2}",
        f"mutation_operator.workspace_root={os.environ['STUDY_SCRATCH']}",
        f"mutation_operator.interactive.max_calls={args.trial_calls}",
        f"mutation_operator.interactive.max_episodes_per_call={args.trial_episodes}",
        f"mutation_operator.interactive.agent_timeout_s={args.agent_timeout}",
        f"coding_agent.timeout_s={args.agent_timeout}",
    ])
    return profile, pool


def new_registry(home):
    from gigaevo_robotics.registry import Registry, materialize

    folder = home / "registry"
    check(folder.resolve() == folder, "symlinked registry")
    reg = Registry(folder)
    if reg.head() is None:
        reg.commit("imagination-empty", "profile-setup", None, [], note="Empty search K0")
    check(reg.head() == 0 and not reg.members(0) and reg.verify_manifest(0), "K0 must be empty")
    dest = materialize(reg, 0)
    check([f.name for f in dest.rglob("*") if f.is_file()] == [".snapshot.json"],
          "foreign files in K0")
    return read(dest / ".snapshot.json")


def compose(repo, profile_path):
    """Follow launcher.command then run_evolution.build_command, without running anything."""
    from hydra import initialize_config_dir, compose as hydra_compose
    from gigaevo_robotics.launcher import command, profile, resources
    from gigaevo_robotics.embeddings import preflight_placement
    from gigaevo_robotics.evaluation.pool import PoolConfig
    from gigaevo.config import validation
    from gigaevo.config.resolvers import register_resolvers
    from tempfile import TemporaryDirectory
    import runpy
    loaded = profile.load_profile_file(profile_path)
    prof = loaded.prof
    pool = resources.load_template(repo, loaded)
    PoolConfig(**resources.merged_pool(prof, pool))
    overrides = command.coordinator_overrides(prof, repo, pool, (), False)
    ok, detail = preflight_placement(repo, overrides)
    check(ok and detail.startswith("embedding channels explicitly disabled"), detail)
    build = runpy.run_path(str(repo / "scripts/run_evolution.py"))["build_command"]
    with TemporaryDirectory(prefix="profile-", dir=repo.parent) as tmp:
        tmp = Path(tmp)
        task = tmp / prof.data["task_dir_name"]
        task.mkdir()
        (task / "task.yaml").touch()  # only the path matters to build_command
        cmd = build(task, tmp / "run", overrides)
        register_resolvers()
        with initialize_config_dir(version_base=None, config_dir=str(repo / CORE / "config")):
            cfg = hydra_compose(config_name="config", overrides=cmd[2:])
        for name in ("memory_pipeline_compat", "memory_v2_scope", "archive_gate_pipeline_compat",
                     "program_format_pipeline_compat", "paired_selector_pipeline_compat",
                     "algorithm_requirements"):
            getattr(validation, "validate_" + name)(cfg)
    return cfg, overrides


def resolved(cfg, profile):
    """Read only configuration nodes, never resolve the object-constructing ref: nodes."""
    from gigaevo_robotics.contracts.coding_agent import CodingAgentConfig
    from omegaconf import OmegaConf

    def plain(node):
        return OmegaConf.to_container(node, resolve=True)

    k = profile["knowledge"]
    check(all(k[q] is False for q in (
        "skills", "skill_access", "library", "library_search", "include_unpublished", "writeback"
    )) and k["exchange"]["enabled"] is False, "knowledge channels")
    check((k["mode"], k["snapshot"], k["starting_bank"], k["seed_insights"])
          == ("frozen", "K0", "none", "none"), "knowledge source")
    check(profile["seed"] == {"recipe": "fixed", "dir": "tasks/maniskill/seed_planner"},
          "fixed seed")
    check((profile["services"], profile["arena"], profile["phase_cutoff"],
           profile["visual_analysis"], profile["dev_extension"]) == (False,) * 5, "extra services")
    check(profile["mode"] == "isolated" and profile["diagnosis"] is True, "search mode")
    a, m, e = cfg.coding_agent, cfg.mutation_operator, cfg.evolution_strategy
    CodingAgentConfig.model_validate(plain(a))
    check((a.provider, a.model, a.effort, a.confinement, a.auth_mode) ==
          ("codex", MODEL, "medium", "linux-docker", "subscription"), "agent identity")
    check(a.isolate_user_config and not m.allow_unconfined_read_providers, "agent confinement")
    check(list(a.extra_args) == EXTRA_ARGS, "subagent and web flags")
    check(cfg.feedback.mode == m.feedback.mode == "strict", "feedback mode")
    check(cfg.evaluation.required_sandbox == m.required_sandbox == "landlock+seccomp", "sandbox")
    check(cfg.evolution_engine.fitness_threshold is None, "early stopping enabled")
    check(cfg.stopper._target_.endswith(".MaxMutantsStopper") and
          cfg.stopper.max_mutants == profile["mutants"], "stopper")
    check(cfg.max_in_flight == a.concurrency == a.slots_per_run == cfg.num_parents == 1,
          "one producer and one mutable parent required")
    check(e._target_.endswith(".AuditedMapElites") and e.paired_gate and
          [i.island_id for i in cfg.islands] == ["main", "novelty"], "search strategy")
    check((e.main_parent_share, e.novelty_mixed_probability, e.same_accept_probability,
           e.next_tolerance, cfg.archive_selector.tie_accept_probability) ==
          (.8, .2, .3, .2, .3), "changed paired gate or neutral drift")
    check(not e.enable_migration and list(e.mutant_router.order) == ["main", "novelty"]
          and cfg.islands[0].elite_selector.tournament_size == 4
          and [i.max_size for i in cfg.islands] == [75, 16]
          and cfg.main_behavior_space.dynamic and cfg.novelty_behavior_space.dynamic,
          "changed archive routing or capacity")
    check(cfg.program_storage._target_.endswith(".DiskProgramStorage") and
          cfg.archive_storage_factory._target_.endswith(".DiskArchiveStorageFactory"),
          "disk storage required")
    check(cfg.pipeline.id == "robotics" and not cfg.pipeline.reads_external_memory and
          cfg.pipeline_builder._target_.endswith(".RoboticsPipelineBuilder"), "pipeline")
    check(cfg.evaluation_client._target_.endswith(".SshQueueClient") and
          cfg.evaluation_client.host == "local", "real local simulator queue required")
    check(cfg.memory.provider._target_.endswith(".NullMemoryProvider") and
          not cfg.memory.write.enabled and not cfg.memory.capabilities.read and
          not cfg.memory.capabilities.write and cfg.llm is None and
          cfg.pre_step_hook is None and cfg.post_step_hook is None, "memory/LLM")
    check(m.insights is None and not m.library and not m.library_search
          and not m.capabilities.enabled and not m.stall.enabled and not m.visual_analysis.enabled
          and m.knowledge_mode == "frozen" and "experience" not in m, "mutation helpers")
    check(m.interactive.enabled and m.diagnosis.enabled and m.diagnosis.images == "auto"
          and not m.arena.enabled and m.history_limit == 5, "ordinary mutation tools")
    check("bootstrap" not in cfg and cfg.evaluation.recheck.enabled, "evaluation policy")
    seeds = [cfg.archive_selector.seed, cfg.islands[0].elite_selector.seed, e.gate_seed, e.gate_seed+1]
    check(seeds == list(range(seeds[0], seeds[0]+4)), "unexpected search seeds")
    return {
        "agent": plain(a), "pipeline": cfg.pipeline_builder._target_, "memory": plain(cfg.memory),
        "visual_analysis": m.visual_analysis.enabled, "insights": m.insights,
        "library": m.library, "library_search": m.library_search, "knowledge": k,
        "services": profile["services"], "capabilities": m.capabilities.enabled,
        "phase_cutoff": profile["phase_cutoff"], "feedback": m.feedback.mode,
        "sandbox": m.required_sandbox, "interactive": plain(m.interactive),
        "history_limit": m.history_limit, "diagnosis": plain(m.diagnosis),
        "evaluation": plain(cfg.evaluation), "stopper": plain(cfg.stopper),
        "fitness_threshold": cfg.evolution_engine.fitness_threshold,
        "max_in_flight": cfg.max_in_flight, "consecutive_no_child_limit": cfg.max_consecutive_mutation_failures,
        "seeds": dict(zip(("archive_tie", "main_tournament", "paired_gate", "python_random"), seeds)),
        "algorithm": e._target_, "paired_gate": e.paired_gate, "main_share": e.main_parent_share,
        "islands": [dict(id=i.island_id, selector=i.elite_selector._target_,
                         resolution=list(cfg[i.island_id+"_behavior_space"].resolutions))
                    for i in cfg.islands],
        "fitness_keys": list(cfg.robotics_selection_keys),
        "behavior_keys": list(cfg.robotics_behavior_keys),
        "arena": m.arena.enabled, "stall": m.stall.enabled,
    }


def verify_run(run):
    from omegaconf import OmegaConf
    from gigaevo_robotics.runs.manifest import load_manifest
    run = run.resolve()
    repo = run.parent.parent
    home = repo.parent
    expected = read(home / "profile_audit.json")
    profile = yaml.safe_load((repo / PROFILE).read_text())
    check(sha(repo / PROFILE) == expected["profile_sha256"], "launcher profile changed")
    check(sha(repo / POOL) == expected["pool_sha256"], "pool template changed")
    check(sha(run / "profile.yaml") == expected["profile_sha256"], "run profile changed")
    manifest = load_manifest(run)
    cfg = OmegaConf.load(run / ".hydra/config.yaml")
    actual = resolved(cfg, profile)
    check(actual == expected["resolved"], "actual search differs from checked configuration")
    check(manifest["library"]["enabled"] is False and
          manifest["launch"]["skill_writeback"] is False and
          manifest["embedding_placement"]["configurations"] == [], "runtime knowledge")
    snap = read(run / "experience/snapshot.json")
    check(snap["members"] in ([], {}) and snap["snapshot_id"] == "K0" and
          snap["manifest_sha256"] == expected["registry"]["manifest_sha256"],
          "wrong knowledge snapshot")
    folder = run / "problem" / profile["task_dir_name"]
    check(Path(cfg.run_dir).resolve() == run and Path(cfg.problem.dir).resolve() == folder
          and Path(cfg.program_storage.config.root_dir).resolve() == run / "storage"
          and Path(cfg.evolution_strategy.audit_path).resolve() == run / "archive_events.jsonl"
          and Path(cfg.memory_bank_dir).resolve() == run / "memory_bank"
          and Path(cfg.mutation_operator.workspace_root).resolve() == Path(os.environ["STUDY_SCRATCH"])
          == home.parent / "sc" / (home / "sandbox-id.txt").read_text().strip(),
          "unexpected storage, archive, or agent path")
    split = read(folder / "seed_protocol.json")
    check(all([ep["seed"] for ep in split[name]] == expected["splits"][name] for name in SPLITS),
          "runtime split mismatch")
    from gigaevo_robotics.evolution.problem import load_task
    packages = list(load_task(folder).seed_packages().values())
    check(len(packages) == 1 and packages[0].sha256 == expected["seed_package_sha256"],
          "unexpected initial program")
    pool = yaml.safe_load((run / "pool.yaml").read_text())
    check(Path(pool["queue"]).resolve() == home / "queue" / run.name and
          Path(cfg.evaluation_client.remote_root).resolve() == home / "queue" / run.name and
          Path(pool["knowledge_root"]).resolve().is_relative_to(home / "queue") and
          Path(pool["mirror"]).resolve().is_relative_to(home / "queue"),
          "external queue or knowledge")
    check(pool["backend"] == pool["ssh_host"] == "local" and pool["max_jobs"] == 1
          and not pool.get("services_config")
          and pool["worker_env"]["GIGAEVO_ENABLE_MODEL_GATEWAY"] == "0",
          "unexpected compute backend or runtime services")
    check(pool["worker_env"]["GIGAEVO_PHASE_CUTOFF"] == "0", "worker cutoff")
    check(pool["worker_env"]["GIGAEVO_VIDEO"] == "all" and
          pool["worker_env"]["GIGAEVO_VIDEO_STRIDE"] == "1", "missing full videos")
    check(Path(read(run/"knowledge_source.json")["registry_root"]) == home / "registry",
          "registry path")
    check(not (run / "memory_bank/cards.json").exists(), "memory bank populated")
    return {"ok": True, "run": run.name, "config_sha256": sha(run/".hydra/config.yaml"),
            "resolved": actual, "splits": expected["splits"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-run", type=Path)
    parser.add_argument("--task-dir")
    parser.add_argument("--mutants", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--image")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--pilot-seed", type=int, default=990100)
    parser.add_argument("--allow-no-subgoals", action="store_true")
    parser.add_argument("--parallel", type=int, default=5)
    parser.add_argument("--agent-timeout", type=int, default=900)
    parser.add_argument("--trial-calls", type=int, default=4)
    parser.add_argument("--trial-episodes", type=int, default=3)
    parser.add_argument("--worker-python", default=os.environ.get("MS_PYTHON"))
    parser.add_argument("--codex")
    args = parser.parse_args()
    repo = args.verify_run.resolve().parent.parent if args.verify_run else Path.cwd().resolve()
    home = repo.parent
    sys.path[:0] = [str(repo / "src"), str(repo / CORE)]
    if args.verify_run:
        print(json.dumps(verify_run(args.verify_run), indent=2))
        return
    upstream = Path(os.environ["GIGAEVO_HOME"]).resolve()
    check(repo.name == "repo" and (repo / ".git").is_dir() and not repo.is_relative_to(upstream),
          "run only from a new private clone outside GIGAEVO_HOME")
    check((repo / "scripts/gigaevo_pin.txt").read_text().strip() == PIN, "unsupported GigaEvo pin")
    check(not list((repo / "runs").glob("*/run.json")), "refusing to alter a used checkout")
    check(args.task_dir and args.mutants and args.mutants > 0 and args.image, "required arguments")
    check(args.seed is not None and 0 <= args.seed < 2**32-3, "invalid seed")
    check(min(args.parallel, args.agent_timeout, args.trial_calls, args.trial_episodes) > 0,
          "positive limits required")
    args.codex = args.codex or str(upstream / "tools/codex/bin/codex")
    check(args.worker_python and Path(args.worker_python).is_file() and Path(args.codex).is_file(),
          "missing worker interpreter or Codex executable")
    task = task_for_run(repo, args)
    profile, pool = make_configs(repo, args, task)
    for path, obj in ((repo / PROFILE, profile), (repo / POOL, pool)):
        content = yaml.safe_dump(obj, sort_keys=False)
        if path.exists():
            check(path.read_text() == content, f"refusing to overwrite {path}")
        else:
            path.write_text(content)
    apply_serial_profile(repo)
    cfg, overrides = compose(repo, repo / PROFILE)
    projection = resolved(cfg, profile)
    from gigaevo_robotics.contracts.genome import PackageSnapshot
    initial = PackageSnapshot.from_directory(repo / profile["seed"]["dir"])
    check(set(initial.files) == {"main.py", "embodiment.py"}, "unexpected files in seed")
    audit = {
        "schema": "imagination.giga.profile/1", "pilot": args.pilot, "task": profile["task"],
        "splits": get_splits(task), "task_sha256": sha(repo / "tasks/maniskill" / args.task_dir / "task.json"),
        "seed_package_sha256": initial.sha256, "profile_sha256": sha(repo / PROFILE),
        "pool_sha256": sha(repo / POOL), "resolved": projection, "registry": new_registry(home),
        "launcher_overrides": overrides, "gigaevo_core": PIN,
    }
    put(home / "profile_audit.json", audit)
    print(json.dumps(dict(profile=str(repo / PROFILE), audit=str(home / "profile_audit.json"),
                          task=profile["task"], mutants=args.mutants, pilot=args.pilot,
                          parallel=pool["parallel_episodes"], registry=str(home / "registry"))))


if __name__ == "__main__":
    main()
