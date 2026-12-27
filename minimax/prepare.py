"""Build a source overlay for a single recorded search. Never launch a search or modify the input checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from extension.profile_giga import apply_serial_profile

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "extension"
GUIDE_SHA256 = "1e574f356716ad55612247ffb7bbccbcdb484ad96599d63c7dca1af186b1fab7"


def load(name):
    return json.loads((ROOT / "configs" / name).read_text(encoding="utf-8"))


def normalized(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="unmodified GigaEvo-Robotics source root")
    parser.add_argument("--run", required=True, help="run key from data/searches.csv")
    parser.add_argument("--out", required=True, type=Path, help="new directory outside the input checkout")
    parser.add_argument("--guide", type=Path, help="original ref-en.txt for the startup prompt writer (G)")
    args = parser.parse_args()
    choices = load("searches.json")
    if args.run not in choices:
        parser.error("Unknown run. Use the full run key in data/searches.csv.")
    entry = choices[args.run]
    cfg = entry["settings"]
    origin = args.source.resolve(strict=True)
    destination = args.out.absolute()
    if destination.exists() or destination.is_symlink() or destination.resolve().is_relative_to(origin):
        parser.error("Choose a new directory outside the input checkout.")
    env = dict(os.environ)
    env.pop("PYTHONOPTIMIZE", None)
    if cfg["arm"] == "G":
        if args.guide is None or hashlib.sha256(args.guide.read_bytes()).hexdigest() != GUIDE_SHA256:
            parser.error("G requires the registered MiniMax prompt guide. See extension/README.md.")
        env["H3_GUIDE"] = str(args.guide.resolve())
    paths = load("upstream.json")
    inputs = {}
    for name, signed in paths.items():
        if name.endswith("maniskill/probe.py") and cfg["task"] != "pull_cube_tool":
            continue
        path = origin / name
        if not path.resolve().is_relative_to(origin) or Path(name).is_absolute() or ".." in Path(name).parts:
            parser.error("Unexpected checkout path.")
        payload = normalized(path)
        if hashlib.sha256(payload).hexdigest() != signed:
            parser.error(f"Source differs from the recorded version at {name}.")
        inputs[name] = payload
    destination.mkdir()
    destination = destination.resolve()
    env["L"] = str(destination)
    repo = destination / "repo"
    for name, payload in inputs.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    settings = destination / "settings.json"
    settings.write_bytes((json.dumps(cfg, indent=2, sort_keys=True) + "\n").encode())

    def run(file, *arguments):
        command = [sys.executable, "-B", "-X", "utf8", str(SOURCE / file), *map(str, arguments)]
        subprocess.run(command, cwd=repo, env=env, check=True)

    if cfg["task"] == "pull_cube_tool":
        run("task_setup.py", "install", repo)
    run("render_sync.py", "install", repo, "--width", cfg["width"], "--height", cfg["height"])
    run(entry["phase"].lower() + "/attach.py", settings)
    apply_serial_profile(repo)
    output = {}
    expected = load("overlays.json")[args.run]
    omitted = {"src/gigaevo_robotics/" + name for name in (
        "coding_agents/linux_container.py", "coding_agents/seatbelt_home.py", "runs/workspace.py")}
    if cfg["arm"] in ("C", "D"):
        omitted.add("src/gigaevo_robotics/evolution/h3-ref-en.txt")
    adapted = {"src/gigaevo_robotics/evaluation/render_sync.py", "src/gigaevo_robotics/evolution/h3_generate.py"}
    for path in sorted(repo.rglob("*")):
        if path.is_file():
            contents = normalized(path)
            if path.suffix == ".py":
                compile(contents, path.name, "exec")
            path.write_bytes(contents)
            name = path.relative_to(repo).as_posix()
            output[name] = hashlib.sha256(contents).hexdigest()
            # Compare with the abbreviated Git blob IDs in the archived changes.patch files.
            header = f"blob {len(contents)}".encode() + bytes([0])
            blob_id = hashlib.sha1(header + contents, usedforsecurity=False).hexdigest()
            if name not in adapted and not blob_id.startswith(expected[name]):
                raise ValueError(f"Historical source mismatch at {name}")
    if set(expected) - omitted != set(output):
        raise ValueError("Unexpected overlay contents")
    (destination / "overlay.json").write_bytes((json.dumps(output, indent=2) + "\n").encode())
    print(f"Prepared {len(output)} files for {args.run}. Verified {len(output)-len(adapted)} original blob "
          f"prefixes and compiled Python sources. No search was started.")


if __name__ == "__main__":
    main()
