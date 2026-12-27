"""Verify the paper and the archived evidence offline. Python 3.11+ standard library."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
from statistics import mean
import subprocess
import sys

REPORT = Path(__file__).resolve().parent
ROOT = REPORT.parent
PUBLIC = ROOT / "data/public"
NORMALIZED = REPORT / "analysis/data"
FOLLOW_UP = ROOT / "transfer/data"


def read_rows(directory, table):
    with (directory / (table + ".csv")).open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def indexed(records, *fields):
    result = {tuple(r[f] for f in fields): r for r in records}
    assert len(result) == len(records), fields
    return result


def same(x, y):
    if str(x).lower() == str(y).lower():
        return True
    convert = {"true": "1", "false": "0"}
    try:
        return float(convert.get(str(x).lower(), x)) == float(convert.get(str(y).lower(), y))
    except (ValueError, TypeError):
        return False


def main_rows(table):
    return [r for r in read_rows(NORMALIZED, table) if r["run"].startswith("kling-")]


def compare_rows(table, records, expected, to_id, key, skip=()):
    actual = main_rows(table)
    assert len(actual) == len(records) == expected, (table, len(actual), len(records))
    covered = set()
    for row in actual:
        lookup = (to_id[row["run"]],) + tuple(row[k] for k in key)
        assert lookup not in covered, (table, lookup)
        covered.add(lookup)
        source = records[lookup]
        for field, value in row.items():
            if field == "run" or field in skip:
                continue
            column = field if field in source else "audit_" + field
            if table == "transfer" and field.startswith(("peg_", "hole_")):
                assert value == ""  # The follow-up contains PullCubeTool only.
                continue
            assert column in source and same(value, source[column]), (
                table, lookup, field, value, source.get(column)
            )


def cross_check():
    """Connect the paper's tables to the unmodified run and evaluation ledgers."""
    public = read_rows(PUBLIC, "searches")
    to_id = {}
    for r in public:
        condition = {"K": "startup", "A": "standard"}[r["arm"]]
        task = "tool" if r["id"].startswith("tool") else "peg"
        to_id[f"kling-{condition}-{task}-{r['seed']}"] = r["id"]
    searches = indexed(public, "id")
    selected = [p for p in read_rows(PUBLIC, "programs") if p["selected"].lower() in ("1", "true")]
    assert len(selected) == 12
    for p in selected:
        searches[p["id"],]["selected_step"] = p["step"]
        assert p["sha256"] == searches[p["id"],]["selected_sha256"]
    compare_rows("searches", searches, 12, to_id, (), ("task", "series", "condition"))
    attempts = indexed(read_rows(PUBLIC, "attempts"), "id", "step")
    compare_rows("mutations", attempts, 72, to_id, ("step",), ("island",))
    progress = read_rows(PUBLIC, "progress")
    compare_rows("curves", indexed(progress, "id", "step", "point"), 108, to_id, ("step", "point"))

    development = [r for r in read_rows(PUBLIC, "responses") if r["stage"] == "development"]
    compare_rows("development", indexed(development, "id", "step", "scene"),
                 840, to_id, ("step", "scene"))
    final = read_rows(PUBLIC, "final_episodes")
    compare_rows("final", indexed(final, "id", "stage", "scene"), 360, to_id, ("stage", "scene"))
    more = read_rows(FOLLOW_UP, "episodes")
    compare_rows("transfer", indexed(more, "id", "scene"), 600, to_id, ("scene",), ("position",))

    episodes = read_rows(PUBLIC, "episodes")
    counts = Counter((r["id"], r["stage"], r["step"]) for r in episodes)
    charged = Counter()
    for r in main_rows("costs"):
        charged[to_id[r["run"]], r["stage"], r["step"]] += int(r["episodes"])
    assert counts == charged, ((counts-charged).most_common(3), (charged-counts).most_common(3))
    assert sum(counts.values()) == 2061
    assert len({r["scene"] for r in more}) == 100
    assert len({r["candidate_sha256"] for r in more}) == 6
    for r in more:
        assert r["candidate_sha256"] == searches[r["id"],]["selected_sha256"]

    times = []
    for arm in "AK":
        first = [float(r["wall_s"]) / 60 for r in progress if r["step"] == "1"
                 and r["arm"] == arm and r["id"].startswith("tool") and r["point"] == "child"]
        assert len(first) == 3
        times.append(round(mean(first), 2))
    assert times == [6.58, 10.04]
    trials = [r for r in episodes if r["stage"] == "trial"]
    assert len(trials) == 601
    for r in trials:
        start = 8100 if r["id"].startswith("tool") else 7100
        assert int(r["scene"]) in range(start, start + 10)
    requests = [r for r in read_rows(PUBLIC, "evaluations") if r["stage"] == "trial"]
    assert len(requests) == 266
    for r in requests:
        base = 8100 if r["id"].startswith("tool") else 7100
        scenes = json.loads(r["scenes"])
        assert 1 <= len(scenes) <= 3 and all(s in range(base, base+10) for s in scenes)
    calls = read_rows(PUBLIC, "trials")
    assert len([r for r in calls if r["id"] == "tool03K" and r["step"] == "5"]) == 8
    assert len(read_rows(NORMALIZED, "pilot_searches")) == 7
    warmup = read_rows(NORMALIZED, "warmup")
    assert len(warmup) == 2 and all(r["validation"] == r["validation_episodes"] == "10"
                                    and r["task"] == "StackPyramid" for r in warmup)
    print("Linked all 12 main searches, 72 attempts, 840 development and 360 final records,")
    print("and all 600 new outcomes to the numerical inputs of the manuscript.")


def follow_up():
    """Supplementary counts for Sections 5.3, 6 and 7."""
    records = read_rows(FOLLOW_UP, "pairs")
    scenes = read_rows(FOLLOW_UP, "scenes")
    assert len(records) == 300 and len(scenes) == 100
    order = sorted(scenes, key=lambda x: float(x["initial_distance_m"]))
    assert all(int(s["distance_rank"]) == i+1 for i, s in enumerate(order))
    totals = lambda sample: tuple(sum(int(x[k]) for x in sample) for k in ("standard", "video"))
    assert totals(order[:50]) == (91, 109) and totals(order[50:]) == (31, 48)
    original = json.loads((FOLLOW_UP / "summary.json").read_bytes())["original"]
    cutoff = original["distance"]["fixed_far"]
    assert cutoff["standard"] == cutoff["video"] == 0 and cutoff["scenes"] == 6
    far = [s for s in order if float(s["initial_distance_m"]) >= cutoff["low_m"]]
    assert len(far) == 27 and totals(far) == (11, 13)
    overlap = [s for s in order if int(s["standard"]) and int(s["video"])]
    assert len(overlap) == 62 and totals(overlap) == (113, 134)
    assert totals([s for s in order if not int(s["standard"])]) == (0, 23)
    assert totals([s for s in order if not int(s["video"])]) == (9, 0)
    assert sum(s["video"] == s["standard"] == "0" for s in order) == 16

    for seed, strict_gain, reduced in [("3107", -9, 20.0), ("5197", 22, 5.5), ("7901", 18, 9.5)]:
        these = [r for r in records if r["search_seed"] == seed]
        rest = [r for r in records if r["search_seed"] != seed]
        assert sum(int(r["video_win_clean"])-int(r["standard_win_clean"]) for r in these) == strict_gain
        assert 100 * sum(int(r["delta"]) for r in rest) / len(rest) == reduced

    both = [r for r in records if r["standard_win"] == r["video_win"] == "1"]
    assert len(both) == 99
    assert [round(mean(int(r[arm+"_steps"]) / 20 for r in both), 2)
            for arm in ("standard", "video")] == [2.54, 2.18]
    gaps = [int(r["video_steps"]) - int(r["standard_steps"]) for r in both]
    assert (sum(g < 0 for g in gaps), sum(g > 0 for g in gaps), gaps.count(0)) == (59, 33, 7)
    by_scene = indexed(records, "scene", "search_seed")
    first = by_scene["1849067056", "7901"]
    second = by_scene["602059121", "7901"]
    assert (first["delta"], first["standard_tool"], first["video_tool"]) == ("1", "1", "1")
    assert (second["delta"], second["video_grasp"]) == ("-1", "0")
    assert round(1000 * (float(first["initial_distance_m"])-float(second["initial_distance_m"]))) == 8
    print("Verified sensitivity to scene distance, search seed, contact criterion and execution time.")


def figures():
    ledger = read_rows(PUBLIC, "episodes")
    for run, step, name in [
        ("tool02K", 0, "initial"), ("tool02K", 1, "module-edit-1"),
        ("tool02K", 2, "module-edit-2"), ("tool02K", 3, "module-edit-3"),
        ("tool02A", 1, "standard-edit-1"), ("tool02A", 5, "standard-edit-5")
    ]:
        episode, = [r for r in ledger if r["id"] == run and r["stage"] == "development"
                    and r["step"] == str(step) and r["scene"] == "8101"]
        assert sha256(ROOT / "examples/search-5197" / (name + ".mp4")) == episode["sha256"]
    records = read_rows(REPORT, "frames")
    images = REPORT / "latex/assets"
    assert len(records) == 39
    assert {r["png"] for r in records} == {p.relative_to(images).as_posix() for p in images.rglob("*.png")}
    for r in records:
        assert sha256(images / r["png"]) == r["png_sha256"], r["png"]
        assert sha256(ROOT / r["source"]) == r["source_sha256"], r["source"]
    for row in read_rows(ROOT / "examples/minimax", "sources"):
        assert sha256(ROOT / "examples/minimax" / row["file"]) == row["distributed_sha256"]
    local_images = read_rows(ROOT / "examples/minimax", "paper-frames")
    assert len(local_images) == 11
    for r in local_images:
        assert sha256(images / r["file"]) == r["png_sha256"]
    assert len(list((ROOT / "examples").rglob("*.mp4"))) == 38
    assert len(list((ROOT / "transfer/examples").glob("*.mp4"))) == 16
    print("Verified 39 paper images and the video files referenced by the frame index.")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O so that all checks execute")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    python = [sys.executable, "-B", "-X", "utf8"]
    subprocess.run(python + ["analysis/verify.py"], cwd=ROOT, check=True)
    cross_check()
    follow_up()
    figures()
    for path in ("report/failures.py", "minimax/verify.py", "report/analysis/reproduce.py"):
        subprocess.run(python + [path], cwd=ROOT, check=True)
    print("All checks passed offline. No simulator or model calls.")


if __name__ == "__main__":
    main()
