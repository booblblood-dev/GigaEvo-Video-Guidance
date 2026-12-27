"""Independent PullCubeTool transfer test. No search, language models or network.

Requires the installed ManiSkill worker environment and a private Linux output path.
Run 'freeze' exactly once in the original working tree before any jobs. Published
replications start at 'evaluate' with the already recorded study plan.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess as sp
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PLAN = HERE / "protocol.json"
TREE = "a4892570d89c844f0f46d1aff04f50b15b3f08a0"
TASK = "pull_cube_tool"
N = 100
ORDER = ("tool01K", "tool01A", "tool02A", "tool02K", "tool03K", "tool03A")
VERSION = "pull-cube-tool-transfer-100/1"
SOURCE = 20261224


def now():
    return datetime.now(timezone.utc).isoformat()


def js(p):
    return json.loads(p.read_bytes())


def rows(p):
    with p.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def once(p, obj):
    data = obj if isinstance(obj, bytes) else (json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True)+"\n").encode()
    if p.exists():
        if p.read_bytes() != data:
            raise RuntimeError(f"Different content at {p}")
    else:
        with p.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())


def configuration():
    seeds = random.Random(SOURCE).sample(range(10_000_000, 2**31 - 1), N)
    assert len(set(seeds)) == N and min(seeds) >= 10_000_000
    catalog = js(ROOT / "programs/index.json")
    original = {x["id"]: x for x in rows(ROOT/"data/public/searches.csv") if x["task"] == TASK}
    assert set(original) == set(ORDER)
    hashes = {}
    files = [Path("transfer/run.py"), Path("programs/index.json"), Path("src/task_setup.py"),
             Path("src/render_sync.py"), Path("checks/render_media.py"), Path("data/public/searches.csv"),
             Path("data/public/episodes.csv"), Path("data/public/final_episodes.csv"),
             Path("data/preregistration.json")]
    files += [z.relative_to(ROOT) for z in (ROOT / "configs" / TASK).iterdir() if z.is_file()]
    for tag in ORDER:
        info = catalog[tag]
        assert info["seed"] == int(original[tag]["seed"]) and info["task"] == TASK
        assert info["sha256"] == original[tag]["selected_sha256"]
        hashes[tag] = info
        files += [z.relative_to(ROOT) for z in (ROOT / "programs" / tag).rglob("*") if z.is_file()]
    assert len({q["sha256"] for q in hashes.values()}) == 6
    assert len({q["simulator_config_sha256"] for q in hashes.values()}) == 1
    for f in ("episodes", "responses", "final_episodes"):
        assert not set(seeds).intersection(int(x["scene"]) for x in rows(ROOT/f"data/public/{f}.csv"))
    return dict(protocol=VERSION, environment="PullCubeTool-v1", original_tree=TREE,
                random_draw="CPython random.Random(20261224).sample(range(10000000, 2147483647), 100)",
                scenes=seeds, order=list(ORDER), programs=hashes, parallel=10, control_hz=20,
                horizon=100, resolution=[960,544], fps=24, evaluation_split="heldout", episode_retries=0,
                files={str(f): digest(ROOT/f) for f in sorted(files)},
                unit="A fresh scene paired across all six fixed programs. Same three historical search pairs.",
                primary="Official success rate difference, Kling minus standard, equally weighted across the three fixed pairs. All 100 common scenes. No program selection or changes.",
                uncertainty="Paired scene percentile bootstrap, retaining all six results for each draw. 20000 samples of 100 with replacement, Python random.Random(2026122401), linearly interpolated 2.5/97.5 percentiles. Conditional on the fixed programs.",
                secondary=["Per search pair and per scene success counts, coverage and joint outcomes.",
                           "Successful with tool contact during grasp, both with and without direct robot to cube contact. Denominator remains 300.",
                           "Equal halves sorted by initial horizontal distance to robot base, ties by seed. Preserve all scenes. Separately test distance >= 0.837575 m motivated by six farthest original scenes.",
                           "Time in sim seconds to success where both win and over all scenes capping failures at the 5 s horizon."],
                checks=["No overlap with any original study split or technical seed range.",
                        "Same initial RGB hash for every program for each seed. Different initial hashes across seeds.",
                        "Full task horizon on failure, synchronized RGB, sandbox required, zero model calls. Investigate infrastructure failures separately. Never silently drop a scene."])


def verify():
    expected = (HERE / "protocol.sha256").read_text().split()[0]
    assert digest(PLAN) == expected
    p = js(PLAN)
    original = configuration()
    assert p["design"] == original
    return original


def freeze():
    if PLAN.exists():
        raise FileExistsError("Use verify or evaluate with the existing protocol")
    cfg = configuration()
    checks = []
    for path in ["Imagination_AB/data/episodes.csv", "Imagination_CDG/data/episodes.csv",
                 "outputs/GigaEvo_next_steps/data/camera_projection.csv"]:
        src = ROOT.parent / path
        if not src.is_file():
            raise FileNotFoundError(src)
        field = "seed" if "projection" in path else "scene"
        old = {int(r[field]) for r in rows(src)}
        assert old.isdisjoint(cfg["scenes"])
        checks.append(dict(source=path, sha256=digest(src), unique=len(old), minimum=min(old),
                           maximum=max(old), overlap=0))
    once(PLAN, dict(created_utc=now(), design=cfg, prior_scene_inventory=checks,
                    technical_scenes="All earlier test, scratch, technical and pilot seeds < 10000000."))
    once(HERE/"protocol.sha256", (digest(PLAN)+"  protocol.json\n").encode())
    verify()
    print("LOCKED", digest(PLAN), "100 scenes x 6 packages", flush=True)


def event(work, kind, **kwargs):
    record = dict(utc=now(), event=kind, **kwargs)
    with (work/"journal.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True)+"\n")
        f.flush()
        os.fsync(f.fileno())
    print(record["utc"], kind, *(str(v) for v in kwargs.values()), flush=True)


def prepare(work, resume):
    import imageio_ffmpeg
    verify()
    origin = Path(os.environ.get("GIGAEVO_HOME", Path.home()/"projects/GigaEvo-Robotics")).resolve()
    src = origin/"repo"
    repo = work/"repo"
    assert not work.is_relative_to(ROOT) and not work.is_relative_to(origin)
    assert not work.is_relative_to("/mnt") and not ROOT.is_relative_to(work)
    if resume:
        assert (work/"ready.json").is_file() and not (work/"done.json").exists()
    else:
        work.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (work/"evaluation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        once(work/"protocol.json", PLAN.read_bytes())
        bin_dir = work/"bin"
        home = work/"home"
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        env = dict(LANG="C.UTF-8", TZ="UTC", HOME=str(home), L=str(work),
            PATH=f"{bin_dir}:{Path(sys.executable).parent}:/usr/local/bin:/usr/bin:/bin",
            PYTHONPATH=f"{repo}/src:{repo}/third_party/gigaevo-core", PYTHONDONTWRITEBYTECODE="1",
            FFMPEG_EXE=ffmpeg, GIGAEVO_SANDBOX="required", GIGAEVO_PHASE_CUTOFF="0",
            GIGAEVO_COMPUTE_AUTHORIZED="1", GIGAEVO_ENABLE_MODEL_GATEWAY="0",
            GIGAEVO_VIDEO="all", GIGAEVO_VIDEO_STRIDE="1", GIGAEVO_MOTION_EVERY="5",
            VK_ICD_FILENAMES="/usr/share/vulkan/icd.d/lvp_icd.json",
            __EGL_VENDOR_LIBRARY_FILENAMES="/usr/share/glvnd/egl_vendor.d/50_mesa.json",
            OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", OMP_NUM_THREADS="2", LP_NUM_THREADS="4")
        def tree(folder):
            return sp.check_output(["git","-C",str(folder),"rev-parse","HEAD^{tree}"],text=True,env=env).strip()
        def execute(file, *args):
            sp.run([sys.executable,"-B",str(file),*map(str,args)], cwd=repo, env=env, check=True)
        if not resume:
            home.mkdir()
            bin_dir.mkdir()
            (bin_dir/"ffmpeg").symlink_to(ffmpeg)
            assert tree(src) == TREE
            sp.run(["git","clone","-q","--local","--no-hardlinks",str(src),str(repo)],check=True,env=env)
            assert tree(repo) == TREE
            execute(ROOT/"src/task_setup.py","install",repo)
            execute(ROOT/"src/render_sync.py","install",repo,"--width",960,"--height",544)
        assert tree(repo) == TREE and (bin_dir/"ffmpeg").resolve() == Path(ffmpeg).resolve()
        files = [z for folder in (repo/"src",repo/"tasks/maniskill"/TASK) for z in folder.rglob("*")
                 if z.is_file() and "__pycache__" not in z.parts]
        once(work/"ready.json",dict(protocol=digest(PLAN),tree=TREE,
             runtime={str(p.relative_to(repo)):digest(p) for p in sorted(files)}))
        execute(Path(__file__).resolve(),"_worker","--out",work)


def worker(work):
    import gigaevo_robotics
    from gigaevo_robotics.contracts.evaluation import EpisodeSpec, EvaluationJob, EvaluationRequest, SimulatorTask, Split
    from gigaevo_robotics.contracts.genome import PackageSnapshot
    from gigaevo_robotics.evaluation.worker import evaluate_job, cpu_groups
    assert Path(gigaevo_robotics.__file__).resolve().is_relative_to(work/"repo")
    assert js(work/"ready.json")["protocol"] == digest(PLAN) == digest(work/"protocol.json")
    cfg = verify()
    manifest = js(work/"repo"/"tasks/maniskill"/TASK/"task.json")
    task = SimulatorTask.model_validate(manifest["simulator_task"])
    assert task.horizon == 100 and task.control_freq == 20 and task.services is None
    assert task.env_name == cfg["environment"] and os.environ["GIGAEVO_ENABLE_MODEL_GATEWAY"] == "0"
    scenes = tuple(EpisodeSpec(seed=s) for s in cfg["scenes"])
    cpus = cpu_groups(os.sched_getaffinity(0), cfg["parallel"])
    guard = threading.Lock()
    @contextlib.contextmanager
    def slot():
        with guard:
            mine = cpus.pop()
        try:
            yield mine
        finally:
            with guard:
                cpus.append(mine)
    jobs = {}
    for tag in cfg["order"]:
        item = cfg["programs"][tag]
        package = PackageSnapshot.from_directory(ROOT/"programs"/tag)
        assert item["sha256"] == package.sha256 and task.sha256 == item["simulator_config_sha256"]
        req = EvaluationRequest(candidate_sha256=package.sha256, task_id=task.task_id, split=Split.HELDOUT,
            episodes=scenes, simulator_config_sha256=task.sha256, evaluator_version=VERSION,
            protocol_version=VERSION)
        jobs[tag] = EvaluationJob(task=task,package=package,request=req,submitted_at=time.time(),phase_budget_steps=0)
    assert len({j.request.request_id for j in jobs.values()}) == 6
    event(work,"packages_checked",protocol=digest(PLAN),packages=len(jobs))
    for tag,job in jobs.items():
        folder = work/tag
        folder.mkdir(exist_ok=True)
        rid = job.request.request_id
        once(folder/"request.json",job.request.model_dump(mode="json"))
        dst = folder/"result.json"
        if not dst.exists():
            event(work,"start",tag=tag,request=rid)
            t0=time.monotonic()
            count=0
            def progress():
                nonlocal count
                count+=1
                if count%10 == 0:
                    event(work,"progress",tag=tag,completed_this_invocation=count,seconds=round(time.monotonic()-t0,3))
            result = evaluate_job(job=job, runner="gigaevo_robotics.evaluation.episode:run_episode",
                       work_dir=folder/"work"/rid, parallel=cfg["parallel"], uri_root=folder,
                       on_progress=progress, episode_retries=0, snapshot_id=TREE, slot=slot)
            data = result.model_dump(mode="json")
            if data["status"] != "completed":
                once(folder/"incomplete.json",data)
                raise RuntimeError(f"Incomplete run {tag}. Inspect checkpoints before any recovery.")
            once(dst,data)
            event(work,"completed",tag=tag,request=rid,elapsed_s=round(time.monotonic()-t0,4),sha256=digest(dst))
        data=js(dst)
        assert data["status"]=="completed" and data["candidate_sha256"]==job.request.candidate_sha256
        assert len(data["episodes"])==N and {e["episode"]["seed"] for e in data["episodes"]}==set(cfg["scenes"])
        for e in data["episodes"]:
            assert e["attempt"]==0 and e["outcome"] in ("success","task_failure")
            assert e["diagnostics"].get("sandbox")=="landlock+seccomp"
            assert e["diagnostics"].get("audit_hz")==100
            assert 0<e["steps"]<=100 and (e["steps"]==100 or e["outcome"]=="success")
            assert len([p for p in e["artifact_uris"] if p.endswith("/video.json")])==1
    once(work/"done.json",dict(protocol=digest(PLAN),results={tag:digest(work/tag/"result.json") for tag in ORDER}))
    event(work,"complete",episodes=600)


if __name__=="__main__":
    if not __debug__ or sys.platform!="linux" or os.getuid()==0:
        raise RuntimeError("Run as a regular Linux user with Python assertions enabled")
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=["freeze","verify","evaluate","resume","_worker"])
    p.add_argument("--out",type=Path)
    opt=p.parse_args()
    if opt.command=="freeze":
        freeze()
    elif opt.command=="verify":
        verify()
        print("Verified",digest(PLAN))
    else:
        if not opt.out or not opt.out.is_absolute():
            p.error("--out must be an absolute private Linux path")
        out=opt.out.resolve()
        if opt.command=="_worker":
            worker(out)
        else:
            prepare(out,opt.command=="resume")
