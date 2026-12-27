"""Build the offline gallery and optionally a single-file copy with the same media."""
import argparse
import base64
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = ROOT / "data/verification"


def read(path):
    return json.loads(path.read_bytes())


def build(out, embed):
    source = read(DATA / "kling.json")
    geom = read(DATA / "landmarks.json")
    notes = read(HERE / "observations.json")
    items = []
    for c in source["clips"]:
        tag = c["tag"]
        path = ROOT / "examples" / tag
        title = "Штифт" if c["task"] == "peg_insertion_side" else "Кубик"
        task = "PegInsertionSide-v1" if title == "Штифт" else "PullCubeTool-v1"
        def asset(name, key, mime):
            b = (path / name).read_bytes()
            assert hashlib.sha256(b).hexdigest() == c[key]
            if embed:
                return "data:" + mime + ";base64," + base64.b64encode(b).decode("ascii")
            return "../examples/" + tag + "/" + name
        items.append({**c, **notes[tag], "group": "Технические" if c["pilot"] else title,
                      "taskName": title, "env": task, "geom": geom[tag],
                      "video": asset("clip.mp4", "example_sha256", "video/mp4"),
                      "image": asset("frame.png", "frame_sha256", "image/png"),
                      "prompt": (path / "prompt.txt").read_text(encoding="utf-8"),
                      "strategy": (path / "strategy.txt").read_text(encoding="utf-8"),
                      "samples": source["samples"][tag]})
    assert len(items) == 8 and all(x["only_first"] and x["strategy_before_code"] and x["same_session"] for x in items)
    text = json.dumps(items, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    template = (HERE / "kling.template.html").read_text(encoding="utf-8")
    assert template.count("__DATA__") == 1
    out.parent.mkdir(exist_ok=True, parents=True)
    out.write_bytes(template.replace("__DATA__", text).encode("utf-8"))
    print(out.name, out.stat().st_size)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--standalone", type=Path)
    opt = cli.parse_args()
    build(ROOT / "docs/Kling.html", False)
    if opt.standalone:
        build(opt.standalone, True)
