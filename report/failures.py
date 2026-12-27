"""Reproduce the execution diagnostics from saved episodes (Python 3.11+, offline).

Run python -B report/failures.py or supply --root PATH to the repository.
A = standard search, K = with the module. Each count is a count of episodes.
Contact times sum all 100 Hz samples with simultaneous grasp and tool-cube
contact, including disjoint intervals. The benchmark's success flag is retained.
Strict success additionally requires a held contact and excludes any direct
robot-cube contact. Falls are flagged by negative final cube center height.
The conditional comparisons describe these programs only.
"""

import argparse
import csv
from pathlib import Path
from statistics import median

SEEDS = ("3107", "5197", "7901")


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label} expected {expected}, found {actual}")


def success(row):
    return {"true": True, "false": False, "1": True, "0": False}[row["success"]]


def ticks(row, event):
    return int(row[f"audit_{event}_ticks"])


def held(row):
    return ticks(row, "grasp_and_tool_cube") > 0


def distance(row):
    return float(row["audit_cube_base_xy_m"])


def fell(row):
    return float(row["audit_cube_z_m"]) < 0


def validate(rows, task, n_scenes, selected):
    """Require one observation per program and scene, using the frozen programs."""
    ids = {f"{task}{i:02}{arm}": seed for i, seed in enumerate(SEEDS, 1) for arm in "AK"}
    scenes = {r["scene"] for r in rows}
    check(len(scenes), n_scenes, task)
    check(len(rows), len(ids) * n_scenes, task)
    by_key = {(r["id"], r["scene"]): r for r in rows}
    starts = {}
    for program, seed in ids.items():
        for scene in scenes:
            r = by_key[program, scene]
            image = r.get("initial_rgb") or r["final_initial_rgb"]
            check(image, starts.setdefault(scene, image), f"initial frame {scene}")
            check((r.get("search_seed") or r["seed"], r["arm"]), (seed, program[-1]), program)
            check(r.get("candidate_sha256") or r["candidate"], selected[program], program)
            check(int(r["audit_hz"]), 100, program)
            check(int(r["audit_samples"]), 5 * int(r["steps"]), program)
            check(r["outcome"], "success" if success(r) else "task_failure", program)
            if task == "tool":
                check(success(r), distance(r) < 0.60, program)
            else:
                depth = float(r["audit_peg_depth_m"])
                required = float(r["audit_peg_half_length_m"]) - 0.015
                inside = r["audit_peg_head_in_channel"] == "true"
                check(success(r), inside and depth >= required, program)
    return [(by_key[p, s], by_key[p[:-1] + "K", s]) for p, s in by_key if p.endswith("A")]


def contact_failures(rows):
    """Medians over failed episodes with held contact. Positive change is farther."""
    duration = median(ticks(r, "grasp_and_tool_cube") / 100 for r in rows)
    change = median(distance(r) - float(r["audit_cube_base_initial_xy_m"]) for r in rows)
    return f"n={len(rows)}, median contact {duration:.2f} s, median change {1000 * change:+.1f} mm"


def tool(rows, expected):
    wins = [r for r in rows if success(r)]
    with_contact = [r for r in wins if held(r)]
    strict = [r for r in with_contact if not ticks(r, "robot_cube")]
    failures = [r for r in rows if held(r) and not success(r)]
    falls = [r for r in rows if fell(r)]
    direct_only = [r for r in wins if not held(r)]
    for r in direct_only:
        check((ticks(r, "robot_cube") > 0, ticks(r, "tool_grasp"), ticks(r, "tool_cube")),
              (True, 0, 0), r["scene"])
    for r in falls:
        check((held(r), success(r), ticks(r, "robot_cube")), (True, False, 0), r["scene"])
    totals = (len(rows), sum(ticks(r, "tool_grasp") > 0 for r in rows),
              sum(ticks(r, "tool_cube") > 0 for r in rows), sum(map(held, rows)),
              len(wins), len(with_contact), len(strict), len(failures), len(falls))
    check(totals, expected, rows[0]["arm"])
    print(rows[0]["arm"], *totals)
    print("  Wins excluded by strict scoring,", len(with_contact) - len(strict),
          "with both held and direct contact,", len(direct_only), "direct only")
    print("  Failed with held contact,", contact_failures(failures))
    if falls:
        print("  Excluding falls,", contact_failures([r for r in failures if not fell(r)]))
        print("  Falls", *sorted(f"{r['id']}/{r['scene']}" for r in falls))
    if direct_only:
        print("  Direct-only wins", *sorted(f"{r['id']}/{r['scene']}" for r in direct_only))
    print("  By seed (held contacts, wins with held contact, official wins, falls)")
    for seed in SEEDS:
        subset = [r for r in rows if (r.get("search_seed") or r["seed"]) == seed]
        print(" ", seed, sum(map(held, subset)), sum(held(r) and success(r) for r in subset),
              sum(map(success, subset)), sum(map(fell, subset)))


def peg(rows, expected):
    entries = [r for r in rows if ticks(r, "peg_in_channel")]
    peak = max(entries, key=lambda r: float(r["audit_peg_max_depth_in_channel_m"]))
    depth = 1000 * float(peak["audit_peg_max_depth_in_channel_m"])
    required = 1000 * float(peak["audit_peg_half_length_m"]) - 15
    counts = (len(rows), sum(ticks(r, "peg_grasp") > 0 for r in rows),
              sum(ticks(r, "peg_box") > 0 for r in rows), len(entries),
              sum(r["audit_peg_head_in_channel"] == "true" for r in entries),
              sum(map(success, rows)))
    check(counts, expected, "peg " + rows[0]["arm"])
    check({r["id"] for r in entries}, {peak["id"]}, "programs with channel entry")
    check(all(ticks(r, "peg_grasp") and ticks(r, "peg_box") for r in entries),
          True, "channel entries in episodes with both a grasp and peg-box contact")
    print(rows[0]["arm"], *counts)
    print(f"  All entries from {peak['id']}, peak on scene {peak['scene']},"
          f" {depth:.2f} mm of {required:.2f} mm")


def main(root):
    public = root / "data/public"
    selected = {r["id"]: r["sha256"] for r in read(public / "programs.csv") if r["selected"] == "true"}
    original = [r for r in read(public / "final_episodes.csv") if r["stage"] == "heldout"]
    new = read(root / "transfer/data/episodes.csv")
    check(len(original), 240, "held-out episodes")
    check({r["scene"] for r in original} & {r["scene"] for r in new}, set(), "shared scenes")
    print("A = standard search, K = with the module")
    print("Peg held-out | n, grasp, peg-box contact, entry, inside at end, success")
    pegs = [r for r in original if r["id"].startswith("peg")]
    validate(pegs, "peg", 20, selected)
    peg([r for r in pegs if r["arm"] == "A"], (60, 58, 29, 6, 3, 0))
    peg([r for r in pegs if r["arm"] == "K"], (60, 50, 39, 7, 4, 0))
    tools = [r for r in original if r["id"].startswith("tool")]
    for name, rows, n, standard, module in (
        ("held-out", tools, 20, (60, 52, 38, 38, 21, 21, 18, 17, 0),
                                (60, 50, 43, 43, 28, 27, 24, 16, 1)),
        ("new", new, 100, (300, 265, 208, 208, 122, 122, 114, 86, 0),
                          (300, 255, 236, 235, 157, 155, 145, 80, 9)),
    ):
        pairs = validate(rows, "tool", n, selected)
        print(f"Tool {name} | n, grasp, tool contact, held contact, official wins,"
              " wins with held contact, strict wins, failures with held contact, falls")
        tool([r for r in rows if r["arm"] == "A"], standard)
        tool([r for r in rows if r["arm"] == "K"], module)
        both = [(a, k) for a, k in pairs if held(a) and held(k)]
        failed = [(a, k) for a, k in both if not success(a) and not success(k)]
        print(f"  Both held contact in {len(both)}/{len(pairs)} pairs, wins A/K",
              sum(success(a) for a, k in both), sum(success(k) for a, k in both))
        print(f"  Both failed after held contact in {len(failed)} pairs,"
              f" K ended farther in {sum(distance(k) > distance(a) for a, k in failed)}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    main(cli.parse_args().root)
