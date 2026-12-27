"""Post-study software test on the first development scene of each selected program.

This needs the simulator Python but no model, subscription or fal key. All
outputs, including the comparison report, live outside the research tree.
"""
import argparse
import json
from pathlib import Path
import subprocess as sp
import sys
import time

from compare import ROOT, TASKS, get, table


def reference(tag, info, scene):
    sample, = [e for e in table("responses")
               if e["id"] == tag and e["stage"] == "development" and e["scene"] == scene
               and e["step"] == info["step"] and e["candidate"] == info["sha256"]]
    return sample


def run(tag, info, folder):
    scene = 7100 if info["task"] == TASKS[0] else 8100
    ref = reference(tag, info, scene)
    out = folder / tag
    start = time.monotonic()
    sp.run([sys.executable, "-B", str(ROOT / "analysis/replay.py"), "--run", tag, "--scene", str(scene),
            "--out", str(out)], check=True)
    wall = time.monotonic()-start
    # Decode and verify the replay, including the RGB hashes and physical time vector.
    sp.run([sys.executable, "-B", str(ROOT / "checks/render_media.py"), str(out),
            "--out", str(out / "media-verification.json")], check=True)
    verified = get(out / "media-verification.json")
    assert verified["clips"] == 1 and not verified["errors"]
    media, = verified["entries"].values()
    result = get(out / "result.json")
    fresh, = result["episodes"]
    assert result["candidate_sha256"] == info["sha256"] and fresh["episode"]["seed"] == scene
    assert fresh["diagnostics"]["sandbox"] == ref["sandbox"] == "landlock+seccomp"
    return dict(id=tag, scene=scene, selected_step=info["step"], candidate=info["sha256"],
                outcome=fresh["outcome"], steps=fresh["steps"], outcome_matches=ref["outcome"] == fresh["outcome"],
                steps_match=ref["steps"] == fresh["steps"], reference_video_sha256=ref["video_sha256"],
                replay_video_sha256=media["video_sha256"], video_matches=ref["video_sha256"] == media["video_sha256"],
                frames=media["frames"], wall_s=round(wall, 3), sandbox=fresh["diagnostics"]["sandbox"])


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True, help="Fresh location outside the project")
    args = cli.parse_args()
    folder = args.out.resolve()
    if folder.is_relative_to(ROOT) or folder.exists():
        raise ValueError("Choose a fresh output directory outside this study")
    entries = get(ROOT / "programs/index.json")
    assert len(entries) == 12
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = []
    for tag, info in sorted(entries.items()):
        row = run(tag, info, folder)
        report.append(row)
        print(tag, "match (outcome, steps, video):", row["outcome_matches"], row["steps_match"],
              row["video_matches"], flush=True)
    summary = folder / "replays.json"
    summary.write_bytes((json.dumps(report, sort_keys=True, indent=2) + "\n").encode())
    print(summary)
    if not all(x["outcome_matches"] and x["steps_match"] for x in report):
        raise SystemExit("One or more outcomes or episode lengths differed. See replays.json.")


if __name__ == "__main__":
    main()
