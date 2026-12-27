"""Cross-platform checks on the published data. No simulation or planner imports."""
from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import random
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OLD = ROOT / "data/public"
HEX = re.compile(r"[0-9a-f]{64}")
N = 100


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def tabular(data):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, list(data[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    return buf.getvalue().encode()


def validate_inputs():
    sealed = read(HERE / "protocol.json")
    fingerprint = sha((HERE / "protocol.json").read_bytes())
    assert fingerprint == (HERE / "protocol.sha256").read_text().split()[0]
    plan = sealed["design"]
    assert plan["scenes"] == random.Random(20261224).sample(range(10_000_000, 2**31 - 1), N)
    assert len(set(plan["scenes"])) == N and len(plan["programs"]) == 6
    assert len(plan["order"]) == 6 and set(plan["order"]) == set(plan["programs"])
    for filename, code in plan["files"].items():
        assert sha((ROOT / filename).read_bytes()) == code, filename
    assert all(r["overlap"] == 0 and r["maximum"] < min(plan["scenes"])
               for r in sealed["prior_scene_inventory"])
    for name in ("episodes", "responses", "final_episodes"):
        assert not set(plan["scenes"]).intersection(int(r["scene"]) for r in rows(OLD / (name + ".csv")))
    old = [r for r in rows(OLD / "final_episodes.csv")
           if r["task"] == "pull_cube_tool" and r["stage"] == "heldout"]
    selected = {r["id"]: r for r in rows(OLD / "searches.csv") if r["task"] == "pull_cube_tool"}
    index = read(ROOT / "programs/index.json")
    assert set(plan["programs"]) == set(selected) and len(old) == 120
    assert len(set(r["scene"] for r in old)) == 20
    assert len({pkg["simulator_config_sha256"] for pkg in plan["programs"].values()}) == 1
    for tag, pkg in plan["programs"].items():
        assert pkg == index[tag]
        assert selected[tag]["selected_sha256"] == pkg["sha256"]
        assert pkg["seed"] == int(selected[tag]["seed"])
        subset = [r for r in old if r["id"] == tag]
        assert len({r["scene"] for r in subset}) == len(subset) == 20
        assert all(r["candidate"] == pkg["sha256"] and r["arm"] == tag[-1] for r in subset)
    return sealed, fingerprint, old


def check_row(r, tag, pkg, receipt):
    assert (r["id"], r["arm"], int(r["search_seed"])) == (tag, tag[-1], pkg["seed"])
    assert int(r["selected_step"]) == pkg["step"]
    assert r["candidate_sha256"] == pkg["sha256"] and r["request_id"] == receipt["request_id"]
    assert r["attempt"] == "0" and r["sandbox"] == "landlock+seccomp"
    assert all(HEX.fullmatch(r[f]) for f in ("initial_rgb", "video_sha256", "checkpoint_sha256"))
    assert r["rgb_verified"] == r["pts_verified"] == r["ticks_verified"] == "1"
    assert r["success"] in ("0", "1")
    won = r["success"] == "1"
    assert r["outcome"] == ("success" if won else "task_failure")
    assert won == (float(r["audit_cube_base_xy_m"]) < 0.6)
    steps = int(r["steps"])
    assert 1 <= steps <= 100 and (won or steps == 100)
    assert float(r["sim_s"]) == steps / 20
    assert int(r["audit_samples"]) == steps * 5 and int(r["audit_hz"]) == 100
    assert 0 < int(r["frames"]) <= 120
    grasp = int(r["audit_grasp_and_tool_cube_ticks"])
    for k in ("audit_tool_cube_ticks", "audit_tool_grasp_ticks"):
        assert 0 <= grasp <= int(r[k]) <= steps * 5
    assert 0 <= int(r["audit_robot_cube_ticks"]) <= steps * 5


def validate(folder):
    assert __debug__
    sealed, fingerprint, old = validate_inputs()
    cfg = sealed["design"]
    audit = read(folder / "audit.json")
    assert audit["protocol_sha256"] == fingerprint
    assert audit["episodes_sha256"] == sha((folder / "episodes.csv").read_bytes())
    assert audit["journal_sha256"] == sha((folder / "journal.jsonl").read_bytes())
    assert audit["activation_calls_to_models"] == audit["extra_fal_cost_usd"] == 0
    assert all(audit[k] is True for k in ("all_pixels_checked", "all_ticks_checked", "all_fair_sandboxes"))
    log = [json.loads(line) for line in (folder / "journal.jsonl").read_bytes().splitlines()]
    times = [datetime.fromisoformat(r["utc"]) for r in log]
    assert times == sorted(times) and datetime.fromisoformat(sealed["created_utc"]) < times[0]
    assert log[0]["event"] == "packages_checked" and log[0]["protocol"] == fingerprint
    assert log[-1]["event"] == "complete" and log[-1]["episodes"] == 600
    finished = [r for r in log if r["event"] == "completed"]
    assert [r["tag"] for r in finished] == cfg["order"]
    assert len(set(r["request"] for r in finished)) == 6
    raw = rows(folder / "episodes.csv")
    assert len(raw) == audit["episodes"] == audit["videos"] == 600
    assert len(set(r["checkpoint_sha256"] for r in raw)) == 600
    assert set(audit["programs"]) == set(cfg["order"])
    for i, done in enumerate(finished):
        tag = done["tag"]
        pkg = cfg["programs"][tag]
        receipt = audit["programs"][tag]
        assert receipt["id"] == tag and receipt["request_id"] == done["request"]
        assert receipt["result_sha256"] == done["sha256"]
        assert receipt["elapsed_s"] == done["elapsed_s"] > 0
        assert receipt["checkpoints"] == receipt["verified_videos"] == N
        part = raw[i*N:(i+1)*N]
        assert sha(tabular(part)) == receipt["verified_table_sha256"]
        assert [int(r["scene"]) for r in part] == cfg["scenes"]
        assert dict(Counter(r["outcome"] for r in part)) == receipt["outcomes"]
        assert sum(int(r["frames"]) for r in part) == receipt["verified_frames"]
        for r in part:
            check_row(r, tag, pkg, receipt)
    assert sum(int(r["frames"]) for r in raw) == audit["decoded_frames"]
    for s in cfg["scenes"]:
        group = [r for r in raw if int(r["scene"]) == s]
        assert len({r["id"] for r in group}) == 6
        assert len({r["initial_rgb"] for r in group}) == 1
        assert len({r["audit_cube_base_initial_xy_m"] for r in group}) == 1
    first = {r["initial_rgb"] for r in raw}
    assert len(first) == audit["distinct_initial_rgb"] == audit["same_initial_rgb_all_six"] == N
    assert first.isdisjoint(r["final_initial_rgb"] for r in rows(OLD / "final_episodes.csv"))
    return raw, old, audit, (times[-1] - times[0]).total_seconds()
