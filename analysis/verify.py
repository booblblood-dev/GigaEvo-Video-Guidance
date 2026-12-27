"""Offline reproduction of the public analysis, without running any candidate.

Requires Python >= 3.11 (standard library only). Reads only the files in this
release. Raw simulator frames and the unredacted runs are checked separately
with checks/render_media.py and checks/audit.py on the research machine.
"""
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

from compare import ROOT, analyze, get, table, grouped
from diagnostics import compute


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def files_of(path):
    assert path.is_dir() and path.resolve().is_relative_to(ROOT)
    result = {}
    for f in path.rglob("*"):
        assert not f.is_symlink() and f.resolve().is_relative_to(ROOT)
        if f.is_file() and "__pycache__" not in f.parts:
            raw = f.read_bytes().decode("utf-8")
            result[f.relative_to(path).as_posix()] = raw
    return result


def packages(report):
    """Independent implementation of the upstream genome/1 canonical hash."""
    inventory = table("program_files")
    infos = {(p["id"], p["step"]): p for p in table("programs")}
    attempts = {(p["id"], p["step"]): p for p in table("attempts")}
    assert len(inventory) == len(infos) == 84 and len(attempts) == 72
    imports, calls = Counter(), Counter()
    seen = set()
    for row in inventory:
        tag, step = row["id"], row["step"]
        pair = tag, step
        assert pair not in seen
        seen.add(pair)
        data = report["runs"][tag]
        expected = infos[pair]
        folder = Path("programs") / tag if row["selected"] else Path("programs/history") / tag / f"{step:02d}"
        assert folder.as_posix() == row["path"]
        files = files_of(ROOT / folder)
        assert {"main.py", "embodiment.py"} <= files.keys()
        payload = {"schema": "genome/1", "files": files}
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        assert digest == expected["sha256"] == row["sha256"], folder
        assert expected["selected"] == row["selected"] == (step == data["selected_step"])
        if row["selected"]:
            assert digest == data["selected_sha256"]
        if not step:
            assert digest == data["template_sha256"]
        else:
            attempt = attempts[pair]
            assert attempt["child_sha256"] == digest
            assert attempt["rate"] == expected["success_rate"]
            assert attempt["admitted"] == expected["accepted"] and attempt["gate"] == expected["gate"]
            assert 0 <= attempt["parent_step"] < step
            assert infos[tag, attempt["parent_step"]]["success_rate"] == attempt["parent_rate"]
        for file, content in files.items():
            if file.endswith(".py"):
                tree = ast.parse(content)
                compile(tree, file, "exec")
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imports.update(a.name for a in node.names)
                    elif isinstance(node, ast.ImportFrom):
                        imports[node.module] += 1
                    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                        calls[node.func.id] += 1
    assert set(infos) == seen
    print("Verified 12 starting packages and all 72 children, including the 12 selected planners.")
    print("Static import list:", ", ".join(sorted(imports)))
    print("Direct calls named open, eval, exec, __import__:", sum(calls[x] for x in ("open", "eval", "exec", "__import__")))


def evidence(report):
    """Rebuild the 84 development rates and trace the 12 single-use evaluations."""
    data = table("responses")
    dev = grouped([r for r in data if r["stage"] == "development"], "id", "step")
    assert len(dev) == 84
    for program in table("programs"):
        episodes = dev[program["id"], program["step"]]
        base = 7100 if program["id"].startswith("peg") else 8100
        assert sorted(x["scene"] for x in episodes) == list(range(base, base+10))
        assert all(x["candidate"] == program["sha256"] for x in episodes)
        assert sum(x["success"] for x in episodes) == round(10*program["success_rate"])
    finals = {(r["id"], r["stage"], r["scene"]): r for r in data if r["stage"] in ("heldout", "validation")}
    assert len(finals) == 360
    for r in table("final_episodes"):
        assert finals[r["id"], r["stage"], r["scene"]] == r
    path = ROOT / "data/public/heldout_ledger.jsonl"
    assert sha(path) == get(ROOT / "data/public/inventory.json")["ledger"]["public_sha256"]
    ledger = [json.loads(x) for x in path.read_bytes().splitlines()]
    assert len(ledger) == 36
    completed = set()
    last_by_task = {}
    packages = get(ROOT / "programs/index.json")
    checks = grouped(table("final_checks"), "id", "split")
    for i in range(0, len(ledger), 3):
        freeze, first, last = ledger[i:i+3]
        assert [x["event"] for x in (freeze,first,last)] == ["freeze", "heldout_start", "heldout_end"]
        tag = freeze["id"]
        assert tag == first["id"] and tag not in completed
        assert first["start_id"] == last["start_id"] and last["status"] == "completed"
        decision, = checks[tag, "heldout"]
        prior = last_by_task.get((first["task"], first["protocol"]))
        # A freeze records a planner before access to the test set. Reuse of the
        # task protocol is checked on heldout_start, not on freeze.
        assert freeze["flagged"] is False and not freeze["override_reason"]
        assert decision["flagged"] == first["flagged"] == bool(prior)
        assert decision["flagged"] == report["runs"][tag]["heldout_flag"]
        if prior:
            assert first["override_reason"] == (
                "Independent search in the registered A/K acquisition series " + tag +
                ". Same fixed task and protocol. One held-out per frozen search.")
            assert first["reasons"] == [
                f"single allowed held-out run already used for this task and protocol (by planner "
                f"{prior['package'][:12]}, run {prior['id']}/repo/runs/{prior['run']})"]
        else:
            assert not first["reasons"] and not first["override_reason"]
        last_by_task[first["task"], first["protocol"]] = first
        assert decision["manifest_sha256"] == freeze["manifest"] == first["manifest"]
        assert all(r["package"] == report["runs"][tag]["selected_sha256"] for r in (freeze,first,last))
        assert all(r["task"] == packages[tag]["simulator_config_sha256"] for r in (freeze,first,last))
        assert {r["request"] for key,r in finals.items() if key[:2] == (tag,"heldout")} == {last["request_id"]}
        completed.add(tag)
    assert completed == set(packages) and len(last_by_task) == 2
    print("Rebuilt all 84 development rates and traced one held-out evaluation per search.")
    shots = grouped(table("episodes"), "id")
    errors = [x for batch in shots.values() for x in batch if x["outcome"] == "planner_exception"]
    assert all(x["stage"] == "trial" for x in errors)
    assert Counter((x["arm"], x["planner_error"]) for x in errors) == {
        ("A", "BadAction"): 2, ("K", "IndexError"): 2, ("K", "ValueError"): 3}
    trials = table("trials")
    refused, = [x for x in trials if x["refused"]]
    assert refused["refused"] == "call budget used (4 of 4)" and refused["physical_new"] == 0
    assert not refused["request_id"]
    cancelled = [x for x in trials if x["status"] == "cancelled"]
    assert len(cancelled) == 5 and sum(r["physical_new"] for r in cancelled) == 14
    evals = {(r["id"], r["request"]): r for r in table("evaluations")}
    for trial in cancelled:
        receipt = evals[trial["id"], trial["request_id"]]
        assert receipt["status"] == "completed" and receipt["stage"] == "trial"
        assert receipt["physical_attempts"] == trial["physical_new"]
    assert sum(x["physical_new"] for x in trials) == 601
    print("Verified 601 trial episodes, 7 draft exceptions, 5 cancelled calls and 1 budget refusal.")
    audit = {r["id"]: r for r in table("audit")}
    assert set(shots) == set(audit) == completed
    for tag in sorted(completed):
        log = get(ROOT / "checks" / ("media-" + tag + ".json"))
        contents = list(log["entries"].values())
        assert not log["errors"] and log["clips"] == len(contents) == audit[tag]["media"]
        assert log["frames"] == sum(x["frames"] for x in contents) == audit[tag]["frames"]
        assert all(x["rgb_verified"] and x["pts_verified"] and x["physical_ticks_verified"] for x in contents)
        received = Counter((x["sha256"], x["frames"]) for x in shots[tag] if x["sha256"])
        assert received == Counter((x["video_sha256"], x["frames"]) for x in contents)
    print("Verified the 12 recording logs against the hashes and frame counts of the physical episodes.")
    replay = get(ROOT / "data/verification/replays.json")
    assert len(replay) == 12 and {r["id"] for r in replay} == set(packages)
    for r in replay:
        tag = r["id"]
        original, = [e for e in dev[tag, r["selected_step"]] if e["scene"] == r["scene"]]
        assert original["candidate"] == r["candidate"] == packages[tag]["sha256"]
        assert r["outcome_matches"] == (original["outcome"] == r["outcome"])
        assert r["steps_match"] == (original["steps"] == r["steps"])
        assert r["reference_video_sha256"] == original["video_sha256"]
        assert r["video_matches"] == (r["replay_video_sha256"] == r["reference_video_sha256"])
        assert r["outcome_matches"] and r["steps_match"] and r["video_matches"]
        assert r["scene"] == (7100 if tag.startswith("peg") else 8100)
        assert r["selected_step"] == report["runs"][tag]["selected_step"]
        assert r["sandbox"] == original["sandbox"] == "landlock+seccomp"
    assert sum(r["frames"] for r in replay) == 1212
    clean = get(ROOT / "data/verification/replays_clean.json")
    assert len(clean) == len(replay) and all(x["wall_s"] > 0 for x in clean + replay)
    def evidence_only(rows):
        return [{k: v for k, v in x.items() if k != "wall_s"} for x in rows]
    assert evidence_only(clean) == evidence_only(replay)
    print("Verified 12 development-only replays in both installations, including steps and video hashes.")


def kling():
    data = get(ROOT / "data/verification/kling.json")
    records = get(ROOT / "data/verification/billing.json")["events"]
    assert len(data["clips"]) == len(records) == len(set(x["example_sha256"] for x in data["clips"])) == 8
    assert len({c["request_id_sha256"] for c in data["clips"]}) == 8
    assert sum(c["pilot"] for c in data["clips"]) == 2
    assert set(records) == {c["tag"] for c in data["clips"]}
    attempts = {(x["id"], x["step"]): x for x in table("attempts")}
    for c in data["clips"]:
        tag = c["tag"]
        folder = ROOT / "examples" / tag
        assert folder.resolve().is_relative_to(ROOT / "examples")
        assert c["request_id_sha256"] == records[tag]["request_id_sha256"]
        assert c["cost_total_usd"] == records[tag]["cost_total_usd"]
        for file, key in (("frame.png", "frame_sha256"), ("clip.mp4", "example_sha256"),
                          ("prompt.txt", "input_prompt_sha256"), ("strategy.txt", "strategy_sha256")):
            assert sha(folder / file) == c[key]
        assert c["source_tick"] == 0 and c["frames"] == 121 and c["fps"] == 24
        assert c["strategy_before_code"] and c["same_session"] and c["only_first"]
        seq = data["samples"][tag]
        assert len(seq) == c["sample_count"] == 24
        assert seq[0]["frame"] == 0 and seq[-1]["frame"] == 120
        assert all(a["frame"] < b["frame"] for a, b in zip(seq, seq[1:]))
        if not c["pilot"]:
            step = attempts[tag, 1]
            assert c["paired_start_identical"] and step["exposure"] == "paired"
            assert c["strategy_sha256"] == step["strategy_sha256"]
            assert c["tick0_rgb_sha256"] == step["initial_rgb"]
    print("Verified all 8 image, prompt, clip and strategy packages and their billing references.")


def recordings():
    folder = ROOT / "examples/simulator"
    samples = get(folder / "index.json")
    final = {(r["id"], r["scene"]): r for r in table("final_episodes") if r["stage"] == "heldout"}
    seen = set()
    for p in samples:
        for member in ("standard", "video"):
            x = p[member]
            fn = folder / x["file"]
            assert fn.parent == folder and x["file"] not in seen
            assert sha(fn) == x["preview_sha256"]
            seen.add(x["file"])
            record = final[x["id"], x["scene"]]
            assert x["initial_rgb"] == record["final_initial_rgb"]
            assert x["ticks"][0] == 0 and x["ticks"][-1] == 5 * record["steps"]
            assert all(x[k] == record[k] for k in ("candidate", "success", "video_sha256", "seed", "task", "steps"))
        assert p["standard"]["initial_rgb"] == p["video"]["initial_rgb"]
        assert p["standard"]["scene"] == p["video"]["scene"] == p["scene"]
    assert seen == {p.name for p in folder.glob("*.mp4")} and len(seen) == 18
    print(f"Verified the hashes and simulator references of {len(seen)} video previews.")


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    summary = ROOT / "data/results"
    hashes = (summary / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert [s.split("  ")[1] for s in hashes] == ["summary.json", "RESULTS.md", "searches.csv"]
    for entry in hashes:
        expected, file = entry.split("  ")
        assert sha(summary / file) == expected, file
    report = analyze()
    registration = get(ROOT / "data/preregistration.json")["sources"]
    variants = [name for name, digest in registration.items() if sha(ROOT / name) != digest]
    print("Registered source hashes matched:", len(registration)-len(variants), "of", len(registration))
    if variants:
        print("Verified one-line substitutions of local path defaults in:", ", ".join(variants))
    assert get(ROOT / "data/results/comparison.json") == report
    diag = compute()
    assert get(ROOT / "data/results/diagnostics.json") == diag
    for split, expected in (("heldout", 120), ("validation", 60)):
        starts = diag["starts"][split]
        assert starts["pairs"] == starts["matching_pairs"] == expected
        assert starts["scenes"] == starts["matching_all_six"] == expected // 3
    print("Recomputed results from tables, including 240 held-out and 120 validation episodes.")
    print("Held-out difference in percentage points: %.6f" % report["primary_pp"])
    packages(report)
    evidence(report)
    kling()
    recordings()
    folder = ROOT / "transfer"
    sys.path.insert(0, str(folder))
    from analyze import build as verify_transfer
    from gallery import check as verify_examples, page as render_gallery
    from validate_transfer import rows as transfer_rows
    extension = verify_transfer(folder / "data")
    samples = verify_examples(transfer_rows(folder / "data/episodes.csv"), decode=False)
    assert (folder / "Rollouts.html").read_bytes() == render_gallery(samples, False)
    result = extension["transfer"]["primary"]
    print("Verified 600 additional PullCubeTool episodes. Standard %d, video %d, gain %.6f pp."
          % (result["standard"], result["video"], result["diff_pp"]))
    print("All offline checks passed.")


if __name__ == "__main__":
    main()
