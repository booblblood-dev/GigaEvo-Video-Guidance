"""Whitelist an auditable public dataset and executable packages from the local sealed exports.

Run with the research worker Python from WSL. No external API or evaluation.
"""
import csv
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys
from gigaevo_robotics.contracts.genome import PackageSnapshot

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/public"
sys.path.insert(0, str(ROOT / "checks"))
from check_submission import SECRET
PREFIX = "id task seed arm "
FIELDS = {
    "searches": """ordinal attempts children valid_children no_child interrupted_attempts incomplete_sessions
        initial best_dev selected_dev selected_minus_best validation heldout heldout_count heldout_wins heldout_flag
        heldout_minus_dev mean_best first_observed first_step first_programs first_simulations first_sessions first_wall_s
        improvements regressions lost_scenes won_scenes worse ties accepted final_elites unique_parents depth
        generations paired_exposures paid_evaluations dev_attempts recheck_attempts trial_attempts trial_calls
        refused_trials validation_attempts heldout_attempts calibration_attempts all_attempts
        sessions num_turns tokens input_total input_uncached cache_read output reasoning missing_usage rate_limits
        mutation_sessions writer_sessions writer_tokens writer_elapsed_s search_wall_s final_wall_s all_wall_s
        strategy_s mutation_s_incl_trial coding_tokens fal_cost_usd baseline_views fal_s trial_s sol_incl_trial_s
        official_s overhead_s max_dev_subgoal selected_dev_subgoal validation_subgoal heldout_subgoal
        program_error_episodes generations_reused start_utc search_close_utc finish_utc selected_sha256
        template_sha256 task_digest restore_count session_usage_complete max_vram_mib max_temp_c""",
    "attempts": """step parent_step status agent_status parent_rate rate delta gate admitted best archive_best
        won_n lost_n elite_count added_lines removed_lines wall_s sol_s trial_s trial_calls images exposure
        sessions tokens missing_usage rate_limits writer_tokens writer_elapsed_s strategy_s baseline_views
        fal_s initial_rgb child_sha256 strategy_sha256""",
    "progress": """step point programs simulations selection_simulations recheck_after_result wall_s selection_wall_s
        sessions tokens best_dev current_archive_best max_dev_subgoal writer_tokens strategy_s fal_s""",
    "intervals": """role step attempt status start_utc end_utc wall_s duration_s interrupted nested_in_session
        tokens input_uncached output cache_read reasoning num_turns""",
    "sessions": """step role turns commands tool_events messages warnings stream_errors reconnect_events
        transport_fallbacks finished_turns failed_turns transcript_sha256""",
    "trials": """step call interrupted request_id episodes package_sha256 cache_reused_request physical_new refused
        status success_rate duration_s recovered worker_claimed_utc worker_done_utc worker_wall_s""",
    "events": "stream ordinal event utc wall_from_start_s step status",
    "programs": """step depth iteration selected final_elite accepted gate sha256 success_rate program_errors is_valid
        subgoal_progress next_subgoal_progress py_files py_lines py_bytes""",
    "final_checks": """split package_sha256 manifest_sha256 status flagged sandbox_required n wins rate
        result_sha256 seed_protocol""",
    "evaluations": """stage step request sha256 status requested physical_attempts episodes successes rate
        program_errors scenes success_ids result_sha256""",
    "contexts": """step interrupted model effort cli status integrity_violations permission_denials request_sha256
        code_diff_sha256 history_records file_count native_bytes released_count released_bytes""",
    "episodes": """stage step request scene attempt outcome success steps physical_s elapsed_s frames sha256 trace_sha256
        sandbox candidate planner_error""",
}
DIAG = """sandbox failure_category furthest_subgoal next_subgoal subgoal_progress next_subgoal_progress
    grasp_steps gripper_close_events eef_travel_m audit_samples audit_hz audit_peg_grasp_ticks audit_robot_peg_ticks
    audit_peg_box_ticks audit_robot_box_ticks audit_peg_head_in_channel audit_peg_in_channel_ticks audit_peg_depth_m
    audit_peg_max_depth_in_channel_m audit_peg_min_head_linf_m audit_peg_head_linf_m audit_hole_half_width_m
    audit_peg_half_width_m audit_peg_half_length_m audit_peg_axis_cos audit_peg_front_section_fits
    audit_peg_front_section_present audit_peg_entry_margin_m audit_peg_first_grasp_tick audit_peg_box_first_tick
    audit_robot_peg_first_tick audit_robot_box_first_tick audit_robot_cube_first_tick audit_tool_first_grasp_tick
    audit_robot_tool_first_tick audit_tool_cube_first_tick
    audit_tool_grasp_ticks audit_robot_tool_ticks audit_tool_cube_ticks audit_robot_cube_ticks
    audit_robot_tool_and_tool_cube_ticks audit_grasp_and_tool_cube_ticks audit_cube_base_initial_xy_m
    audit_cube_base_min_xy_m audit_cube_base_xy_m audit_cube_z_m""".split()


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def jsonout(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True) + "\n").encode()
    assert not SECRET.search(raw)
    path.write_bytes(raw)


def field(x):
    if x is None:
        return ""
    if isinstance(x, str):
        assert not (x.startswith(("=", "+", "-", "@", "\t")) or "/" in x and x.startswith("/"))
        assert not SECRET.search(x.encode()) and "@" not in x and "\\Users\\" not in x
        return x
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def dump(name, data, columns=None):
    assert data
    keys = columns or list(dict.fromkeys(k for row in data for k in row))
    with (OUT / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(keys)
        w.writerows([[field(row.get(k)) for k in keys] for row in data])
    print(f"{name:<22}", len(data), flush=True)


def package(run, pr):
    origin = run / pr["path"]
    assert origin.resolve().is_relative_to((run / "programs").resolve())
    sha = PackageSnapshot.from_directory(origin).sha256
    assert sha == pr["sha256"]
    name = run.name
    dest = ROOT / "programs" / name if pr["selected"] else ROOT / "programs/history" / name / f'{pr["step"]:02d}'
    for file in sorted(origin.rglob("*")):
        if not file.is_file():
            continue
        assert not file.is_symlink() and file.suffix.lower() in (".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml")
        content = file.read_bytes()
        assert not SECRET.search(content)
        if file.suffix == ".py":
            compile(content, str(file.relative_to(origin)), "exec")
        target = dest / file.relative_to(origin)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            assert target.read_bytes() == content
        else:
            target.write_bytes(content)
    assert PackageSnapshot.from_directory(dest).sha256 == sha
    return dest.relative_to(ROOT).as_posix()


def pack(data):
    index, result = {}, []
    for pr in data["programs"]:
        tag = pr["id"]
        run = ROOT / "runs" / tag
        assert re.fullmatch(r"(?:peg|tool)0[123][AK]", tag)
        path = package(run, pr)
        result.append(dict(id=tag, step=pr["step"], sha256=pr["sha256"], path=path, selected=pr["selected"]))
        if pr["selected"]:
            assert tag not in index
            chosen = read(run / "final-sealed.json")
            assert chosen["sha256"] == pr["sha256"] and chosen["chosen"] == pr["program"]
            selected = next(x for x in data["episodes"] if x["id"] == tag and x["stage"] == "heldout")
            cp = read(run / selected["checkpoint_path"])
            assert cp["candidate_sha256"] == pr["sha256"]
            index[tag] = dict(task=pr["task"], seed=pr["seed"], step=pr["step"], sha256=pr["sha256"],
                              simulator_config_sha256=cp["simulator_config_sha256"])
    assert len(index) == 12
    jsonout(ROOT / "programs/index.json", index)
    dump("program_files", result)


def episode_data(data):
    physical = {(x["id"], x["checkpoint_path"]): x for x in data["episodes"]}
    ret = []
    for row in data["returned_episodes"]:
        if not row["official_for_scene"]:
            continue
        diag = row["diagnostics"] or {}
        cp = physical.get((row["id"], row["checkpoint_path"]))
        first = None
        if row["stage"] in ("heldout", "validation"):
            assert cp and cp["outcome"] == row["outcome"] and cp["scene"] == row["scene"]
            assert cp["candidate"] == row["candidate"]
            file = ROOT / "runs" / row["id"] / row["checkpoint_path"]
            assert digest(file) == cp["trace_sha256"] and read(file)["result"]["outcome"] == row["outcome"]
            if cp.get("meta_path"):
                video = read(ROOT / "runs" / row["id"] / cp["meta_path"])
                assert video["video_sha256"] == cp["sha256"] and video["frame_ticks"][0] == 0
                first = video["rgb_sha256"][0]
                assert re.fullmatch("[0-9a-f]{64}", first)
        fields = (PREFIX + "stage step scene request attempt outcome success steps candidate reused_from_other_request").split()
        ret.append({**{k: row[k] for k in fields}, "video_sha256": cp["sha256"] if cp else None,
                    "final_initial_rgb": first,
                    **{k: diag.get(k) for k in DIAG}})
    dump("responses", ret)
    final = [x for x in ret if x["stage"] in ("heldout", "validation")]
    assert len(final) == len({(x["id"], x["stage"], x["scene"]) for x in final}) == 360
    dump("final_episodes", sorted(final, key=lambda x: (x["id"], x["stage"], x["scene"])))

def validate(data):
    ids = read(ROOT / "data/preregistration.json")["order"]
    rows = data["searches"]
    assert ids == [row["id"] for row in rows] and len(set(ids)) == 12
    assert len(data["attempts"]) == 72 and len(data["progress"]) == 108
    assert len(data["strategies"]) == len(data["clips"]) == 6 and len(data["demo_frames"]) == 144
    assert len({x["session_id"] for x in data["sessions"] if x.get("session_id")}) == sum(
        bool(x.get("session_id")) for x in data["sessions"])
    assert all(x["model"] == "gpt-6.1-sol" and x["effort"] == "medium"
               for x in data["contexts"] if not x["interrupted"])
    assert sum(x["stage"] == "heldout" and x["official_for_scene"] for x in data["returned_episodes"]) == 240
    assert sum(x["stage"] == "validation" and x["official_for_scene"] for x in data["returned_episodes"]) == 120
    allproof = []
    for row in rows:
        tag = row["id"]
        run = ROOT / "runs" / tag
        attempts = [x for x in data["attempts"] if x["id"] == tag]
        assert [x["step"] for x in attempts] == list(range(1, 7))
        assert [x["step"] for x in attempts if x["exposure"] == "paired"] == ([1] if tag.endswith("K") else [])
        assert row["generations_reused"] == 0
        monitor, = [a for a in data["audit"] if a["id"] == tag]
        report, packet = monitor["report"], monitor["delivery"]
        assert report["passed"] and packet["delivery_checked"]
        assert packet["steps"] == report["mutations"] == 6
        media = read(ROOT / "checks" / ("media-" + tag + ".json"))
        assert not media["errors"]
        assert all(all(v[k] for k in ("physical_ticks_verified", "pts_verified", "rgb_verified"))
                   for v in media["entries"].values())
        checkpoints = [x for x in data["episodes"] if x["id"] == tag and x["sha256"]]
        assert Counter(x["sha256"] for x in checkpoints) == Counter(v["video_sha256"] for v in media["entries"].values())
        proof = dict(id=tag, passed=True, files=report["files_checked"], media=media["clips"],
                     frames=media["frames"], code_steps=report["mutations"], writer_calls=packet["writer_calls"],
                     fal_calls=packet["calls"], paired_steps=packet["paired_steps"],
                     inspected=report["visible_files_inspected"], native_images=packet["native_images"],
                     strategy=packet["strategy_saved"], interruptions=packet["interruptions"])
        allproof.append(proof)
        log = read(run / "run/final/heldout_ledger.json")["entries"]
        assert sum(x["status"] == "completed" for x in log) == 1
        for split, expected in (("validation", 10), ("heldout", 20)):
            final, = (run / "run/final" / split).glob("*.json")
            sealed = read(final)
            assert sealed["n_episodes"] == expected
            assert sealed["planner_sha256"] == row["selected_sha256"]
            outcomes = {}
            for e in sorted(sealed["evaluation_result"]["episodes"], key=lambda x: x["attempt"]):
                outcomes[e["episode"]["seed"]] = e["outcome"]
            assert len(outcomes) == expected
            counted = sum(result == "success" for result in outcomes.values())
            assert counted == sealed["n_success"] and row[split] == counted / expected
            assert outcomes == {e["scene"]: e["outcome"] for e in data["returned_episodes"]
                                if e["id"] == tag and e["stage"] == split and e["official_for_scene"]}
    dump("audit", allproof)


def publish_ledger():
    # The upstream override text contains the previous run's absolute home path.
    # Preserve the flags, exact justifications and the previous run identifier.
    source = ROOT / "data/heldout_ledger.jsonl"
    records = [json.loads(x) for x in source.read_bytes().splitlines()]
    redactions = 0
    for row in records:
        if row.get("reasons"):
            reason, = row["reasons"]
            msg, tail = reason.split(", run /", 1)
            parts = tail.removesuffix(")").split("/")
            assert parts[-3:-1] == ["repo", "runs"] and re.fullmatch("(peg|tool)0[123][AK]", parts[-4])
            assert re.fullmatch(r"ab\.local-\d{8}T\d{6}-[a-f0-9]+", parts[-1])
            row["reasons"] = [msg + ", run " + "/".join(parts[-4:]) + ")"]
            redactions += 1
    assert len(records) == 36 and redactions == 10
    target = OUT / "heldout_ledger.jsonl"
    body = "".join(json.dumps(r, sort_keys=True) + "\n" for r in records).encode()
    assert b"/home/" not in body and not SECRET.search(body)
    target.write_bytes(body)
    return dict(raw_sha256=digest(source), public_sha256=digest(target), normalized_paths=redactions)


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    path = ROOT / "data/all/tables.json.gz"
    assert digest(path) == read(ROOT / "data/results/summary.json")["source_sha256"]
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    OUT.mkdir(exist_ok=True, parents=True)
    validate(data)
    for name, keys in FIELDS.items():
        records = data[name]
        if name == "episodes":
            # Never include stack traces or the generated program's arbitrary strings.
            records = [dict(r, planner_error=(r.get("diagnostics") or {}).get("planner_error")) for r in records]
            assert all(r["planner_error"] in (None, "IndexError", "ValueError", "BadAction") for r in records)
        if name == "trials":
            assert all(r.get("refused") in (None, "call budget used (4 of 4)") for r in records)
        dump(name, records, (PREFIX + keys).split())
    episode_data(data)
    pack(data)
    facts, = data["recovery_accounting"]
    jsonout(ROOT / "data/verification/recovery.json", facts)
    totals = {k: len(v) for k, v in data.items()}
    jsonout(OUT / "inventory.json", dict(local_tables=totals, source_sha256=digest(path), ledger=publish_ledger(),
                                         tables={f.name: digest(f) for f in sorted(OUT.glob("*.csv"))}))


if __name__ == "__main__":
    main()
