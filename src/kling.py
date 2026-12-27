"""Spool one paid request per K search for an external, credential-isolated broker.

The worker cannot upload or submit anything by itself. A timeout is a technical
stop. Recovery reads the same request and receipt, never creates a replacement.
"""
import json
import re
import subprocess
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from gigaevo_robotics.evaluation.video import find_ffmpeg, passthrough_flag
from .imagination import CONFIG, FONT, event, guard, sha, store, utc

ENDPOINT = "kling/v4.5-preview/image-to-video"


def build_request(picture, prompt):
    payload = dict(schema=1, endpoint_id=ENDPOINT, resolution="480p", duration=5,
                   picture_sha256=sha(picture.read_bytes()), prompt_sha256=sha(prompt.read_bytes()),
                   prompt=prompt.read_text(encoding="utf-8"))
    # Key ownership is local to this search. Never deduplicate across seeds.
    key = sha(json.dumps([CONFIG, payload], sort_keys=True, ensure_ascii=False).encode())
    return dict(payload, key=key)


def request_clip(run: Path, audit, picture: Path, prompt: Path):
    folder = run / "seed_video" / "fal"
    folder.mkdir(exist_ok=True)
    spec = build_request(picture, prompt)
    guard(sha((folder.parent / "frame.png").read_bytes()) == spec["picture_sha256"]
          == audit["picture_sha256"], "mismatched start frame")
    key = spec["key"]
    req, rec, clip = (folder / f for f in ("request.json", "receipt.json", "clip.mp4"))
    audit.update(prompt_sha256=spec["prompt_sha256"], cache_key=key,
                 generation="same_run_reuse" if rec.exists() else "new")
    start = time.monotonic()
    event(run, "fal_start", mutation=audit["mutation_id"], key=key,
          endpoint_id=ENDPOINT, recovery=req.exists())
    accepted = False
    try:
        if not req.exists():
            guard(not rec.exists() and not clip.exists(), "orphaned generator output")
            store(req, spec)
        guard(json.loads(req.read_text()) == spec, "second K request rejected")
        while not rec.is_file():
            guard(time.monotonic() - start < 3600, "broker timeout, inspect existing request")
            time.sleep(1)
        ack = json.loads(rec.read_text())
        guard(ack.get("status") == "ok" and ack.get("key") == key and ack.get("request_id"),
              "Kling request failed or receipt is incomplete")
        guard(not clip.is_symlink() and clip.is_file() and 0 < clip.stat().st_size <= 100 << 20,
              "unusable Kling response file")
        digest = sha(clip.read_bytes())
        guard(ack.get("output_sha256") == digest and 0 <= float(ack["cost_usd"]) <= 0.33 + 1e-8,
              "clip digest or price outside contract")
        audit.update(alternative=clip.relative_to(run).as_posix(), output_sha256=digest,
                     cost_usd=float(ack["cost_usd"]), fal_request_id=ack["request_id"])
        accepted = True
        return clip
    finally:
        audit["fal_s"] = time.monotonic() - start
        event(run, "fal_end", mutation=audit["mutation_id"], key=key, ok=accepted,
              seconds=audit["fal_s"], cost_usd=audit.get("cost_usd"))


def sample_clip(path: Path):
    """Use actual decoded presentation times, including endpoints, without retiming."""
    exe = find_ffmpeg()
    guard(exe, "ffmpeg unavailable")
    cmd = [exe, "-hide_banner", "-nostdin", "-nostats", "-xerror", "-v", "info",
           "-protocol_whitelist", "file", "-f", "mov", "-i", str(path),
           "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", "format=rgb24,showinfo",
           *passthrough_flag(exe), "-frames:v", "401", "-f", "rawvideo", "pipe:1"]
    res = subprocess.run(cmd, capture_output=True, timeout=90, check=True)
    info = re.findall(r"n:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*(\S+).*?\bs:(\d+)x(\d+)",
                      res.stderr.decode(errors="replace"))
    n = len(info)
    guard(24 <= n <= 400 and [int(r[0]) for r in info] == list(range(n)),
          "unreadable video timestamps")
    w, h = map(int, info[0][2:])
    guard(all(r[2:] == info[0][2:] for r in info) and 360 <= min(w, h) <= 576
          and max(w, h) <= 1440 and len(res.stdout) == n * w * h * 3, "invalid draft size")
    pts = [float(r[1]) for r in info]
    guard(all(x < y for x, y in zip(pts, pts[1:])), "non-monotonic timestamps")
    fps = (n - 1) / (pts[-1] - pts[0])
    duration = n / fps
    guard(abs(duration - 5) <= 0.2 and abs(pts[0]) <= 0.1, "unexpected clip duration")
    ids = [min(range(n), key=lambda j: abs(pts[j] - (pts[0] + i * (pts[-1] - pts[0]) / 23)))
           for i in range(24)]
    guard(len(set(ids)) == 24 and ids[0] == 0 and ids[-1] == n - 1, "short clip sampling")
    pixels = memoryview(res.stdout)
    stride = w * h * 3
    frames = [pixels[i * stride:(i + 1) * stride] for i in range(n)]
    meta = dict(width=w, height=h, fps=fps, frames=n, pts_s=pts, duration_s=duration,
                rgb_sha256=[sha(x) for x in frames], output_sha256=sha(path.read_bytes()),
                sample_indices=ids, inspected_at=utc())
    return meta, {i: Image.frombytes("RGB", (w, h), frames[i].tobytes()) for i in ids}


def sheets(clip, picture, dest, audit):
    meta, frames = sample_clip(clip)
    guard(meta["output_sha256"] == audit["output_sha256"], "clip replaced")
    media = clip.with_name("media.json")
    if media.exists():
        old = json.loads(media.read_text())
        guard(all(old[k] == v for k, v in meta.items() if k != "inspected_at"), "media changed")
    else:
        store(media, meta)
    dest.mkdir(exist_ok=False)
    (dest / "frame.png").write_bytes(picture.read_bytes())
    w, h = meta["width"], meta["height"]
    scale = min(1., 690 / w, 391 / h)
    tw, th, band = round(w * scale), round(h * scale), 28
    font = ImageFont.truetype(FONT, 17)
    pages = []
    for j in range(6):
        page = Image.new("RGB", (tw, 4 * (th + band)), "#122235")
        draw = ImageDraw.Draw(page)
        rows = []
        for r, idx in enumerate(meta["sample_indices"][4 * j:4 * j + 4]):
            y = r * (th + band)
            sec = meta["pts_s"][idx]
            draw.text((8, y + 3), f"GENERATED   {sec:.3f} s", font=font, fill="#FFCF84")
            tile = frames[idx].resize((tw, th), Image.Resampling.LANCZOS)
            page.paste(tile, (0, y + band))
            rows.append(dict(frame=idx, pts_s=sec, tile_sha256=[sha(tile.tobytes())]))
        target = dest / f"{j+1:02d}.png"
        page.save(target, compress_level=4)
        pages.append(dict(file=target.name, sha256=sha(target.read_bytes()), size=list(page.size),
                          rows=rows))
    audit["demo_pages"] = pages
