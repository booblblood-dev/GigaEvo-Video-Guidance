"""Post hoc diagnostics on fixed programs. Never changes any ManiSkill outcome.

Distances are in meters unless labelled otherwise. The last-state threshold tests
are cross-checks for this dataset. Only the benchmark decides success. Contact
means the magnitude of net force on at least one rigid pair exceeded 1 mN in a
100 Hz sample. Both modalities use the evaluator's private data, after search.
"""
import argparse
from collections import Counter
import json
from statistics import mean, median

from compare import ROOT, TASKS, ARMS, SEEDS, analyze, table, grouped, get


def starts(final):
    result = {}
    for split in ("validation", "heldout"):
        subset = [e for e in final if e["stage"] == split]
        cells = grouped(subset, "task", "seed", "scene")
        distinct = grouped(subset, "task", "scene")
        assert all(len(x) == 2 and {r["arm"] for r in x} == set(ARMS) for x in cells.values())
        assert all(len(x) == 6 for x in distinct.values())
        def consistent(x):
            return all(r["final_initial_rgb"] for r in x) and len({r["final_initial_rgb"] for r in x}) == 1
        result[split] = dict(pairs=len(cells), matching_pairs=sum(consistent(x) for x in cells.values()),
                             scenes=len(distinct), matching_all_six=sum(consistent(x) for x in distinct.values()))
    return result


def labeled_groups(rows, fn):
    return dict(sorted(Counter(fn(e) for e in rows).items()))


def peg(rows):
    """x relative to the aperture origin = observed depth from front - half length."""
    entered = [e for e in rows if e["audit_peg_in_channel_ticks"] > 0]
    best = max(entered, key=lambda e: e["audit_peg_max_depth_in_channel_m"], default=None)
    threshold = [e["audit_peg_half_length_m"] - .015 for e in rows]
    transverse_margin = [e["audit_hole_half_width_m"] - e["audit_peg_half_width_m"] for e in rows]
    for e, required in zip(rows, threshold):
        pos = e["audit_peg_depth_m"] >= required
        within = e["audit_peg_head_linf_m"] <= e["audit_hole_half_width_m"]
        assert e["success"] == (pos and within)
    def location(e):
        if e["success"]:
            return "success"
        if e["audit_peg_in_channel_ticks"]:
            return "center_entered_without_success"
        if e["audit_peg_box_ticks"]:
            return "box_contact_without_entry"
        if e["audit_peg_grasp_ticks"]:
            return "grasp_without_box_contact"
        return "no_grasp_contact_or_entry"
    return dict(n=len(rows), failure_or_success=labeled_groups(rows, location),
                depth_required_mm=[1000*min(threshold), 1000*max(threshold)],
                side_clearance_mm=[1000*min(transverse_margin), 1000*max(transverse_margin)],
                axis_aligned_final_section_fits=sum(e["audit_peg_front_section_fits"] for e in rows),
                front_section_testable=sum(e["audit_peg_front_section_present"] for e in rows),
                peak_in_channel_mm=1000*best["audit_peg_max_depth_in_channel_m"] if best else None,
                peak_example=dict(id=best["id"], scene=best["scene"],
                                  required_mm=1000*(best["audit_peg_half_length_m"] - .015)) if best else None,
                first_grasp_median_tick=median(e["audit_peg_first_grasp_tick"] for e in rows if e["audit_peg_grasp_ticks"]))


def tool(rows):
    for e in rows:
        assert e["success"] == (e["audit_cube_base_xy_m"] < .6)
        assert e["audit_cube_base_initial_xy_m"] > .6
    wins = [e for e in rows if e["success"]]
    touch = [e for e in rows if e["audit_tool_cube_ticks"]]
    def state(e):
        if e["success"]:
            return "success"
        if e["audit_tool_cube_ticks"]:
            return "tool_contact_short_of_goal"
        if e["audit_tool_grasp_ticks"]:
            return "grasp_without_cube_contact"
        return "no_grasp_or_cube_contact"
    def direct(e):
        return bool(e["audit_robot_cube_ticks"])
    return dict(n=len(rows), failure_or_success=labeled_groups(rows, state),
                with_tool_only=sum(e["audit_grasp_and_tool_cube_ticks"] > 0 and not direct(e) for e in wins),
                wins_also_direct=sum(direct(e) for e in wins),
                wins_no_tool_contact=sum(not e["audit_tool_cube_ticks"] for e in wins),
                wins_grasp_and_contact=sum(e["audit_grasp_and_tool_cube_ticks"] > 0 for e in wins),
                first_contact_median_tick=median(e["audit_tool_cube_first_tick"] for e in touch),
                contact_median_ticks=median(e["audit_tool_cube_ticks"] for e in touch),
                wrong_way_after_contact=sum(e["audit_cube_base_xy_m"] > e["audit_cube_base_initial_xy_m"]+.001
                                            for e in touch),
                within_5cm_after_failure=sum(.6 <= e["audit_cube_base_xy_m"] < .65 for e in rows),
                initial_median=median(e["audit_cube_base_initial_xy_m"] for e in rows),
                final_median=median(e["audit_cube_base_xy_m"] for e in rows),
                movement_median=median(e["audit_cube_base_initial_xy_m"]-e["audit_cube_base_xy_m"] for e in rows),
                steps_median_success=median(e["steps"] for e in wins) if wins else None)


def spatial(rows):
    cells = grouped(rows, "scene")
    by_config = {}
    for scene, parts in sorted(cells.items()):
        assert len(parts) == 6 and sorted(r["seed"] for r in parts) == sorted(list(SEEDS)*2)
        outcomes = {a: [int(r["success"]) for r in sorted(parts, key=lambda r: r["seed"]) if r["arm"] == a]
                    for a in ARMS}
        by_config[str(scene)] = {**outcomes, "gain": sum(outcomes["K"])-sum(outcomes["A"])}
    return dict(by_config=by_config, frequency_of_difference=dict(sorted(
        Counter(str(x["gain"]) for x in by_config.values()).items())),
        video_ahead=sum(x["gain"] > 0 for x in by_config.values()),
        standard_ahead=sum(x["gain"] < 0 for x in by_config.values()),
        ties=sum(x["gain"] == 0 for x in by_config.values()),
        seen_at_least_once={a: sum(any(x[a]) for x in by_config.values()) for a in ARMS},
        solved_every_time={a: sum(all(x[a]) for x in by_config.values()) for a in ARMS})


def compute():
    study = analyze()
    final = table("final_episodes")
    held = [e for e in final if e["stage"] == "heldout"]
    assert len(held) == 240 and all(e["audit_samples"] == e["steps"]*5 and e["audit_hz"] == 100 for e in held)
    out = dict(starts=starts(final), tasks={})
    attempts = grouped(table("attempts"), "id")
    for t, f in zip(TASKS, (peg, tool)):
        rows = [e for e in held if e["task"] == t]
        stats = {"scenes": spatial(rows)}
        for a in ARMS:
            records = [e for e in rows if e["arm"] == a]
            tags = sorted({e["id"] for e in records})
            studies = [study["runs"][i] for i in tags]
            d = f(records)
            assert sum(d["failure_or_success"].values()) == 60
            assert d["failure_or_success"].get("success", 0) == study["tasks"][t][a]["wins"]
            d.update(steps_selected=[r["selected_step"] for r in studies],
                     first_success_steps=[r["first_step"] for r in studies],
                     first_development_wins=[round(r["first_best"]*10) for r in studies],
                     candidates_achieving_any_success=sum(c["rate"] > 0 for tag in tags for c in attempts[tag]),
                     archive_gate=dict(Counter(c["gate"] for tag in tags for c in attempts[tag])),
                     by_seed={str(r["seed"]): f([e for e in records if e["id"] == r["id"]]) for r in studies})
            stats[a] = d
        out["tasks"][t] = stats
    return out


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    data = compute()
    path = ROOT / "data/results/diagnostics.json"
    if args.write:
        path.write_bytes((json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode())
    else:
        assert get(path) == data
    print(data["starts"])
    for t, v in data["tasks"].items():
        for a in ARMS:
            print(t, a, v[a]["failure_or_success"])
    print("Diagnostics verified.")
