"""Recompute the MiniMax H3 results from the released search records, offline."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
from statistics import mean

from extension.ab.h3_prompt import validate_prompt as video_prompt
from extension.cdg.h3_prompt import validate_prompt as image_prompt
from extension.cdg.revisions import LIMIT, select

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CONFIG = ROOT / "configs"
SEEDS = (3107, 5197, 7901)
ARMS = {"A": "standard", "G": "startup", "B": "edit", "C": "frame", "D": "joint"}
TASKS = {"tool": "PullCubeTool-v1", "peg": "PegInsertionSide-v1"}
STAGES = {"calibration": 300, "development": 2060, "trial": 1461, "recheck": 190,
          "validation": 300, "heldout": 600}


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def rows(name, base=DATA):
    with (base / (name + ".csv")).open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def objects(name):
    with (DATA / (name + ".jsonl")).open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def group(items, *fields):
    result = defaultdict(list)
    for item in items:
        result[tuple(item[k] for k in fields)].append(item)
    return result


def unique(items, *fields):
    result = {}
    for item in items:
        keys = tuple(item[k] for k in fields)
        require(keys not in result, f"Duplicate {fields} at {keys}")
        result[keys] = item
    return result


def integrity():
    files = (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    checked = set()
    for entry in files:
        expected, name = entry.split("  ", 1)
        path = ROOT / name
        require(path.resolve().is_relative_to(ROOT) and name not in checked, name)
        require(path.is_file() and digest(path.read_bytes()) == expected, f"Checksum mismatch for {name}")
        checked.add(name)
    required = {p.relative_to(ROOT).as_posix() for directory in ("data", "inputs", "extension", "configs")
                for p in (ROOT / directory).rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    require(required <= checked, f"Missing checksums for {required - checked}")


def wins(episodes):
    return sum(int(x["success"]) for x in episodes)


def strict(episode):
    return (episode["success"] == "1" and int(episode["grasp_and_tool_cube_ticks"]) > 0
            and int(episode["robot_cube_ticks"]) == 0)


def check_episodes(episodes):
    require(Counter(x["stage"] for x in episodes) == STAGES, "Physical episode counts")
    unique(episodes, "run", "request", "scene")
    for x in episodes:
        if "-tool-" in x["run"]:
            success = float(x["cube_base_xy_m"]) < 0.60
        else:
            width = float(x["hole_half_width_m"])
            require(abs(width - float(x["peg_half_width_m"]) - 0.003) < 1e-8, "Peg clearance")
            success = (float(x["peg_depth_m"]) >= float(x["peg_half_length_m"]) - 0.015
                       and float(x["peg_head_linf_m"]) <= width)
        require(int(x["success"]) == success == (x["outcome"] == "success"),
                f"Geometry or label mismatch in {x['run']} {x['stage']} {x['scene']}")


def check_sources(data):
    packages = unique(objects("packages"), "sha256")
    require(len(packages) == 177 and set(packages) == {(x["sha256"],) for x in data["programs"]},
            "Program source coverage")
    for (key,), obj in packages.items():
        payload = json.dumps({"schema": "genome/1", "files": obj["files"]}, sort_keys=True,
                             separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        require(digest(payload) == key and "main.py" in obj["files"], f"Package mismatch at {key}")
    prompts = unique(objects("prompts"), "run", "step")
    require(len(prompts) == 111, "Published prompt count")
    for (run, step), p in prompts.items():
        validator = video_prompt if "-edit-" in run else image_prompt
        text = validator(p["normalized_text"], first_reference=True)
        require(text == p["normalized_text"] and digest(text.encode()) == p["normalized_sha256"],
                f"Prompt mismatch at {run} step {step}")
    sampling = rows("sampling")
    require(len(sampling) == 24, "Frame sample size")
    for i, f in enumerate(sampling):
        frame = round(i * 123 / 23)
        require((int(f["display_order"]), int(f["page"]), int(f["row_number"]),
                 int(f["frame_zero_based"])) == (i + 1, i // 4 + 1, i % 4 + 1, frame)
                and float(f["physical_s"]) == int(f["sim_tick"]) / 100
                and float(f["pts_s"]) == frame / 24, f"Sampling mismatch at row {i + 1}")
    return prompts


def check_revision(info, exposure, original, candidate, parent_wins, child_wins, history, used, run):
    """Replay the actual selector on earlier displays of this parent and scene."""
    detail = f"Revision history at {run} step {info['step']}"
    before, pending, _ = select(original, history)
    testing = pending is not None and used < LIMIT
    shown = pending if testing else before
    reused = not testing and shown != original
    require(info["before"] == before and shown == info["shown"] == exposure["shown_prompt_sha256"]
            and str(testing) == info["testing"] == exposure["revision_test"]
            and str(reused) == info["reused_selected"] and info["noise"] == exposure["h3_seed"], detail)
    used += int(testing)
    delta = child_wins - parent_wins
    require(int(info["parent_wins"]) == parent_wins and int(info["wins"]) == child_wins
            and int(info["delta"]) == delta and info["candidate"] == (candidate or ""), detail)
    history.append(dict(shown=shown, candidate=candidate, delta=delta))
    after, waiting, _ = select(original, history)
    require(info["after"] == after and info["changed"] == str(after != before)
            and info["waiting"] == (waiting or "") and int(info["used_after"]) == used, detail)
    return used


def check_clip(clip, display, cfg, parent, sources, noise):
    arm = cfg["arm"]
    detail = f"Clip at {display['run']} step {display['step']}"
    mode = "ab" if arm == "B" else "cdg"
    source = "Imagination_" + mode.upper() + "/src/"
    require(clip["script_sha256"] == sources[source + "h3_generate.py"]
            and clip["prompt_parser_sha256"] == sources[source + "h3_prompt.py"], detail)
    require(clip["prompt_sha256"] == display["shown_prompt_sha256"]
            and clip["output_sha256"] == display["output_sha256"]
            and clip["h3_seed"] == display["h3_seed"]
            and int(clip["h3_seed_low32"]) == int(clip["h3_seed"]) & 0xFFFFFFFF, detail)
    video = arm == "B"
    require(clip["source_sha256"] == display["source_sha256" if video else "picture_sha256"]
            and json.loads(clip["condition_kinds"]) == (["image", "video"] if video else ["image"])
            and int(clip["source_frame_count"]) == (124 if video else 1)
            and json.loads(clip["qwen_frame_ids"]) == (list(range(0, 124, 12)) if video else [0]), detail)
    require(tuple(int(clip[k]) for k in ("width", "height", "fps", "length", "steps", "dit_calls_checked"))
            == (960, 544, 24, 124, 12, 12) and clip["sampler"] == "res_multistep"
            and clip["scheduler"] == "simple" and clip["reference_weight"] == "0.999"
            and float(clip["cfg"]) == float(clip["denoise"]) == 1.0 and clip["patch_count"] == "0", detail)
    # The full source RGB sequence contributes to cache identity in B/C/D.
    # Only B passes that sequence to the video model.
    config = {k: cfg[k] for k in ("arm", "first_reference", "steps", "width", "height", "seed",
                                   "task", "reference_weight")}
    key_data = dict(rgb=clip["rgb_key"], prompt=clip["prompt_sha256"], config=config)
    if arm == "G":
        require(clip["rgb_key"] == display["initial_rgb"], detail)
    else:
        key_data.update(program=parent["sha256"], request=display["request"], index=int(display["source_index"]))
    key = digest(json.dumps(key_data, sort_keys=True).encode())
    require(key == clip["key"] == display["key"], detail)
    seed = int(key[:15], 16)
    if arm == "D":
        seed = noise.setdefault((parent["step"], display["scene"]), seed)
    require(seed == int(clip["h3_seed"]), detail)


def power_stats(samples):
    wh = seconds = 0.0
    ordered = sorted(samples, key=lambda x: int(x["sample"]))
    require([int(x["sample"]) for x in ordered] == list(range(1, len(samples) + 1)), "Power sample order")
    for p, q in zip(ordered, ordered[1:]):
        gap = float(q["elapsed_s"]) - float(p["elapsed_s"])
        if 0 < gap <= 30 and p["power_w"] and q["power_w"]:
            wh += (float(q["power_w"]) + float(p["power_w"])) * 0.5 * gap / 3600
            seconds += gap
    return wh, seconds


def check_search(s, cfg_entry, data, prompts, sources, descriptions):
    run, task = s["run"], s["run"].split("-")[2]
    cfg, splits = cfg_entry["settings"], cfg_entry["splits"]
    arm = cfg["arm"]
    seed = int(s["seed"])
    require(run == f"minimax-{ARMS[arm]}-{task}-{seed}" and cfg["seed"] == seed and s["task"] == TASKS[task]
            and s["id"] == cfg_entry["id"] == f"{task}{SEEDS.index(seed)+1:02d}{arm}"
            and s["phase"] == cfg_entry["phase"] == ("AB" if arm in "AB" else "CDG"), run)
    require(not cfg["pilot"] and cfg["mutants"] == int(s["attempts"]) == 6
            and cfg["trial_calls"] == 4 and cfg["trial_episodes"] == 3
            and cfg["width"] == 960 and cfg["height"] == 544 and cfg["steps"] == 12
            and cfg["first_reference"] and cfg["reference_weight"] is None, run)
    base = 8100 if task == "tool" else 7100
    for i, (stage, n) in enumerate((("development", 10), ("validation", 10), ("heldout", 20))):
        require(splits[stage] == list(range(base + 100 * i, base + 100 * i + n)), run + " splits")
    stages = group(data["episodes"], "stage")
    dev = group(stages["development",], "step")
    for key, block in dev.items():
        block.sort(key=lambda x: int(x["scene"]))
        require([int(x["scene"]) for x in block] == splits["development"], f"{run} dev {key}")
    programs = unique(data["programs"], "step")
    require(set(dev) == set(programs) and len(programs) == int(s["children"]) + 1, run + " programs")
    for (step,), p in programs.items():
        require(all(x["candidate"] == p["sha256"] for x in dev[step,])
                and wins(dev[step,]) == round(10 * float(p["success_rate"])), f"{run} package {step}")
    require(wins(dev["0",]) == 0 and int(s["interrupted_attempts"]) == 0, run + " starting point")
    edits = unique(data["mutations"], "step")
    exposures = unique(data["exposures"], "step")
    revisions = unique(data["revisions"], "step")
    clips = unique(data["clips"], "key")
    pages = group(data["pages"], "step")
    trials = group(data["trials"], "step")
    physical_trials = group(stages["trial",], "step")
    require(set(edits) == set(exposures) == {(str(i),) for i in range(1, 7)}, run + " attempts")
    require(len(clips) == int(s["generations"]), run + " clip count")
    require(len(data["writers"]) == int(arm == "G"), run + " startup writer count")
    if arm == "G":
        writer = data["writers"][0]
        require(writer["writer_status"] == "ok" and writer["prompt_sha256"] == prompts[run, "0"]["normalized_sha256"]
                and writer["guide_sha256"] == "1e574f356716ad55612247ffb7bbccbcdb484ad96599d63c7dca1af186b1fab7"
                and writer["description_sha256"] == digest(descriptions[cfg["task"]].encode())
                and writer["picture_sha256"] == digest((ROOT / "inputs" / (task + ".png")).read_bytes())
                == exposures["1",]["picture_sha256"], run + " writer provenance")
    counts, history, noise, scopes = Counter(), defaultdict(list), {}, {}
    used = best = 0
    first_win = first_display = None
    for step in map(str, range(1, 7)):
        label = f"{run} step {step}"
        edit = edits[step,]
        display = exposures[step,]
        par = edit["parent_step"]
        parent = programs[par,]
        require(int(par) < int(step) and parent["accepted"] == "True", label + " parent")
        calls = [t for t in trials[step,] if not t["refused"]]
        require(len(calls) == int(edit["trial_calls"]) <= 4
                and all(len(json.loads(t["episodes"])) <= 3 for t in calls)
                and sum(int(t["physical_new"]) for t in calls) == len(physical_trials[step,]), label + " trials")
        if edit["status"] == "child":
            child = programs[step,]
            gained = sum(int(c["success"]) > int(p["success"]) for p, c in zip(dev[par,], dev[step,]))
            lost = sum(int(c["success"]) < int(p["success"]) for p, c in zip(dev[par,], dev[step,]))
            require(edit["child_sha256"] == child["sha256"] and edit["rate"] == child["success_rate"]
                    and edit["admitted"] == child["accepted"] and edit["gate"] == child["gate"]
                    and gained == int(edit["won_n"]) and lost == int(edit["lost_n"]), label + " child")
            best = max(best, wins(dev[step,]))
            if best and first_win is None:
                first_win = int(step)
        else:
            require(edit["status"] == "no_child" and (step,) not in programs
                    and edit["reason"] in ("no_change", "duplicate_package"), label + " empty attempt")
        require(best == round(float(edit["best"]) * 10), label + " running best")
        if edit["prompt_sha256"]:
            bound = prompts[run, step]
            require(edit["prompt_state"] == bound["binding"]
                    and edit["prompt_sha256"] == bound["normalized_sha256"], label + " prompt")
        failure = next((i for i, x in enumerate(dev[par,]) if x["success"] == "0"), None)
        if failure is None:
            expected = "no_failure"
            require(not display["scene"] and not display["source_sha256"], label + " failure")
        else:
            original = dev[par,][failure]
            require(display["scene"] == original["scene"] and int(display["source_index"]) == failure
                    and display["request"] == original["request"] and display["initial_rgb"] == original["initial_rgb"]
                    and display["source_sha256"] == original["rollout_sha256"], label + " failure")
            if arm == "G" and step == "1":
                expected = "paired"
                require(par == "0" and failure == 0, label + " first scene")
            elif arm in "AG":
                expected = "baseline"
            elif par == "0":
                expected = "template_has_no_prompt"
            else:
                state = edits[par,]["prompt_state"]
                expected = "paired" if state == "valid" else state
        require(edit["exposure"] == display["status"] == expected, label + " admission")
        require(len(pages[step,]) == int(display["page_count"]) == (0 if failure is None else 6)
                and all(page["key"] == display["key"] for page in pages[step,]), label + " pages")
        require((step,) in revisions if arm == "D" and expected == "paired" else (step,) not in revisions,
                label + " revision records")
        require(display["text_shown"] == str(arm == "D" and expected == "paired"), label + " text visibility")
        if expected != "paired":
            require(not display["key"] and not display["generation"], label + " unexpected clip")
            continue
        if first_display is None:
            first_display = int(step)
        original_hash = prompts[run, par]["normalized_sha256"]
        if arm == "D":
            info = revisions[step,]
            family = par, display["scene"]
            require(scopes.setdefault(family, info["scope"]) == info["scope"], label + " revision family")
            candidate = edit["prompt_sha256"] if edit["prompt_state"] == "valid" else None
            used = check_revision(info, display, original_hash, candidate, wins(dev[par,]),
                                  wins(dev[step,]), history[family], used, run)
        else:
            require(display["shown_prompt_sha256"] == original_hash, label + " shown prompt")
        key = display["key"]
        clip = clips[key,]
        check_clip(clip, display, cfg, parent, sources, noise)
        require(display["generation"] == ("same_run_reuse" if counts[key] else "new")
                and (counts[key] or clip["step"] == step), label + " cache")
        counts[key] += 1
    require(best == round(10 * float(s["best_dev"])) and sum(counts.values()) == int(s["paired_exposures"])
            and counts == {k: int(v["display_count"]) for (k,), v in clips.items()}, run + " totals")
    for record in stages["recheck",]:
        require(record["candidate"] == programs[record["step"],]["sha256"], run + " recheck identity")
    selected = [p for p in data["programs"] if p["selected"] == "True"]
    require(len(selected) == 1 and selected[0]["step"] == s["selected_step"]
            and selected[0]["sha256"] == s["selected_sha256"] and selected[0]["final_elite"] == "True"
            and float(selected[0]["success_rate"]) == float(s["selected_dev"]), run + " finalist")
    final = unique(data["final_checks"], "split")
    require(len({x["manifest_sha256"] for x in final.values()}) == 1, run + " frozen manifest")
    for stage in ("validation", "heldout"):
        block = stages[stage,]
        record = final[stage,]
        require(sorted(int(x["scene"]) for x in block) == splits[stage]
                and all(x["candidate"] == record["package_sha256"] == s["selected_sha256"]
                        and x["request"] == record["request"] for x in block)
                and record["frozen_at"] <= record["evaluated_at"] and record["status"] == "completed"
                and int(record["wins"]) == wins(block) and int(record["n"]) == len(block), run + " " + stage)
    held = stages["heldout",]
    require(wins(held) == int(s["heldout_wins"]) and int(s["heldout_count"]) == 20
            and wins(stages["validation",]) == round(10 * float(s["validation"])), run + " scores")
    wall = float(s["all_wall_s"])
    require(abs(wall - float(s["search_wall_s"]) - float(s["final_wall_s"])) < 0.000002, run + " timing")
    energy, covered = power_stats(data["power"])
    return dict(wins=wins(held), strict=sum(map(strict, held)) if task == "tool" else 0,
                clips=len(clips), displays=sum(counts.values()), wall=wall, search=float(s["search_wall_s"]),
                simulations=sum(len(stages[k,]) for k in ("development", "trial", "recheck")),
                energy=energy, covered=covered, first_display=first_display, first_success=first_win,
                tests=used, changes=sum(x["changed"] == "True" for x in revisions.values()),
                reused=sum(x["reused_selected"] == "True" for x in revisions.values()))


def check_report(base, data):
    """Match rows by value, independent of row order or the presence of Kling rows."""
    cost_counts = Counter((r["run"], r["stage"], r["step"]) for r in data["episodes"])
    costs = [dict(run=r, stage=t, step=s, episodes=str(n)) for (r, t, s), n in cost_counts.items()]
    compare = dict(searches=data["searches"], mutations=data["mutations"], clips=data["clips"],
                   development=[x for x in data["episodes"] if x["stage"] == "development"],
                   final=[x for x in data["episodes"] if x["stage"] in ("validation", "heldout")],
                   power=data["power"], prompts=data["revisions"], costs=costs)
    for table, actual in compare.items():
        target = [x for x in rows(table, base) if x["run"].startswith("minimax-")]
        require(target, "No MiniMax rows in " + table)
        columns = list(target[0])
        def project(items):
            return Counter(tuple(x[key] for key in columns) for x in items)
        require(project(actual) == project(target), "Report mismatch in " + table + ".csv")
    return list(compare)


def calculate(report_data=None):
    integrity()
    data = {name: rows(name) for name in ("searches", "episodes", "mutations", "programs", "clips",
            "exposures", "revisions", "writers", "pages", "final_checks", "power", "trials")}
    settings = load(CONFIG / "searches.json")
    require(set(load(CONFIG / "overlays.json")) == set(settings), "Overlay coverage")
    for phase in ("ab", "cdg"):
        environment = load(CONFIG / (phase + "-environment.json"))
        for item in environment["python"].values():
            require(digest((CONFIG / item["file"]).read_bytes()) == item["sha256"], "Package lock")
    descriptions = load(CONFIG / "descriptions.json")
    sources = {x["source_file"]: x["sha256"] for x in rows("sources")}
    expected = {f"minimax-{method}-{task}-{seed}" for method in ARMS.values()
                for task in TASKS for seed in SEEDS}
    require(len(data["searches"]) == len(expected) and set(settings) == expected
            and {x["run"] for x in data["searches"]} == expected, "Cohort")
    for name, records in data.items():
        require({x["run"] for x in records} <= expected, f"Unknown runs in {name}")
    require(Counter(x["status"] for x in data["mutations"]) == {"child": 176, "no_child": 4}, "Attempts")
    require(len(unique(data["clips"], "output_sha256")) == 55 and len(data["pages"]) == 1056,
            "Media identity")
    require(len(data["power"]) == 5920 and len(data["trials"]) == 710, "Resource records")
    check_episodes(data["episodes"])
    prompts = check_sources(data)
    grouped = {name: group(records, "run") for name, records in data.items()}
    flags = {x["run"]: x["flagged"] for x in data["final_checks"] if x["split"] == "heldout"}
    for block in group(data["searches"], "phase", "task").values():
        ordered = sorted(block, key=lambda x: int(x["ordinal"]))
        require([flags[x["run"]] for x in ordered] == ["False"] + ["True"] * (len(block) - 1),
                "Held-out shared-task flags")
    results = {}
    for s in data["searches"]:
        key = s["run"]
        subset = {name: records[key,] for name, records in grouped.items()}
        results[key] = check_search(s, settings[key], subset, prompts, sources, descriptions)
    totals = {}
    for arm, method in ARMS.items():
        tool = [results[f"minimax-{method}-tool-{seed}"] for seed in SEEDS]
        peg = [results[f"minimax-{method}-peg-{seed}"] for seed in SEEDS]
        cohort = tool + peg
        by_seed = [x["wins"] for x in tool]
        wins_tool = sum(by_seed)
        if arm == "A":
            baseline = wins_tool
        coverage = 100 * sum(x["covered"] for x in cohort) / sum(x["wall"] for x in cohort)
        require(99.7 < coverage <= 100, method + " power coverage")
        totals[arm] = dict(method=method, tool_by_seed=by_seed, tool_wins=wins_tool,
                           tool_pct=round(100 * wins_tool / 60, 2),
                           delta_pp=round(100 * (wins_tool - baseline) / 60, 2),
                           strict_wins=sum(x["strict"] for x in tool), peg_wins=sum(x["wins"] for x in peg),
                           clips=sum(x["clips"] for x in cohort), displays=sum(x["displays"] for x in cohort),
                           search_episodes=round(mean(x["simulations"] for x in cohort), 2),
                           search_min=round(mean(x["search"] / 60 for x in cohort), 2),
                           total_min=round(mean(x["wall"] / 60 for x in cohort), 2),
                           gpu_Wh=round(mean(x["energy"] for x in cohort), 2), coverage_pct=round(coverage, 3))
    # Published values are regression targets only. All calculations above use episode records.
    reference = {
        "A": ([11, 7, 13], 28, 0, 0, 29.40, 9.78),
        "G": ([3, 16, 9], 20, 6, 6, 33.85, 25.28),
        "B": ([6, 11, 13], 30, 12, 27, 46.58, 80.34),
        "C": ([9, 10, 12], 30, 13, 30, 40.06, 40.20),
        "D": ([1, 7, 10], 18, 24, 27, 47.24, 59.82),
    }
    for arm, group_result in totals.items():
        require(group_result["peg_wins"] == 0 and tuple(group_result[k] for k in
                ("tool_by_seed", "strict_wins", "clips", "displays", "total_min", "gpu_Wh"))
                == reference[arm], "Reported totals for " + arm)
    history = {r: {k: v[k] for k in ("first_success", "first_display")} for r, v in results.items()
               if "-tool-" in r and r.split("-")[1] in ("edit", "frame", "joint")}
    early = sum(y["first_success"] is not None and y["first_success"] < y["first_display"]
                for y in history.values())
    revisions = {k: sum(x[k] for x in results.values()) for k in ("tests", "changes", "reused")}
    require(revisions == dict(tests=11, changes=3, reused=0) and early == 5, "Secondary outcomes")
    repeated = [x for x in data["exposures"] if x["run"] == "minimax-edit-tool-5197" and x["key"]]
    require(len({x["key"] for x in repeated}) == 1 and sorted(int(x["step"]) for x in repeated) == [2, 3, 4, 5, 6],
            "Repeated display at seed 5197")
    matched = check_report(report_data, data) if report_data is not None else []
    return dict(by_arm=totals, physical_episodes=STAGES, revisions=revisions,
                before_first_display=early, first_steps=history, matched_report_tables=matched)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="write the complete computed summary to stdout")
    parser.add_argument("--report-data", type=Path, help="directory of manuscript CSV tables to cross-check")
    args = parser.parse_args()
    adjacent = ROOT.parent / "report" / "analysis" / "data"
    report = args.report_data if args.report_data is not None else (adjacent if adjacent.is_dir() else None)
    result = calculate(report)
    if args.json:
        print(json.dumps(result, indent=2))
        return
    print("Verified 30 searches, 180 attempts, 206 program records and 4,911 simulator episodes.")
    print("Held-out successes per seed on PullCubeTool (3107, 5197, 7901). All PegInsertionSide results are 0/60.")
    print("Arm   By seed        Wins    Rate%  Delta pp  Strict  Clips  Shows  Min/run   GPU Wh")
    for arm, v in result["by_arm"].items():
        seeds = " ".join(f"{n:2}" for n in v["tool_by_seed"])
        delta = f"{v['delta_pp']:+.2f}" if arm != "A" else "--"
        print(f"{arm:5} {seeds:12} {v['tool_wins']:2}/60   {v['tool_pct']:5.2f}  {delta:>8}  "
              f"{v['strict_wins']:3}/60  {v['clips']:5}  {v['displays']:5}  {v['total_min']:7.2f}  {v['gpu_Wh']:7.2f}")
    print("55 distinct clips, 90 displays. 5/9 later-video tool searches succeeded before the first display.")
    print("11 prompt tests, 3 changes of preference, 0 later uses of winning revisions.")
    if result["matched_report_tables"]:
        print("Matched manuscript tables: " + ", ".join(result["matched_report_tables"]) + ".")


if __name__ == "__main__":
    main()
