"""Verify video custody, pixels and treatment ordering. Does not read benchmark scores.

The protected originals remain in the study archive. Public MP4s are video-only
stream copies. This audit never calls a model or modifies the preregistered code.
"""
import argparse
import csv
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys

import av
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/verification"
sys.path.insert(0, str(ROOT / "checks"))
import gate
from gate import digest, read, rows

TAGS = ("pilotK", "pilotToolK", "peg01K", "peg02K", "peg03K", "tool01K", "tool02K", "tool03K")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode())


def locate(base, name):
    home = base / name
    if (home / "run").is_dir():
        return home / "run"
    if (home / "run.id").exists():
        value = (home / "run.id").read_text().strip()
        assert re.fullmatch(r"ab\.local-[\w.-]+", value)
        return home / "repo/runs" / value


def ffmpeg(exe, *cmd):
    return sp.run([str(exe), "-nostdin", "-hide_banner", "-nostats", "-xerror", *map(str, cmd)],
                  check=True, capture_output=True, timeout=100)


def decode(exe, path):
    with av.open(str(path)) as clip:
        v, = clip.streams.video
        w, h = v.width, v.height
        acount = len(clip.streams.audio)
        pts = [float(f.pts * f.time_base) for f in clip.decode(v)]
    assert (w, h) == (848, 480) and 24 <= len(pts) <= 400
    assert all(a < b for a, b in zip(pts, pts[1:]))
    with av.open(str(path)) as clip:
        compressed = hashlib.sha256()
        for packet in clip.demux(video=0):
            compressed.update(bytes(packet))
    # Compare every decoded pixel with the RGB digests recorded before inference.
    raw = ffmpeg(exe, "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-i", path,
                 "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", "format=rgb24", "-fps_mode",
                 "passthrough", "-frames:v", "401", "-f", "rawvideo", "pipe:1").stdout
    stride = 3 * w * h
    assert len(raw) == stride * len(pts)
    rgb = [memoryview(raw)[i*stride:(i+1)*stride] for i in range(len(pts))]
    return pts, rgb, compressed.hexdigest(), acount


def ssim(exe, still, clip):
    filt = ("[0:v]scale=848:480:flags=lanczos,format=yuv420p[s];"
            "[1:v]trim=end_frame=1,format=yuv420p[v];[s][v]ssim=shortest=1")
    log = ffmpeg(exe, "-i", still, "-i", clip, "-filter_complex", filt, "-frames:v", 1,
                 "-f", "null", "-").stderr.decode(errors="replace")
    return float(re.search(r"\bAll:([\d.]+)", log).group(1))


def first(run):
    mid = next(x["mutation_id"] for x in rows(run / "mutation_attempts.jsonl")
               if x["event"] in ("evaluated", "no_child"))
    return run / "mutations" / mid


def verify_tiles(m, evidence, pts, raw, media):
    # Reconstruct the sampling grid from the stream's rational timestamps, not the log.
    ids = [min(range(len(pts)), key=lambda j: abs(pts[j] - t * pts[-1] / 23)) for t in range(24)]
    assert len(set(ids)) == 24 and ids == media["sample_indices"]
    hashes = [sha(f) for f in raw]
    assert hashes == media["rgb_sha256"]
    assert media["frames"] == len(raw) and len(pts) == len(media["pts_s"])
    assert all(abs(a - b) < 1e-5 for a, b in zip(pts, media["pts_s"]))
    assert all(abs(t - i / 24) < 1e-7 for i, t in enumerate(pts))
    assert pts[0] == 0 and pts[-1] == 5
    folder = m / "context" / "demo"
    checked = []
    for page in evidence["demo_pages"]:
        png = folder / page["file"]
        assert digest(png) == page["sha256"]
        with Image.open(png) as img, Image.open(png.with_suffix(".webp")) as actual:
            assert img.size == actual.size == (690, 1676)
            assert img.convert("RGB").tobytes() == actual.convert("RGB").tobytes()
            for row, item in enumerate(page["rows"]):
                index = ids[len(checked)]
                assert index == item["frame"]
                tile = Image.frombytes("RGB", (848, 480), raw[index].tobytes())
                small = tile.resize((690, 391), Image.Resampling.LANCZOS)
                top = 419 * row + 28
                sent = actual.crop((0, top, 690, top + 391)).convert("RGB")
                assert sha(small.tobytes()) == sha(sent.tobytes()) == item["tile_sha256"][0]
                checked.append(dict(frame=index, pts_s=round(pts[index], 7), rgb_sha256=hashes[index],
                                    tile_sha256=sha(sent.tobytes())))
    assert len(checked) == 24
    return checked, sha("".join(hashes).encode())


def verify_delivery(run, m, cfg):
    events = rows(run / "study_events.jsonl")
    names = [e["event"] for e in events]
    sequence = ["writer_start", "writer_end", "fal_start", "fal_end", "strategy_start",
                "strategy_sealed", "context_unlocked", "strategy_end"]
    assert all(names.count(s) == 1 for s in sequence)
    order = [names.index(s) for s in sequence]
    assert order == sorted(order)
    assert all(events[i]["mutation"] == m.name for i in order)
    assert names.index("mutation_start") < order[0] < order[-1] < names.index("program_sealed")
    native = gate.check_packet(m, "delivery.json")
    gate.check_native(m, [i["sha256"] for i in native])
    baseline = gate.check_packet(m, "baseline_delivery.json")
    evidence = read(m / "imagination/evidence.json")
    gate.check_launch(run, m, evidence, native, baseline, events, set(), cfg)
    stage = read(m / "imagination/stage.json")
    assert stage["initial_context"] == ["demo"] and not stage["initial_workspace"]
    assert stage["blocked_trials"] == 0 and stage["ended_raw"] - stage["started_raw"] < cfg["agent_timeout"]
    assert evidence["generation"] == "new"
    for path in (run / "mutations").iterdir():
        if path == m:
            continue
        assert not (path / "context/demo").exists()
        assert not (path / "imagination/stage.json").exists()
    return stage, evidence, len(baseline)

def verify_one(args, name, invoice, unique):
    run = locate(args.lab, name)
    cfg = read(args.lab / name / "settings.json")
    m = first(run)
    folder = m / "imagination"
    seed = run / "seed_video"
    fal = seed / "fal"
    pic = seed / "frame.png"
    rec = read(fal / "receipt.json")
    writer = read(seed / "receipt.json")
    media = read(fal / "media.json")
    video = read(folder / "video.json")
    stage, ev, opened = verify_delivery(run, m, cfg)
    rid_sha = sha(rec["request_id"].encode())
    assert rid_sha == invoice["request_id_sha256"]
    assert rec["channel"] == "api"
    if args.journal:
        job = read(args.journal / (name + ".json"))
        assert job["request_id"] == rec["request_id"] and job["key"] == rec["key"]
        assert job["channel"] == rec["channel"] and job["cents"] == 33
    assert writer["model"] == "gpt-6.1-sol" and writer["effort"] == "medium"
    assert writer["attempts"] == 1 and not read(fal / "request.json")["prompt"].isspace()
    for value in (rid_sha, rec["output_sha256"], writer["session_id"], stage["session_id"]):
        assert value not in unique
        unique.add(value)
    with Image.open(pic) as img:
        assert img.size == (960, 544)
        assert sha(img.convert("RGB").tobytes()) == video["rgb_sha256"][0] == ev["initial_rgb"]
    assert video["frame_ticks"][0] == 0 and video["cameras"] == ["render_camera"]
    assert video["first_sim_time"] == 0 and video["frames"] == 120
    paired = None
    if name != "pilotToolK":
        control = locate(args.lab, name[:-1] + "A")
        if control and (control / "mutation_attempts.jsonl").exists():
            base = first(control) / "imagination"
            paired = digest(base / "frame.png") == digest(pic)
            assert paired and not (control / "seed_video").exists()
            assert read(base / "video.json")["rgb_sha256"][0] == ev["initial_rgb"]
        elif not args.precheck:
            raise ValueError("Missing paired control")
    clip = fal / "clip.mp4"
    pts, rgb, video_sha, audio = decode(args.ffmpeg, clip)
    samples, decoded_sha = verify_tiles(m, ev, pts, rgb, media)
    del rgb
    score = ssim(args.ffmpeg, pic, clip)
    if args.review_dir:
        args.review_dir.mkdir(exist_ok=True, parents=True)
        ffmpeg(args.ffmpeg, "-y", "-i", clip, "-map", "0:v:0", "-an", "-vf",
               r"select='not(mod(n,12))',scale=352:-2,tile=3x4", "-frames:v", 1,
               "-update", 1, args.review_dir / (name + ".png"))
    item = dict(tag=name, pilot=cfg["pilot"], task=cfg["task"], seed=cfg["seed"],
                frame_sha256=digest(pic), tick0_rgb_sha256=ev["initial_rgb"],
                first_frame_ssim=score, paired_start_identical=paired,
                input_prompt_sha256=digest(seed / "prompt.txt"), raw_mp4_sha256=digest(clip),
                request_id_sha256=rid_sha, source_audio_tracks=audio,
                video_packets_sha256=video_sha, decoded_rgb_list_sha256=decoded_sha,
                frames=len(pts), width=media["width"], height=media["height"], fps=media["fps"],
                pts_end_s=pts[-1], duration_s=round(media["duration_s"], 7),
                sample_count=len(samples), pages=len(ev["demo_pages"]), baseline_opened=opened,
                strategy_sha256=stage["strategy_sha256"], cost_total_usd=invoice["cost_total_usd"],
                writer_s=round(writer["seconds"], 4), fal_s=round(ev["fal_s"], 4),
                plan_raw_s=round(stage["sealed_raw"] - stage["started_raw"], 4),
                session_raw_s=round(stage["ended_raw"] - stage["started_raw"], 4),
                only_first=True, strategy_before_code=True, same_session=True, source_tick=0)
    if args.prepare_examples:
        dest = ROOT / "examples" / name
        dest.mkdir(exist_ok=True, parents=True)
        for file in (pic, seed / "prompt.txt", folder / "strategy.txt"):
            (dest / file.name).write_bytes(file.read_bytes())
        ffmpeg(args.ffmpeg, "-y", "-i", clip, "-map", "0:v:0", "-an", "-sn", "-dn", "-c:v",
               "copy", "-movflags", "+faststart+use_metadata_tags", "-metadata",
               "title=Kling 4.5 synthetic demonstration", dest / "clip.mp4")
        item["example_sha256"] = digest(dest / "clip.mp4")
        checked = ("frame.png", "clip.mp4", "prompt.txt", "strategy.txt")
        (dest / "SHA256SUMS").write_bytes("".join(
            digest(dest / s) + "  " + s + "\n" for s in checked).encode())
        check_example(args.ffmpeg, item)
    print(name, "verified", len(pts), "frames,", len(samples), "samples, SSIM", score,
          "paired", paired, "opened", opened, flush=True)
    return item, samples


def check_example(exe, item):
    dest = ROOT / "examples" / item["tag"]
    for file, field in (("clip.mp4", "example_sha256"), ("frame.png", "frame_sha256"),
                        ("prompt.txt", "input_prompt_sha256"), ("strategy.txt", "strategy_sha256")):
        assert digest(dest / file) == item[field]
    pts, rgb, compressed, audio = decode(exe, dest / "clip.mp4")
    assert audio == 0 and compressed == item["video_packets_sha256"]
    assert sha("".join(sha(f) for f in rgb).encode()) == item["decoded_rgb_list_sha256"]
    assert len(pts) == item["frames"] and pts[-1] == item["pts_end_s"] and pts[0] == 0
    assert all(abs(t - i / 24) < 1e-7 for i, t in enumerate(pts))
    assert abs(ssim(exe, dest / "frame.png", dest / "clip.mp4") - item["first_frame_ssim"]) < 1e-5


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lab", type=Path, default=Path(os.environ.get("L", ".")))
    p.add_argument("--journal", type=Path)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--review-dir", type=Path)
    p.add_argument("--precheck", action="store_true", help="Allow the last control to be unfinished")
    p.add_argument("--prepare-examples", action="store_true")
    p.add_argument("--public", action="store_true", help="Verify just the eight public examples")
    args = p.parse_args()
    bill = read(OUT / "billing.json")
    assert set(bill["events"]) == set(TAGS)
    assert sum(Decimal(x["cost_total_usd"]) for x in bill["events"].values()) == Decimal(bill["total_usd"])
    if args.public:
        data = read(OUT / "kling.json")
        assert [x["tag"] for x in data["clips"]] == list(TAGS)
        for item in data["clips"]:
            invoice = bill["events"][item["tag"]]
            assert invoice["request_id_sha256"] == item["request_id_sha256"]
            assert invoice["cost_total_usd"] == item["cost_total_usd"]
            check_example(args.ffmpeg, item)
        print("Eight public video streams, source frames, prompts, strategies and invoices matched.")
        return
    unique, history, samples = set(), [], {}
    for name in TAGS:
        item, samples[name] = verify_one(args, name, bill["events"][name], unique)
        history.append(item)
    if args.precheck:
        write_json(ROOT / "local/video-precheck.json", dict(clips=history))
        return
    if not args.prepare_examples:
        for item in history:
            item["example_sha256"] = digest(ROOT / "examples" / item["tag"] / "clip.mp4")
            check_example(args.ffmpeg, item)
    assert all(x["paired_start_identical"] for x in history if not x["pilot"])
    write_json(OUT / "kling.json", dict(clips=history, samples=samples))
    with (OUT / "kling.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(history[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(history)


if __name__ == "__main__":
    main()
