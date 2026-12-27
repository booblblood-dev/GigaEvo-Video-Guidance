"""Exploratory 2-D landmarks chosen after watching the clips, before opening the final scores.

An image-space check of table borders and a fixed patch over the robot base.
Not a measure of 3-D camera pose or a replacement for a physics evaluation.
Coordinates are half-open in the original 848 x 480 output, x right, y down.
"""
import argparse
import csv
from pathlib import Path
import os

import av
import numpy as np
from verify_kling import ROOT, OUT, TAGS, locate, write_json


def measure(image, tool):
    r, g, b = image.astype(np.int16).transpose(2, 0, 1)
    wood = (r - b > 32) & (r - g > 10) & (g - b > 8)
    if tool:
        left = wood[10:256, 10:65]
        right = wood[205:300, ::-1]
        assert left.any(axis=0).all() and right.any(axis=1).all()
        a = 10 + left.argmax(axis=0)
        b = 847 - right.argmax(axis=1)
        base = wood[148:174, 131:163]
    else:
        left, right = wood[:270, 15:135], wood[:270, 686:806]
        assert left.any(axis=0).all() and right.any(axis=0).all()
        a, b = left.argmax(axis=0), right.argmax(axis=0)
        base = wood[173:192, 300:332]
    return float(np.median(a)), float(np.median(b)), float(base.mean())


def track(name, path):
    with av.open(str(path)) as clip:
        values = []
        for f in clip.decode(video=0):
            assert (f.width, f.height) == (848, 480)
            x, y, fraction = measure(f.to_ndarray(format="rgb24"), "tool" in name.lower())
            values.append(dict(tag=name, index=len(values), pts_s=round(float(f.pts * f.time_base), 7),
                               left_y_px=x, right_px=y, wood_fraction_over_base=round(fraction, 6)))
    assert len(values) == 121
    drift = max(abs(v[axis] - values[0][axis]) for v in values for axis in ("left_y_px", "right_px"))
    changes = [v for v in values if v["wood_fraction_over_base"] >= .5]
    summary = dict(max_border_shift_px=drift, initial_wood_fraction=values[0]["wood_fraction_over_base"],
                   final_wood_fraction=values[-1]["wood_fraction_over_base"],
                   majority_wood_frames=len(changes), first_majority_s=changes[0]["pts_s"] if changes else None)
    return values, summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--originals", action="store_true", help="Use WSL receipts instead of public video-only copies")
    cli.add_argument("--out", default=OUT, type=Path)
    opt = cli.parse_args()
    opt.out.mkdir(exist_ok=True, parents=True)
    full, summary = [], {}
    for name in TAGS:
        path = (locate(Path(os.environ["L"]), name) / "seed_video/fal" if opt.originals
                else ROOT / "examples" / name) / "clip.mp4"
        pts, measurement = track(name, path)
        summary[name] = measurement
        full.extend(pts)
        print(name, measurement)
    write_json(opt.out / "landmarks.json", summary)
    with (opt.out / "landmarks.csv").open("w", newline="", encoding="utf-8") as f:
        dest = csv.DictWriter(f, fieldnames=list(full[0]), lineterminator="\n")
        dest.writeheader()
        dest.writerows(full)
