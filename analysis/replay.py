"""Replay a selected program in a new local development episode.

Call from Linux with the installed ManiSkill Python. No evolution, fal, model
or held-out evaluation. All outputs live in a new path supplied by the caller.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

STUDY = Path(__file__).resolve().parents[1]
UPSTREAM_TREE = "a4892570d89c844f0f46d1aff04f50b15b3f08a0"


def load(path):
    return json.loads(path.read_bytes())


def require(test, msg):
    if not test:
        raise ValueError(msg)


def replay(args, repo, package, info):
    from gigaevo_robotics.contracts.evaluation import EpisodeSpec, EvaluationJob, EvaluationRequest, SimulatorTask, Split
    from gigaevo_robotics.contracts.genome import PackageSnapshot
    from gigaevo_robotics.evaluation.worker import evaluate_job
    import gigaevo_robotics

    require(Path(gigaevo_robotics.__file__).resolve().is_relative_to(repo), "Wrong worker import")
    manifest = load(repo / "tasks/maniskill" / info["task"] / "task.json")
    task = SimulatorTask.model_validate(manifest["simulator_task"])
    require(task.sha256 == info["simulator_config_sha256"], "Mismatched simulator task")
    selected = PackageSnapshot.from_directory(package)
    require(selected.sha256 == info["sha256"], "Mismatched selected program")
    spec, = [EpisodeSpec.model_validate(x) for x in manifest["seed_protocol"]["development"]
             if x["seed"] == args.scene]
    request = EvaluationRequest(candidate_sha256=selected.sha256, task_id=task.task_id,
                                split=Split.DEVELOPMENT, episodes=(spec,),
                                simulator_config_sha256=task.sha256, evaluator_version="development-replay/1",
                                protocol_version=manifest["seed_protocol"]["version"])
    job = EvaluationJob(task=task, package=selected, request=request, submitted_at=time.time(),
                        phase_budget_steps=0)
    args.out.mkdir(parents=True, exist_ok=False)
    result = evaluate_job(job=job, runner="gigaevo_robotics.evaluation.episode:run_episode",
                          work_dir=args.out / "work" / request.request_id, parallel=1,
                          uri_root=args.out, episode_retries=0, snapshot_id=UPSTREAM_TREE)
    body = result.model_dump(mode="json")
    (args.out / "result.json").write_text(json.dumps(body, indent=2) + "\n")
    if body["status"] != "completed":
        problems = [e["outcome"] for e in body["episodes"]]
        raise RuntimeError(f"Evaluation returned {problems}. Check {args.out}/result.json")
    episode, = body["episodes"]
    require(episode["diagnostics"].get("sandbox") == "landlock+seccomp", "Unexpected isolation")
    require(episode["episode"]["seed"] == args.scene and episode["outcome"] in ("success", "task_failure"),
            "Incomplete development episode")
    print(args.run, task.env_name, args.scene, episode["outcome"], "steps", episode["steps"], flush=True)
    for artifact in episode["artifact_uris"]:
        if artifact.endswith("/rollout.mp4"):
            print(args.out / artifact)


def prepare(args, base, repo):
    """Build only the public task adapter and the matching simulator recorder."""
    import imageio_ffmpeg

    source = base / "repo"
    tree = sp.check_output(["git", "-C", str(source), "rev-parse", "HEAD^{tree}"], text=True).strip()
    require(tree == UPSTREAM_TREE, "Use the pinned GigaEvo-Robotics checkout")
    sp.run(["git", "clone", "-q", "--local", "--no-hardlinks", str(source), str(repo)], check=True)
    require(sp.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=repo, text=True).strip() == tree,
            "The clone and checkout differ")
    bin_dir = repo.parent / "bin"
    bin_dir.mkdir()
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    (bin_dir / "ffmpeg").symlink_to(ffmpeg)
    home = repo.parent / "home"
    home.mkdir()
    env = {k: os.environ[k] for k in ("LANG", "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES", "TZ") if k in os.environ}
    env.update(HOME=str(home), PATH=f"{bin_dir}:{Path(sys.executable).parent}:/usr/local/bin:/usr/bin:/bin",
               PYTHONPATH=f"{repo}/src:{repo}/third_party/gigaevo-core", PYTHONDONTWRITEBYTECODE="1",
               L=str(repo.parent), FFMPEG_EXE=ffmpeg, GIGAEVO_SANDBOX="required", GIGAEVO_PHASE_CUTOFF="0",
               GIGAEVO_COMPUTE_AUTHORIZED="1", GIGAEVO_ENABLE_MODEL_GATEWAY="0", GIGAEVO_VIDEO="all", GIGAEVO_VIDEO_STRIDE="1",
               GIGAEVO_MOTION_EVERY="5", VK_ICD_FILENAMES="/usr/share/vulkan/icd.d/lvp_icd.json",
               __EGL_VENDOR_LIBRARY_FILENAMES="/usr/share/glvnd/egl_vendor.d/50_mesa.json",
               OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", OMP_NUM_THREADS="2", LP_NUM_THREADS="4")
    def run(file, *parts):
        sp.run([sys.executable, "-B", str(STUDY / file), *map(str, parts)], cwd=repo, env=env, check=True)
    if args.run.startswith("tool"):
        run("src/task_setup.py", "install", repo)
    run("src/render_sync.py", "install", repo, "--width", 960, "--height", 544)
    run("analysis/replay.py", "--run", args.run, "--scene", args.scene, "--out", args.out, "--worker")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="Run identifier from data/public/searches.csv")
    parser.add_argument("--scene", required=True, type=int, help="7100–7109 or 8100–8109, development only")
    parser.add_argument("--out", required=True, type=Path, help="Fresh, separate directory")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    require(sys.platform == "linux" and os.getuid() != 0, "Use an ordinary Linux user")
    require(re.fullmatch(r"(?:peg|tool)0[123][AK]", args.run), "Unknown run")
    start = 7100 if args.run.startswith("peg") else 8100
    require(start <= args.scene < start + 10, "Choose a development scene")
    args.out = args.out.resolve()
    require(not args.out.exists() and not args.out.is_relative_to(STUDY), "Use a fresh output outside the study")
    package = STUDY / "programs" / args.run
    info = load(STUDY / "programs/index.json")[args.run]
    require(info["task"] == load(STUDY / "configs/runs" / (args.run + ".json"))["task"], "Task mismatch")
    if args.worker:
        replay(args, Path.cwd().resolve(), package, info)
    else:
        base = Path(os.environ.get("GIGAEVO_HOME", Path.home() / "projects/GigaEvo-Robotics")).resolve()
        with tempfile.TemporaryDirectory(prefix="gigaevo-replay-") as work:
            prepare(args, base, Path(work) / "repo")


if __name__ == "__main__":
    main()
