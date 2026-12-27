"""Verify lossless RGB, encoded PTS, physics ticks and initial camera images.

Run with the ManiSkill Python and PyAV. For a simulation queue pass its root, without
--camera. The optional camera digest test is for the paired scratch checks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from render_sync import FPS, frame_schedule  # noqa: E402


def verify(meta_path, camera=None, *, calibration=False):
    raw = json.loads(meta_path.read_text())
    path = meta_path.with_name("rollout.mp4")
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    assert digest == raw["video_sha256"]
    w, h = raw["width"], raw["height"]
    n, ticks = raw["frames"], raw["frame_ticks"]
    sim, control = raw["sim_freq"], raw["control_freq"]
    assert n == len(ticks) == len(raw["rgb_sha256"]) and n > 0
    assert raw["fps"] == FPS and w % 32 == h % 32 == 0
    assert ticks[0] == 0 and all(a < b for a, b in zip(ticks, ticks[1:]))
    assert raw["physical_s"] == ticks[-1] / sim and raw["video_s"] == n / FPS
    if raw["full_failure"]:
        # Upstream launcher/resource_benchmark.py caps its calibration at 96 steps.
        # This rule never applies to development, trials, validation or heldout.
        horizon = 96 if calibration else 100
        assert (w, h, n) == (960, 544, 115 if calibration else 120)
        assert (sim, control) == (100, 20)
        assert raw["physical_s"] == horizon / control
        assert ticks == frame_schedule(horizon, control, sim)
    with av.open(str(path)) as clip:
        assert len(clip.streams.video) == 1 and not clip.streams.audio
        track = clip.streams.video[0]
        ctx = track.codec_context
        assert track.frames == n and track.duration * track.time_base == Fraction(n, FPS)
        assert track.average_rate == FPS and ctx.format.name in ("gbrp", "rgb24")
        assert (ctx.width, ctx.height) == (w, h)
        decoded = 0
        for i, frame in enumerate(clip.decode(track)):
            assert frame.pts * frame.time_base == Fraction(i, FPS)
            rgb = frame.to_ndarray(format="rgb24")
            assert rgb.shape == (h, w, 3) and rgb.dtype == np.uint8
            assert hashlib.sha256(rgb.tobytes()).hexdigest() == raw["rgb_sha256"][i]
            decoded += 1
        assert decoded == n
    summary = dict(
        video_sha256=digest,
        width=w,
        height=h,
        fps=FPS,
        frames=n,
        physical_s=raw["physical_s"],
        video_s=raw["video_s"],
        last_frame_pts_s=(n - 1) / FPS,
        full_failure=raw["full_failure"],
        rgb_verified=True,
        pts_verified=True,
        physical_ticks_verified=True,
    )
    if camera is not None:
        check = json.loads(meta_path.with_name("check.json").read_text())
        ref = camera[f"{check['env']}_{w}x{h}"]
        assert check["seed"] == ref["reset_seed"]
        assert ref["reset_rgb_sha256"] == raw["rgb_sha256"][0]
        summary.update(initial_frame_verified=True, technical_only=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--pattern", default="**/video.json")
    parser.add_argument("--camera", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    camera = json.loads(args.camera.read_text()) if args.camera else None
    entries = {}
    if not __debug__:
        raise RuntimeError("Run checks without -O")
    for fp in sorted(args.root.glob(args.pattern)):
        key = str(fp.relative_to(args.root))
        try:
            entries[key] = verify(fp, camera=camera,
                                  calibration=fp.relative_to(args.root).parts[0] == "calibration")
        except Exception as e:
            entries[key] = dict(error=type(e).__name__, detail=str(e)[:200])
    errors = [k for k, item in entries.items() if "error" in item]
    report = dict(
        clips=len(entries),
        frames=sum(v.get("frames", 0) for v in entries.values()),
        errors=errors,
        entries=entries,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(entries)} clips, {report['frames']} verified frames, {len(errors)} errors")
    if not entries or errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
