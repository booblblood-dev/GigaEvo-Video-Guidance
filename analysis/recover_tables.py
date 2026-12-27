"""Post-seal accounting for one interrupted worker in the December cohort.

This adapter operates on reads in memory, never on a file. It supplies four
documented trial receipts missing from a cancellation record, handles one
unassigned slot request, and keeps durations with no common clock unavailable.
All scores, parentage, logs, manifests and the preregistered checks stay intact.
Only the named search takes this path. All other runs use the original reader.
"""
from collections import Counter
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import collect
import dataset

TAG = "tool03K"
PRIOR = "717a2a8432ec4302901ae61ae9646c5e"
RESUMED = "dccca496f42946ccb588afbe420e7be8"
PLUS7 = dt.timezone(dt.timedelta(hours=7))
STOCK_ENRICH = dataset.enrich
STOCK_ROWS = collect.rows
STOCK_COST = collect.event_cost
STOCK_LOAD = dataset.load


def queue_actions(folder, keys):
    """The worker printed its local time in UTC+7, with millisecond precision."""
    found = {rid: {} for rid in keys}
    fmt = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) INFO (claimed|completed) (ev-\w+)\b")
    for path in (folder / "logs").glob("*.log"):
        for line in path.read_text(errors="replace").splitlines():
            match = fmt.match(line)
            if match and match[3] in keys:
                date, stage, rid = match.groups()
                value = dt.datetime.strptime(date, "%Y-%m-%d %H:%M:%S,%f").replace(tzinfo=PLUS7)
                assert stage not in found[rid]
                found[rid][stage] = value.timestamp()
    assert all(x["completed"] > x["claimed"] for x in found.values())
    return found


def transcript_trials(folder):
    reports, = (folder / "agent.rl1").glob("*.stdout")
    invocations = []
    for line in STOCK_ROWS(reports):
        item = line.get("item") or {}
        if line["type"] != "item.completed" or item.get("type") != "command_execution":
            continue
        if "qd-try --episodes" not in item.get("command", ""):
            continue
        assert item["exit_code"] == 0
        pattern = r"Trial (\d+) on development episodes \[([\d, ]+)\]: completed, success (\d+)/(\d+)"
        m = re.search(pattern, item["aggregated_output"], re.I)
        assert m and int(m[1]) == len(invocations) + 1
        invocations.append(([int(x) for x in m[2].split(",")], int(m[3]), int(m[4])))
    return invocations


def reconstruct(run, queue, root):
    """Require the exact cancellation, slot order, receipts and restart that were observed."""
    cfg = collect.js(root / "settings.json")
    assert root.name == TAG and cfg["task"] == "pull_cube_tool" and cfg["seed"] == 7901
    old, new = (run / "mutations" / k for k in (PRIOR, RESUMED))
    events = STOCK_ROWS(run / "study_events.jsonl")
    ledger = STOCK_ROWS(run / "mutation_attempts.jsonl")
    cancelled, = (x for x in ledger if x["event"] == "cancelled")
    assert cancelled["mutation_id"] == PRIOR and cancelled["reason"] == "rate_limit_interrupted"
    assert not cancelled.get("rate_limited_trials") and not cancelled.get("trial_evaluations")
    assert sum(x["event"] == "infra_rate_limited" for x in ledger) == 5
    completed = [e for e in ledger if e["event"] in ("child", "no_child")]
    assert len(completed) == 6 and completed[4]["mutation_id"] == RESUMED
    assert completed[4]["parent_id"] == cancelled["parent_id"]
    assert all(e["mutation_id"] != PRIOR for e in completed)
    prior = collect.direct_events(events, PRIOR)
    slot_events = [e for e in prior if e["event"].startswith("session_")]
    assert [e["event"] for e in slot_events] == ["session_requested", "session_slot", "session_end"] * 5 + ["session_requested"]
    assert all(e["status"] == "rate_limited" and e["usage"]["output"] is None for e in slot_events[2::3])
    assert slot_events[-1]["attempt"] == 6 and prior[-1] == slot_events[-1]
    timeline = STOCK_ROWS(root / "progress.jsonl")
    resume, = [x for x in timeline if x["phase"] == "resume"]
    assert resume["raw"] < timeline[0]["raw"] and resume["mono"] < timeline[0]["mono"]
    assert resume["ts"] > slot_events[-1]["ts"]
    assert sum(y["raw"] < x["raw"] for x, y in zip(timeline, timeline[1:])) == 1
    new_slot = next(e for e in collect.direct_events(events, RESUMED) if e["event"] == "session_slot")
    assert new_slot["ts"] > resume["ts"]
    views = [collect.js(d / "imagination/delivery.json")["images"] for d in (old, new)]
    assert len(views[0]) == 12 and views[0] == views[1]
    assert not (old / "context").exists()
    for entry in views[0]:
        assert dataset.sha(new / "context" / entry["file"]) == entry["sha256"]
        assert dataset.sha(new / "context" / entry["png"]) == entry["png_sha256"]
    native = list(old.glob("agent.rl*/*.images.json"))
    assert len(native) == 5
    for p in native:
        assert [x["sha256"] for x in collect.js(p)["images"]] == [x["sha256"] for x in views[0]]
    def normalized(d):
        return re.sub(r"gigaevo-mutation-[\w-]+", "gigaevo-mutation-<tmp>", (d / "prompt.md").read_text())
    assert normalized(old) == normalized(new)
    proof = [collect.js(d / "imagination/evidence.json") for d in (old, new)]
    for k in ("parent_id", "parent_sha256", "source_sha256", "step", "index"):
        assert proof[0][k] == proof[1][k]
    assert proof[0]["step"] == 5
    records = {p.stem: collect.js(p) for p in (old / "trial_results").glob("ev-*.json")}
    claims = queue_actions(queue, records)
    invoked = transcript_trials(old)
    assert len(records) == len(invoked) == cfg["trial_calls"] == 4
    source = collect.js(root / "resolved.json")["splits"]["development"]
    counts = Counter(collect.js(p)["source_request_id"]
                     for p in (queue / "episode_checkpoints").rglob("attempt_*.result.json"))
    trials = []
    for j, rid in enumerate(sorted(records, key=lambda x: claims[x]["claimed"])):
        rec = records[rid]
        assert collect.js(queue / "results" / (rid + ".json")) == rec
        assert rec["request_id"] == rid and rec["status"] == "completed" and rec["split"] == "development"
        a, b = claims[rid]["claimed"], claims[rid]["completed"]
        assert slot_events[1]["ts"] < a < b < slot_events[2]["ts"]
        episodes = [source.index(x["seed"]) for x in rec["requested"]]
        final = collect.records(rec["episodes"])
        wins = sum(r["outcome"] == "success" for r in final.values())
        assert (episodes, wins, len(final)) == invoked[j]
        assert counts[rid] == len(final) == len(episodes) <= cfg["trial_episodes"]
        trials.append(dict(call=j+1, request_id=rid, episodes=episodes, package_sha256=rec["candidate_sha256"],
                           status=rec["status"], success_rate=wins / len(final),
                           recovered=True, worker_claimed_utc=dataset.utc(a), worker_done_utc=dataset.utc(b),
                           worker_wall_s=round(b-a, 3)))
    shared = set(records) & {t["request_id"] for t in completed[4]["trial_evaluations"] if t.get("request_id")}
    assert len(shared) == 1
    rid, = shared
    assert len(records[rid]["requested"]) == 2
    assert collect.js(new / "trial_results" / (rid + ".json")) == records[rid]
    assert sum(counts[k] for k in records) == 11
    recovery = dict(id=TAG, step=5, cancelled=PRIOR, new_mutation=RESUMED,
                    parent_sha256=proof[0]["parent_sha256"],
                    prompt_sha256_without_workspace=hashlib.sha256(normalized(old).encode()).hexdigest(),
                    identical_attachments=12, command_receipts=len(trials), physical_episodes=11,
                    repeated_request=rid, repeated_episodes=2, missing_token_reports=5,
                    first_rate_limit_utc=slot_events[2]["utc"], last_unassigned_request_utc=slot_events[-1]["utc"],
                    resume_utc=resume["utc"], first_new_slot_utc=new_slot["utc"],
                    rate_limit_to_resume_wall_s=collect.elapsed(slot_events[2], resume),
                    last_request_to_resume_wall_s=collect.elapsed(slot_events[-1], resume),
                    first_slot_to_new_slot_wall_s=collect.elapsed(slot_events[1], new_slot),
                    worker_wall_s=round(sum(x["worker_wall_s"] for x in trials), 3),
                    trial_receipts=trials)
    return recovery, views[0]

def cost_for_assigned(events):
    if events and events[-1]["event"] == "session_requested" and events[-1].get("mutation") == PRIOR:
        assert events[-1]["attempt"] == 6 and events[-2]["event"] == "session_end"
        return STOCK_COST(events[:-1])
    return STOCK_COST(events)


def recover_enrich(root, ordinal):
    if root.name != TAG:
        return STOCK_ENRICH(root, ordinal)
    root = root.resolve()
    run = root / "run"
    facts, old_views = reconstruct(run, root / "queue", root)
    old_packet = run / "mutations" / PRIOR / "imagination/delivery.json"

    def for_collection(path):
        result = STOCK_ROWS(path)
        if path == run / "mutation_attempts.jsonl":
            cancelled, = (x for x in result if x.get("mutation_id") == PRIOR and x["event"] == "cancelled")
            # Only the cost reader sees this derived list. The event table still reads the original.
            cancelled["rate_limited_trials"] = facts["trial_receipts"]
        if path == root / "progress.jsonl":
            # Never subtract boot-local clocks on different boots. Select the reader's UTC fallback.
            result[0].pop("raw")
            result[0].pop("mono")
        return result

    def for_context(path):
        value = STOCK_LOAD(path)
        if path == old_packet:
            # The original scratch context was removed by the coordinator. No substitute is
            # used for any input of a completed attempt. References are attached below.
            return dict(value, images=[])
        return value

    with patch.object(collect, "rows", for_collection), patch.object(collect, "event_cost", cost_for_assigned), \
            patch.object(dataset, "load", for_context):
        data = STOCK_ENRICH(root, ordinal)
    search, = data["searches"]
    assert search["interrupted_attempts"] == 1 and search["missing_usage"] == search["rate_limits"] == 5
    assert search["incomplete_sessions"] == 0 and not search["session_usage_complete"]
    assert search["search_mono_s"] is None and search["search_raw_clock_s"] is None
    # Session duration includes all calls. Separating qd-try is impossible for the interrupted one.
    search["known_trial_s"] = search["trial_s"]
    search["trial_s"] = search["sol_excl_trial_s"] = search["overhead_s"] = None
    search["interrupted_trial_worker_wall_s"] = facts["worker_wall_s"]
    search["limit_to_resume_wall_s"] = facts["rate_limit_to_resume_wall_s"]
    for row in data["progress"]:
        if row["step"] >= 5:
            row["known_trial_s"], row["trial_s"] = row["trial_s"], None
    for row in data["interruptions"]:
        row["trial_s"] = None
        row["n_recovered_calls"] = len(facts["trial_receipts"])
    old_context, = (x for x in data["contexts"] if x["mutation"] == PRIOR)
    old_context.update(file_count=len(old_views), native_bytes=sum(x["bytes"] for x in old_views),
                       original_png_bytes=sum(x.get("png_bytes", x["bytes"]) for x in old_views),
                       missing_scratch_context=True)
    search["mutation_file_bytes"] += old_context["native_bytes"]
    restored = [x for x in data["attachments"] if x["mutation"] == RESUMED]
    assert len(restored) == len(old_views)
    for saved, x in zip(old_views, restored):
        assert saved["sha256"] == x["file_sha256"]
        data["attachments"].append(dict(x, mutation=PRIOR, interrupted=True,
                                        pixel_reference=RESUMED, original_scratch_missing=True))
    old_calls = [x for x in data["trials"] if x["mutation"] == PRIOR]
    assert len(old_calls) == 4 and sum(x["physical_new"] for x in old_calls) == 11
    reused, = [x for x in data["trials"] if x["mutation"] == RESUMED and x["request_id"] == facts["repeated_request"]]
    assert reused["cache_reused_request"] and reused["physical_new"] == 0
    assert sum(x["physical_new"] for x in data["trials"]) == search["trial_attempts"]
    assert sum(1 for x in data["episodes"] if x["stage"] in ("trial", "development", "recheck")) == search["paid_evaluations"]
    assert len(data["attempts"]) == 6 and all(x["mutation"] != PRIOR for x in data["attempts"])
    for split in ("validation", "heldout"):
        file, = (run / "final" / split).glob("*.json")
        answer = collect.js(file)
        assert answer["success_rate"] == search[split] == answer["n_success"] / answer["n_episodes"]
    data["recovery_accounting"].append(dict(series="AK", task=search["task"], arm=search["arm"],
                                             seed=search["seed"], pilot=False, **facts))
    return data


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    # dataset.main also checks all preregistered digests, the sealed registry and split counts.
    with patch.object(dataset, "enrich", recover_enrich):
        dataset.main()
