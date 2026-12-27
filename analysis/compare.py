"""Recompute the paired estimates and exploratory diagnostics from the public CSV files.

The standard library suffices. Does not require the simulator, network, token or private archive.
No test-set decisions are sent back to the search.
"""
import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import gzip
import hashlib
import json
from math import fsum, isclose
from pathlib import Path
from statistics import mean, median
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/public"
VERIFY = ROOT / "data/verification"
TASKS = ("peg_insertion_side", "pull_cube_tool")
SEEDS = (3107, 5197, 7901)
ARMS = ("A", "K")


def get(path):
    return json.loads(path.read_bytes())


def parse(x):
    if not x:
        return None
    if x[0] in "[{-0123456789" or x in ("true", "false", "null"):
        try:
            return json.loads(x)
        except ValueError:
            pass
    return x


def table(name):
    with (OUT / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
        return [{k: parse(v) for k, v in r.items()} for r in csv.DictReader(f)]


def grouped(rows, *cols):
    grouped_rows = defaultdict(list)
    for row in rows:
        key = tuple(row[c] for c in cols)
        grouped_rows[key[0] if len(cols) == 1 else key].append(row)
    return grouped_rows


def equal(left, right):
    assert isclose(left, right, rel_tol=1e-10, abs_tol=1e-10), (left, right)


def average(rows, metric):
    groups = grouped(rows, "task")
    assert set(groups) == set(TASKS)
    return mean(mean(float(z[metric]) for z in groups[task]) for task in TASKS)


def total(rows, key):
    # Built-in sum changed its algorithm for floats in Python 3.12. Make
    # seconds reproduce identically on the 3.11 worker and 3.12 host.
    values = (row[key] for row in rows)
    return fsum(values) if key.endswith("_s") else sum(values)


def by_arm(rows, metric):
    result = {arm: average([x for x in rows if x["arm"] == arm], metric) for arm in ARMS}
    result["delta"] = result["K"] - result["A"]
    return result


def distance(rows, metric="heldout"):
    return by_arm(rows, metric)["delta"] * 100


def at(curve, limit):
    assert 0 <= limit <= curve[-1]["simulations"] and curve[0]["simulations"] == 0
    return next(p["best_dev"] for p in reversed(curve) if p["simulations"] <= limit)


def paired_outcomes(standard, video):
    a = {x["scene"]: x["success"] for x in standard}
    k = {x["scene"]: x["success"] for x in video}
    assert sorted(a) == sorted(k) and len(a) == len(standard) == len(video)
    state = Counter((a[i], k[i]) for i in a)
    return dict(both=state[True, True], standard_only=state[True, False],
                video_only=state[False, True], neither=state[False, False])


def diagnostics(rows, task):
    """Descriptive counts. A tick requires >1 mN per recorded contact pair.
    No extra contacts or geometric conditions are added to the official label.
    """
    wins = [e for e in rows if e["success"]]
    lost = [e for e in rows if not e["success"]]
    peg = task == TASKS[0]
    grasp = "audit_peg_grasp_ticks" if peg else "audit_tool_grasp_ticks"
    contact = "audit_peg_box_ticks" if peg else "audit_tool_cube_ticks"
    def count(k, seq=rows):
        return sum((e.get(k) or 0) > 0 for e in seq)
    def modes(seq):
        categories = Counter()
        for row in seq:
            if row["outcome"] not in ("success", "task_failure") or row["audit_samples"] is None:
                categories["unavailable"] += 1
            elif not row[grasp]:
                categories["no_grasp"] += 1
            elif not row[contact]:
                categories["grasp_no_target_contact"] += 1
            elif peg and not row["audit_peg_in_channel_ticks"]:
                categories["contact_outside_channel"] += 1
            elif peg:
                categories["channel_not_accepted"] += 1
            else:
                categories["contact_too_far"] += 1
        return dict(categories)
    res = dict(n=len(rows), wins=len(wins), failures=len(lost), recorded=count("audit_samples"),
               any_grasp=count(grasp), any_target_contact=count(contact),
               both_observed=sum(bool(e[grasp]) and bool(e[contact]) for e in rows),
               wins_with_grasp=count(grasp, wins), wins_with_contact=count(contact, wins),
               outcomes=dict(Counter(e["outcome"] for e in rows)), failure_groups=modes(lost))
    if peg:
        res.update(in_channel=count("audit_peg_in_channel_ticks"),
                   accepted_in_channel=count("audit_peg_in_channel_ticks", wins),
                   touches_box=count("audit_robot_box_ticks"))
    else:
        ds = [x["audit_cube_base_xy_m"] for x in rows if x["audit_cube_base_xy_m"] is not None]
        res.update(grasp_during_contact=count("audit_grasp_and_tool_cube_ticks"),
                   wins_grasp_during_contact=count("audit_grasp_and_tool_cube_ticks", wins),
                   direct_robot_cube=count("audit_robot_cube_ticks"),
                   direct_robot_cube_wins=count("audit_robot_cube_ticks", wins),
                   robot_contact_tool_and_tool_cube=count("audit_robot_tool_and_tool_cube_ticks"),
                   wins_simultaneous=count("audit_robot_tool_and_tool_cube_ticks", wins),
                   final_xy_median_m=median(ds) if ds else None)
    return res


def inspect_sources():
    inventory = get(OUT / "inventory.json")
    for name, expected in inventory["tables"].items():
        assert Path(name).name == name and name.endswith(".csv")
        assert hashlib.sha256((OUT / name).read_bytes()).hexdigest() == expected
    assert inventory["source_sha256"] == get(ROOT / "data/results/summary.json")["source_sha256"]
    registration = get(ROOT / "data/preregistration.json")
    # The independent distribution replaces only two original default user paths.
    # Check each file, its changed line, and every other byte separately. Reject
    # an arbitrary edit, even if the distribution record has been overwritten.
    distribution = get(VERIFY / "distribution.json")
    known = {
        "src/env.sh": "8ee28c03e7fd3697431868cd9f6d3e984fce808b52f4d6f6954d1e0896829684",
        "src/fal_broker.py": "ef4327737d9a3c0c2cf21039405c65de7dbebe802848ec3f71bce4d1b7191bce",
    }
    assert set(distribution) == set(known)
    paths_used = set()
    for path, digest in registration["sources"].items():
        src = ROOT / path
        assert src.resolve().is_relative_to(ROOT) and not src.is_symlink()
        content = src.read_bytes()
        actual = hashlib.sha256(content).hexdigest()
        if path not in known:
            assert actual == digest, path
            continue
        record = distribution[path]
        assert digest == record["registered"] and record["portable"] == known[path]
        mode = "registered" if actual == digest else "portable"
        assert actual == record[mode], path
        lines = content.splitlines(keepends=True)
        one = lines.pop(record["line"] - 1)
        assert hashlib.sha256(one).hexdigest() == record[mode + "_line"]
        assert hashlib.sha256(b"".join(lines)).hexdigest() == record["other_lines"]
        paths_used.add(mode)
    assert len(paths_used) == 1
    assert hashlib.sha256((ROOT / "data/preregistration.json").read_bytes()).hexdigest() == (
        ROOT / "data/preregistration.sha256").read_text().split()[0] == (
        "971309666b778e80d4d7a8785e43b53d32ddd5f9af36df5508d0790b87f05a23")
    assert len(registration["order"]) == 12


def verify_runs(searches, progress, attempts, episodes, programs, checks, physical):
    assert len(searches) == 12 and len(programs) == 12
    assert {(x["task"], x["seed"], x["arm"]) for x in searches} == {
        (t, s, a) for t in TASKS for s in SEEDS for a in ARMS}
    assert len({x["id"] for x in searches}) == 12
    packages = get(ROOT / "programs/index.json")
    for row in searches:
        tag = row["id"]
        task = row["task"]
        assert row["attempts"] == 6 and len(attempts[tag]) == 6
        marks = [p for p in progress[tag] if p["point"] != "origin" and p["point"] != "closed"]
        assert [x["step"] for x in marks] == list(range(7))
        assert [x["step"] for x in attempts[tag]] == list(range(1, 7))
        assert [x["step"] for x in attempts[tag] if x["exposure"] == "paired"] == ([1] if row["arm"] == "K" else [])
        assert len(progress[tag]) == 9
        assert row["paid_evaluations"] == progress[tag][-1]["simulations"]
        counts = Counter(p["stage"] for p in physical[tag])
        assert row["paid_evaluations"] == sum(counts[k] for k in ("trial", "development", "recheck"))
        assert row["all_attempts"] == len(physical[tag]) and row["trial_attempts"] == counts["trial"]
        assert row["trial_attempts"] + row["recheck_attempts"] + row["dev_attempts"] == row["paid_evaluations"]
        assert all(x["simulations"] <= y["simulations"] and x["wall_s"] <= y["wall_s"]
                   for x, y in zip(progress[tag], progress[tag][1:]))
        assert packages[tag]["sha256"] == row["selected_sha256"]
        selected, = (pr for pr in programs[tag] if pr["selected"])
        assert selected["sha256"] == row["selected_sha256"] and selected["final_elite"]
        row["selected_step"] = selected["step"]
        assert selected["success_rate"] == row["selected_dev"]
        best = row["initial"]
        row["first_observed_step"] = 0 if best > 0 else None
        for a, mark in zip(attempts[tag], marks[1:]):
            if a["rate"] is not None:
                best = max(best, a["rate"])
                if best > 0 and row["first_observed_step"] is None:
                    row["first_observed_step"] = a["step"]
            equal(best, a["best"])
            equal(best, mark["best_dev"])
        assert row["first_step"] == row["first_observed_step"]
        equal(row["best_dev"], best)
        row["first_best"] = marks[1]["best_dev"]
        equal(row["mean_best"], mean(p["best_dev"] for p in marks[1:]))
        row["best_curve"] = [p["best_dev"] for p in marks]
        row["best_simulations"] = [p["simulations"] for p in marks]
        base = 7100 if task == TASKS[0] else 8100
        for kind, n, offset in (("validation", 10, 100), ("heldout", 20, 200)):
            split = episodes[tag, kind]
            assert len(split) == n and sorted(e["scene"] for e in split) == list(range(base + offset, base + offset + n))
            check, = checks[tag, kind]
            assert check["n"] == n and check["status"] == "completed"
            assert all(e["candidate"] == row["selected_sha256"] == check["package_sha256"] for e in split)
            assert all(e["success"] == (e["outcome"] == "success") for e in split)
            wins = sum(e["success"] for e in split)
            assert row[kind] == check["rate"] == wins / n and check["wins"] == wins
            if kind == "heldout":
                assert row["heldout_wins"] == wins and row["heldout_count"] == n
            row[kind + "_scenes_won"] = sorted(e["scene"] for e in split if e["success"])
        row["physical_details"] = diagnostics(episodes[tag, "heldout"], task)

def budget_check(searches, progress, reference):
    # The origin is explicitly part of the preregistered step curve. An observation
    # at a tied x value takes effect immediately, with no interpolation or extrapolation.
    horizon = min(r["paid_evaluations"] for r in searches)
    assert horizon == reference["horizon"] and type(horizon) is int
    for row in searches:
        curve = progress[row["id"]]
        values = [at(curve, x) for x in range(horizon + 1)]
        row.update(sim_auc=mean(values[:-1]), sim_at_horizon=values[-1])
    points = {}
    for task in (*TASKS, "all"):
        points[task] = {}
        for arm in ARMS:
            chosen = [r for r in searches if r["arm"] == arm and (task == "all" or task == r["task"])]
            points[task][arm] = [mean(at(progress[r["id"]], x) for r in chosen) for x in range(horizon + 1)]
    for target, key in (("auc", "sim_auc"), ("endpoint", "sim_at_horizon")):
        for col, value in by_arm(searches, key).items():
            equal(value, reference[target]["overall"][col]["mean"])
    return dict(horizon=horizon, points=points)


def analyze():
    inspect_sources()
    searches = table("searches")
    ref = get(ROOT / "data/results/summary.json")
    progress = grouped(table("progress"), "id")
    attempts = grouped(table("attempts"), "id")
    ep = grouped(table("final_episodes"), "id", "stage")
    physical = grouped(table("episodes"), "id")
    checks = grouped(table("final_checks"), "id", "split")
    verify_runs(searches, progress, attempts, ep, grouped(table("programs"), "id"), checks, physical)
    sim = budget_check(searches, progress, ref["budgets"]["simulations"]["progress"])
    recovery = get(VERIFY / "recovery.json")
    assert not ref["complete_usage"] and "tokens" not in ref["budgets"]
    assert sum(r["missing_usage"] for r in searches) == recovery["missing_token_reports"]
    disrupted = [r for r in searches if r["interrupted_attempts"]]
    assert len(disrupted) == 1 and disrupted[0]["id"] == recovery["id"]
    groups = grouped(searches, "task", "seed")
    rows = []
    for (task, seed), pair in sorted(groups.items()):
        a, k = sorted(pair, key=lambda x: x["arm"])
        assert a["template_sha256"] == k["template_sha256"] and a["task_digest"] == k["task_digest"]
        assert attempts[a["id"]][0]["initial_rgb"] == attempts[k["id"]][0]["initial_rgb"]
        other = [r for r in searches if (r["task"], r["seed"]) != (task, seed)]
        pair_row = dict(task=task, seed=seed, standard=a["id"], video=k["id"],
                        first=ARMS[int(k["ordinal"] < a["ordinal"])],
                        standard_wins=a["heldout_wins"], video_wins=k["heldout_wins"],
                        difference_pp=5 * (k["heldout_wins"] - a["heldout_wins"]),
                        omitted_difference_pp=distance(other),
                        interrupted=bool(k["interrupted_attempts"] or a["interrupted_attempts"]),
                        **paired_outcomes(ep[a["id"], "heldout"], ep[k["id"], "heldout"]))
        equal(pair_row["difference_pp"], (pair_row["video_only"] - pair_row["standard_only"]) * 5)
        rows.append(pair_row)
    diff = distance(searches)
    equal(diff, ref["primary_difference_pp"])
    sensitivity = [r["omitted_difference_pp"] for r in rows]
    stock = ref["metrics"]["heldout"]["overall"]["delta"]
    equal(min(sensitivity), stock["loo_min"] * 100)
    equal(max(sensitivity), stock["loo_max"] * 100)
    metrics = ["heldout", "validation", "selected_dev", "best_dev", "first_best", "mean_best", "sim_auc",
               "sim_at_horizon", "search_wall_s", "all_wall_s", "paid_evaluations", "trial_calls", "trial_attempts",
               "dev_attempts", "recheck_attempts", "writer_elapsed_s", "strategy_s", "fal_s", "accepted",
               "improvements", "regressions", "sol_incl_trial_s", "initial", "first_observed", "selected_minus_best"]
    by_metric = {k: by_arm(searches, k) for k in metrics}
    for key in set(metrics).intersection(ref["metrics"]):
        for col in ("A", "K", "delta"):
            equal(by_metric[key][col], ref["metrics"][key]["overall"][col]["mean"])
    all_tasks = {}
    for task in (*TASKS, "all"):
        group = [r for r in searches if task == "all" or r["task"] == task]
        aggregate = {}
        for arm in ARMS:
            chosen = [row for row in group if row["arm"] == arm]
            subset = [e for row in chosen for e in ep[row["id"], "heldout"]]
            wins = sum(r["heldout_wins"] for r in chosen)
            assert wins == sum(e["success"] for e in subset)
            params = {k: mean(float(v[k]) for v in chosen) for k in metrics}
            aggregate[arm] = dict(n_runs=len(chosen), wins=wins, episodes=len(subset), mean=params,
                                  validation_wins=sum(len(v["validation_scenes_won"]) for v in chosen),
                                  curve=[mean(r["best_curve"][j] for r in chosen) for j in range(7)],
                                  distribution=[r["heldout_wins"] for r in sorted(chosen, key=lambda v: v["seed"])],
                                  sums={k: total(chosen, k) for k in (
                                      "paid_evaluations", "all_attempts", "dev_attempts", "trial_calls", "trial_attempts",
                                      "recheck_attempts", "calibration_attempts", "validation_attempts", "heldout_attempts",
                                      "missing_usage", "mutation_sessions", "writer_sessions", "sessions", "tokens",
                                      "writer_tokens", "search_wall_s", "all_wall_s", "writer_elapsed_s", "strategy_s", "fal_s",
                                      "children", "no_child", "accepted", "improvements", "regressions")})
            if task != "all":
                by_scene = grouped(subset, "scene")
                assert len(by_scene) == 20 and all(len(part) == 3 for part in by_scene.values())
                aggregate[arm]["wins_by_scene"] = [sum(e["success"] for e in by_scene[s]) for s in sorted(by_scene)]
                aggregate[arm]["physical_details"] = diagnostics(subset, task)
        pre = [row for row in rows if task == "all" or row["task"] == task]
        signs = [pair["difference_pp"] for pair in pre]
        aggregate["paired"] = {k: sum(r[k] for r in pre) for k in ("both", "standard_only", "video_only", "neither")}
        aggregate["pairs"] = dict(positive=sum(v > 0 for v in signs), negative=sum(v < 0 for v in signs),
                                  tied=signs.count(0), average_pp=mean(signs), median_pp=median(signs))
        all_tasks[task] = aggregate
    omit, = [x for x in rows if x["interrupted"]]
    clean = [x for x in searches if (x["task"], x["seed"]) != (omit["task"], omit["seed"])]
    assert len(clean) == 10 and all(r["session_usage_complete"] for r in clean)
    uninterrupted = {k: by_arm(clean, k) for k in (*metrics, "tokens", "coding_tokens")}
    equal(uninterrupted["heldout"]["delta"] * 100, omit["omitted_difference_pp"])
    billing = get(VERIFY / "billing.json")
    video = get(VERIFY / "kling.json")["clips"]
    costs = {typ: sum(Decimal(c["cost_total_usd"]) for c in video if c["pilot"] == pilot)
             for typ, pilot in (("technical", True), ("scored", False))}
    assert sum(costs.values()) == Decimal(billing["total_usd"]) <= 5
    assert len({c["input_prompt_sha256"] for c in video if not c["pilot"]}) == 6
    proof = table("audit")
    assert len(proof) == 12 and all(a["passed"] for a in proof)
    return dict(primary_pp=diff, pairs=rows, tasks=all_tasks, metrics=by_metric, uninterrupted=uninterrupted,
                leave_one_out_pp=[min(sensitivity), max(sensitivity)], budget=sim,
                audit_totals={k: sum(a[k] for a in proof) for k in ("files", "media", "frames", "code_steps",
                             "writer_calls", "fal_calls", "inspected", "interruptions")},
                billing={k: str(v) for k, v in costs.items()}, runs={x["id"]: x for x in searches})


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true", help="Create the derived summary after all checks")
    args = cli.parse_args()
    data = analyze()
    target = ROOT / "data/results/comparison.json"
    if args.write:
        target.write_bytes((json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode())
    else:
        assert data == get(target), "Derived comparison and saved file differ"
    for name in (*TASKS, "all"):
        block = data["tasks"][name]
        print(name, block["A"]["wins"], block["K"]["wins"], "out of", block["A"]["episodes"],
              "delta pp", round(block["pairs"]["average_pp"], 4), block["paired"])
    print("Omitting the interrupted pair (equal task weights), pp:",
          round(100 * data["uninterrupted"]["heldout"]["delta"], 4))
    print("All checks passed.")


if __name__ == "__main__":
    main()
