"""Read-only admission checks before validation, also used on exported runs."""
import hashlib
import json
import math
import sys
from pathlib import Path


def read(p):
    return json.loads(p.read_bytes())


def rows(p):
    return [json.loads(b) for b in p.read_bytes().splitlines() if b.strip()]


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_packet(m, name):
    packet = read(m / "imagination" / name)
    ctx = m / "context"
    images = packet["images"]
    for pos, entry in enumerate(images):
        assert entry["order"] == pos
        for key in ("file", "png"):
            p = ctx / entry[key]
            assert not p.is_symlink() and p.resolve().is_relative_to(ctx.resolve())
            expected = entry["sha256" if key == "file" else "png_sha256"]
            assert digest(p) == expected, p
    assert len({x["file"] for x in images}) == len(images)
    return images


def check_native(m, expected):
    receipts = list((m / "agent").glob("*.images.json"))
    assert receipts, ("missing native attachment receipt", m.name)
    for path in receipts:
        rec = read(path)
        assert rec["review_requirement_satisfied"] == bool(expected)
        assert [x["sha256"] for x in rec["images"]] == expected
        assert all(x["delivery"] == "native_attachment" for x in rec["images"])


def check_launch(run, m, ev, native, baseline, events, cancelled, cfg):
    folder = m / "imagination"
    seed = run / "seed_video"
    fal = seed / "fal"
    pic = digest(seed / "frame.png")
    prompt = digest(seed / "prompt.txt")
    assert ev["index"] == 0 and ev["parent_mutation_id"] is None
    assert ev["picture_sha256"] == pic == digest(folder / "frame.png")
    assert ev["prompt_sha256"] == prompt
    writers = [e for e in events if e["event"] == "writer_end" and e["status"] == "ok"]
    writer, = writers
    saved = read(seed / "receipt.json")
    assert saved["status"] == "ok" and saved["session_id"] == writer["session_id"]
    assert saved["usage"]["num_turns"] == 1
    assert saved["binding"] == writer["binding"]
    binding = saved["binding"]
    assert binding["picture_sha256"] == pic
    for name in ("request", "description"):
        assert digest(seed / (name + ".txt")) == binding[name + "_sha256"]
    assert digest(seed / "original.txt") == saved["final_sha256"]
    assert saved["normalized_sha256"] == prompt
    check_native(seed / ("call-%02d" % writer["attempt"]), [pic])

    spec = read(fal / "request.json")
    rec = read(fal / "receipt.json")
    meta = read(fal / "media.json")
    starts = [e for e in events if e["event"] == "fal_start"]
    assert starts and writer["ts"] <= starts[0]["ts"]
    assert {e["mutation"] for e in [writer, *starts]} <= {m.name} | cancelled
    assert all(e["key"] == ev["cache_key"] for e in starts)
    assert ev["generation"] in ("new", "same_run_reuse")
    assert ev["alternative"] == "seed_video/fal/clip.mp4"
    assert spec["key"] == rec["key"] == ev["cache_key"]
    payload = {k: v for k, v in spec.items() if k != "key"}
    runtime = {k: cfg[k] for k in ("arm", "height", "width", "seed", "task")}
    material = json.dumps([runtime, payload], sort_keys=True, ensure_ascii=False).encode()
    assert hashlib.sha256(material).hexdigest() == spec["key"]
    assert spec["schema"] == 1 and spec["endpoint_id"] == "kling/v4.5-preview/image-to-video"
    assert spec["resolution"] == "480p" and spec["duration"] == 5
    assert spec["picture_sha256"] == pic and spec["prompt_sha256"] == prompt
    assert spec["prompt"].encode() == (seed / "prompt.txt").read_bytes()
    assert rec["status"] == "ok" and rec["request_id"] == ev["fal_request_id"] != ""
    assert 0 <= float(rec["cost_usd"]) == ev["cost_usd"] <= 0.33 + 1e-8
    assert digest(fal / "clip.mp4") == rec["output_sha256"] == ev["output_sha256"] == meta["output_sha256"]
    pts = meta["pts_s"]
    assert 24 <= len(pts) == meta["frames"] == len(meta["rgb_sha256"]) <= 400
    assert abs(pts[0]) <= 0.1 and all(a < b for a, b in zip(pts, pts[1:]))
    assert math.isclose(meta["fps"], (len(pts) - 1) / (pts[-1] - pts[0]))
    assert math.isclose(meta["duration_s"], len(pts) / meta["fps"]) and abs(meta["duration_s"] - 5) <= 0.2
    expected = [min(range(len(pts)), key=lambda j: abs(pts[j] - (pts[0] + i * (pts[-1] - pts[0]) / 23)))
                for i in range(24)]
    pages = ev["demo_pages"]
    assert len(pages) == 6 and all(len(p["rows"]) == 4 for p in pages)
    tiles = [x for page in pages for x in page["rows"]]
    assert len(set(expected)) == 24 and [x["frame"] for x in tiles] == expected == meta["sample_indices"]
    assert [x["pts_s"] for x in tiles] == [pts[i] for i in expected]
    assert [x["file"] for x in native] == ["demo/frame.png", *(f"demo/{i:02d}.webp" for i in range(1, 7))]
    assert [x["png_sha256"] for x in native] == [pic, *(p["sha256"] for p in pages)]

    stage = read(folder / "stage.json")
    result = read(m / "coding_agent_result.json")
    assert stage["status"] == "ok" and stage["session_id"] == result["session_id"]
    assert stage["session_id"] and saved["session_id"] and saved["session_id"] != stage["session_id"]
    assert digest(folder / "strategy.txt") == stage["strategy_sha256"] and (folder / "strategy.txt").read_bytes().strip()
    assert digest(m / "prompt.md") == stage["initial_prompt_sha256"]
    assert digest(m / "baseline_prompt.md") == stage["baseline_prompt_sha256"]
    assert stage["started_raw"] <= stage["sealed_raw"] <= stage["unlocked_raw"] <= stage["ended_raw"]
    assert stage["view_image_calls"] >= len(baseline)
    assert stage["prompt_opened"]
    assert all(v["opened"] for v in stage["views"])
    assert sorted((v["file"], v["sha256"]) for v in stage["views"]) == sorted(
        (x["file"], x["sha256"]) for x in baseline)
    return rec["request_id"], ev["cost_usd"]


def verify(run, cfg):
    if not __debug__:
        raise RuntimeError("Run checks without -O")
    branch = cfg["arm"]
    assert branch in ("A", "K")
    attempts = rows(run / "mutation_attempts.jsonl")
    committed = [x["mutation_id"] for x in attempts if x["event"] in ("evaluated", "no_child")]
    cancelled = {x["mutation_id"] for x in attempts if x["event"] == "cancelled"}
    assert len(set(committed)) == len(committed) == cfg["mutants"]
    assert set(committed).isdisjoint(cancelled)
    events = rows(run / "study_events.jsonl")
    images = real = 0
    delivered = []
    cost = 0.0
    request_id = None
    for step, mid in enumerate(committed, 1):
        m = run / "mutations" / mid
        folder = m / "imagination"
        ev = read(folder / "evidence.json")
        assert ev["arm"] == branch and ev["step"] == step and ev["mutation_id"] == mid
        paired = branch == "K" and step == 1
        assert paired == (ev["status"] == "paired") == bool(ev.get("alternative"))
        assert not (folder / "prompt.txt").exists()
        native = check_packet(m, "delivery.json")
        check_native(m, [x["sha256"] for x in native])
        images += len(native)
        baseline = check_packet(m, "baseline_delivery.json") if paired else native
        assert all(x["file"].startswith("attachments/") and x["file"].endswith(".webp") for x in baseline)
        assert [(x["png"], x["png_sha256"]) for x in baseline if x["png"].startswith("sequence/")] == [
            ("sequence/" + p["file"], p["sha256"]) for p in ev["pages"]]
        real += len(baseline)
        if paired:
            assert len(ev["pages"]) == 6
            request_id, cost = check_launch(run, m, ev, native, baseline, events, cancelled, cfg)
            delivered.append(step)
        else:
            assert not ev.get("demo_pages") and not (m / "context/demo").exists()
            assert not (m / "baseline_prompt.md").exists()
            assert not any((folder / f).exists() for f in ("strategy.txt", "stage.json", "baseline_delivery.json"))
    starts = sum(x["event"] == "fal_start" for x in events)
    writers = sum(x["event"] == "writer_end" for x in events)
    if branch == "A":
        assert not writers and not starts and not (run / "seed_video").exists()
    assert delivered == ([1] if branch == "K" else [])
    return dict(delivery_checked=True, steps=len(committed), interruptions=len(cancelled), native_images=images,
                real_files_available=real, calls=starts, paired_steps=delivered, clips=len(delivered),
                strategy_saved=bool(delivered), writer_calls=writers, request_id=request_id, cost_usd=cost)


if __name__ == "__main__":
    for top in map(Path, sys.argv[1:]):
        print(top.name, verify(top / "run", read(top / "settings.json")))
