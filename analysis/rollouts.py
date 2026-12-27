"""Pick paired simulator recordings by a deterministic rule, without scoring the images.

Within each task take the first available pair (search seed, scene) for each
distinct joint outcome. Then include the maximum in-channel depth of each arm,
a success without measured tool contact and a cube below table height, if found.
Every chosen comparison shows the same initial state.
The gallery uses web-compatible previews. The raw RGB videos stay in the archive.
"""
import argparse
import base64
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess as sp

import av
from compare import ROOT, TASKS, table, get, grouped

DEST = ROOT / "examples/simulator"
KINDS = ((False, True), (True, False), (True, True), (False, False))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def choose(results):
    groups = grouped([x for x in results if x["stage"] == "heldout"], "task", "seed", "scene")
    assert len(groups) == 120
    for t in TASKS:
        selected = {}
        available = []
        for task, seed, scene in sorted(groups):
            if t != task:
                continue
            a, k = sorted(groups[task, seed, scene], key=lambda x: x["arm"])
            assert a["arm"] == "A" and k["arm"] == "K"
            assert a["id"][:-1] == k["id"][:-1] and a["scene"] == k["scene"]
            key = a["success"], k["success"]
            if a["video_sha256"] and k["video_sha256"]:
                selected.setdefault(key, (a, k))
                available.append((a, k))
        used = set()
        for key in KINDS:
            if key in selected:
                a, k = selected[key]
                used.add((a["id"], a["scene"]))
                yield "first", a, k
        if t == TASKS[0]:
            examples = [(kind, max(available, key=lambda pair: pair[i]["audit_peg_max_depth_in_channel_m"] or 0))
                        for i, kind in enumerate(("depth_standard", "depth_video"))]
        else:
            examples = [
                ("direct", next((pair for pair in available if any(x["success"] and x["audit_robot_cube_ticks"]
                                  and not x["audit_tool_cube_ticks"] for x in pair)), None)),
                ("fall", next((pair for pair in available if any(x["audit_cube_z_m"] < 0 for x in pair)), None))]
        for kind, pair in examples:
            if pair and (pair[0]["id"], pair[0]["scene"]) not in used:
                used.add((pair[0]["id"], pair[0]["scene"]))
                yield kind, *pair


def check_stream(path, spec):
    assert sha(path.read_bytes()) == spec["preview_sha256"]
    with av.open(str(path)) as container:
        video, = container.streams.video
        assert not container.streams.audio and video.average_rate == 24
        assert (video.width, video.height) == (960, 544)
        frames = 0
        for i, frame in enumerate(container.decode(video=0)):
            assert frame.time_base * frame.pts == Fraction(i, 24)
            frames += 1
    assert frames == len(spec["ticks"]) and frames == spec["frames"]


def transcode(row, index, exe):
    tag, scene = row["id"], row["scene"]
    leaf = "scene-" + str(scene) + "-" + tag + ".mp4"
    raw = index[tag, row["video_sha256"]]
    metadata = get(raw.with_name("video.json"))
    assert sha(raw.read_bytes()) == metadata["video_sha256"] == row["video_sha256"]
    assert metadata["sim_freq"] == 100 and metadata["fps"] == 24
    path = DEST / leaf
    sp.run([str(exe), "-nostdin", "-v", "error", "-y", "-i", str(raw), "-map", "0:v:0",
            "-map_metadata", "-1", "-an", "-sn", "-dn", "-c:v", "libx264", "-crf", "14",
            "-pix_fmt", "yuv420p", "-preset", "fast", "-threads", "4", "-fps_mode", "passthrough",
            "-movflags", "+faststart", str(path)], check=True)
    fields = ("id", "task", "seed", "arm", "scene", "candidate", "outcome", "success", "steps",
              "video_sha256", "audit_peg_grasp_ticks", "audit_peg_box_ticks", "audit_peg_in_channel_ticks",
              "audit_tool_grasp_ticks", "audit_tool_cube_ticks", "audit_grasp_and_tool_cube_ticks",
              "audit_robot_cube_ticks", "audit_cube_base_xy_m", "audit_cube_base_initial_xy_m", "audit_cube_z_m")
    item = {k: row.get(k) for k in fields}
    if row["task"] == TASKS[0]:
        item["required_depth_mm"] = 1000 * (row["audit_peg_half_length_m"] - .015)
        item["max_depth_mm"] = 1000 * row["audit_peg_max_depth_in_channel_m"] if row["audit_peg_in_channel_ticks"] else None
    item.update(file=leaf, preview_sha256=sha(path.read_bytes()), frames=metadata["frames"],
                initial_rgb=metadata["rgb_sha256"][0], physical_s=metadata["physical_s"],
                ticks=metadata["frame_ticks"])
    check_stream(path, item)
    return item


def build(exe):
    DEST.mkdir(exist_ok=True, parents=True)
    lookup = {}
    for ep in table("episodes"):
        if ep["stage"] != "heldout" or not ep["sha256"]:
            continue
        directory = ROOT / "runs" / ep["id"] / "queue/work" / ep["request"]
        for f in directory.glob("ep_" + str(ep["scene"]) + "_*/video.json"):
            if get(f)["video_sha256"] == ep["sha256"]:
                lookup[ep["id"], ep["sha256"]] = f.with_name("rollout.mp4")
    pairs = []
    for kind, a, k in choose(table("final_episodes")):
        aa, kk = [transcode(r, lookup, exe) for r in (a, k)]
        pairs.append(dict(task=a["task"], seed=a["seed"], scene=a["scene"], kind=kind,
                          identical_initial_rgb=aa["initial_rgb"] == kk["initial_rgb"],
                          standard=aa, video=kk))
        print(a["task"], a["seed"], a["scene"], a["outcome"], k["outcome"], pairs[-1]["identical_initial_rgb"])
    assert pairs
    (DEST / "index.json").write_bytes((json.dumps(pairs, indent=2, sort_keys=True) + "\n").encode())


def verify():
    pairs = get(DEST / "index.json")
    expected = list(choose(table("final_episodes")))
    assert len(pairs) == len(expected) and pairs
    for pair, (kind, a, k) in zip(pairs, expected):
        assert pair["kind"] == kind
        assert pair["identical_initial_rgb"] == (a["final_initial_rgb"] == k["final_initial_rgb"])
        for item, row in ((pair["standard"], a), (pair["video"], k)):
            assert item["initial_rgb"] == row["final_initial_rgb"]
            assert all(item[q] == row[q] for q in ("id", "seed", "scene", "outcome", "video_sha256", "candidate"))
            assert item["ticks"][0] == 0 and item["ticks"][-1] / 100 == item["physical_s"]
            assert all(x < y for x, y in zip(item["ticks"], item["ticks"][1:]))
            check_stream(DEST / item["file"], item)
    return pairs


def gallery(pairs, out, embed):
    for pair in pairs:
        for item in (pair["standard"], pair["video"]):
            f = DEST / item["file"]
            item["url"] = ("data:video/mp4;base64," + base64.b64encode(f.read_bytes()).decode()
                           if embed else "../examples/simulator/" + item["file"])
    template = (ROOT / "analysis/rollouts.template.html").read_text(encoding="utf-8")
    text = json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(template.replace("__DATA__", text).encode("utf-8"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--build", action="store_true", help="From private archive")
    p.add_argument("--standalone", type=Path)
    args = p.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    if args.build:
        build(args.ffmpeg)
    pairs = verify()
    if args.build:
        gallery(pairs, ROOT / "docs/Rollouts.html", False)
    if args.standalone:
        gallery(pairs, args.standalone, True)
    print(len(pairs), "simulator pairs verified.")
