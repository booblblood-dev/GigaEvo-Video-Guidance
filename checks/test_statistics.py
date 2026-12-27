"""Pure synthetic checks. No external files, worker, model, simulator or network."""
from collections import defaultdict
from contextlib import redirect_stdout
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import sqlite3

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "checks"), str(HERE / "src")]
from collect import event_cost
from dataset import export
from audit import check_hashes
from gate import verify
from results import analyze, paired_summary, report


def sample():
    data = defaultdict(list)
    for task in ("peg", "tool"):
        for seed in range(3):
            for arm in "KA":
                tag = task + str(seed) + arm
                k = int(arm == "K")
                wins = seed + (k if task == "peg" else 3 * k)
                data["searches"].append(dict(
                    id=tag, ordinal=len(data["searches"]) + 1, task=task, seed=seed, arm=arm, series="AK",
                    pilot=False, paired_exposures=k, generations=k, heldout_count=20, heldout_wins=wins,
                    heldout=wins/20, template_sha256="template", task_digest=task, first_observed=bool(wins),
                    session_usage_complete=True, all_wall_s=8, search_wall_s=7, tokens=70, writer_tokens=2*k,
                    writer_elapsed_s=k, strategy_s=k, fal_s=k, fal_cost_usd=0.1*k, paid_evaluations=7,
                    missing_usage=0, interrupted_attempts=0, rate_limits=0))
                data["settings"].append(dict(id=tag, splits={"heldout": list(range(20))}, cfg={"arm": arm}))
                for i in range(1, 7):
                    data["attempts"].append(dict(id=tag, step=i, best=0, rate=None, initial_rgb=task))
                for i, stage in enumerate([0, 0, 1, 2, 3, 4, 5, 6, 6]):
                    data["progress"].append(dict(id=tag, step=stage, wall_s=i, simulations=i, tokens=i*10,
                                                 best_dev=wins/20 if i >= 2 else 0))
    return data


class SummaryTest(unittest.TestCase):
    def test_roundtrip(self):
        data = sample()
        data["writers"].append(dict(id=data["searches"][0]["id"], prompt="@image_1"))
        with tempfile.TemporaryDirectory() as d:
            target = Path(d)
            with redirect_stdout(io.StringIO()):
                export(data, target)
            with gzip.open(target / "tables.json.gz", "rt", encoding="utf-8") as f:
                tables = json.load(f)
            self.assertAlmostEqual(analyze(tables)["primary_difference_pp"], 10)
            self.assertIn("'@image_1", (target / "csv/writers.csv").read_text(encoding="utf-8-sig"))
            conn = sqlite3.connect(target / "gigaevo.sqlite")
            try:
                self.assertEqual(conn.execute("SELECT prompt FROM writers").fetchone()[0], "@image_1")
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            finally:
                conn.close()

    def test_missing_or_unlisted_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            names = [f"file{i}" for i in range(25)]
            hashes = [put(root / name, name.encode()) + "  " + name for name in names]
            put(root / "SHA256SUMS", "\n".join(hashes).encode())
            self.assertEqual(check_hashes(root), len(names))
            put(root / "unlisted", b"unlisted")
            with self.assertRaises(AssertionError):
                check_hashes(root)
            put(root / "file1", b"changed")
            with self.assertRaises(AssertionError):
                check_hashes(root)

    def test_equal_task_weights_and_censoring(self):
        data = sample()
        summary = analyze(data)
        self.assertAlmostEqual(summary["primary_difference_pp"], 10)
        self.assertEqual(summary["metrics"]["first_child_valid"]["overall"]["A"]["mean"], 0)
        self.assertIsNone(summary["raw"][0]["first_child_dev"])
        first = summary["budgets"]["wall_s"]["first"]
        self.assertTrue(any(x["censored"] and x["time"] == 8 for x in first["runs"]))
        summary["fal"] = dict(technical_usd=0.2, scored_usd=0.6, total_usd=0.8)
        self.assertIn("+10.00", report(summary))
        data["searches"][0]["session_usage_complete"] = False
        self.assertNotIn("tokens", analyze(data)["budgets"])

    def test_pilots_and_missing_pairs(self):
        data = sample()
        data["searches"][0]["pilot"] = True
        with self.assertRaises(AssertionError):
            analyze(data)
        with self.assertRaises(ValueError):
            paired_summary(data["searches"][1:], "heldout")
        with self.assertRaises(ValueError):
            paired_summary(data["searches"] * 2, "heldout")

    def test_nested_strategy_does_not_duplicate_cost(self):
        usage = dict(input_uncached=7, cache_read=11, output=5, reasoning=1, num_turns=1)
        events = [dict(event=e, raw=i, ts=i, seconds=4, status="ok", usage=usage, native_s=1)
                  for i, e in enumerate(("writer_start", "writer_end", "session_requested", "session_slot",
                                         "strategy_start", "strategy_sealed", "strategy_end", "session_end"))]
        fee = event_cost(events)
        self.assertEqual((fee["tokens"], fee["writer_tokens"]), (46, 23))
        self.assertEqual((fee["sessions"], fee["writer_sessions"], fee["sol_elapsed_s"]), (2, 1, 5))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def put(target, obj):
    target.parent.mkdir(parents=True, exist_ok=True)
    data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    target.write_bytes(data)
    return sha(data)


def native(root, images):
    put(root / "agent/a.images.json", dict(review_requirement_satisfied=True, images=[
        dict(sha256=x, delivery="native_attachment") for x in images]))


def mock_search(run, arm):
    """Model the packet contract with sentinel bytes, independent of image encoding."""
    base = dict(arm=arm, width=960, height=544, seed=1, task="peg")
    cfg = dict(**base, mutants=1)
    put(run / "mutation_attempts.jsonl", dict(event="no_child", mutation_id="M"))
    m = run / "mutations/M"
    folder = m / "imagination"
    ev = dict(mutation_id="M", arm=arm, step=1, index=0, parent_mutation_id=None)
    def packet(demo):
        entries = []
        pages = []
        if demo:
            frame = put(m / "context/demo/frame.png", b"frame")
            entries.append(dict(file="demo/frame.png", png="demo/frame.png",
                                png_sha256=frame, sha256=frame, order=0))
        for i in range(6):
            name = f"{i+1:02d}.png"
            png = ("demo/" if demo else "sequence/") + name
            file = f"demo/{i+1:02d}.webp" if demo else f"attachments/{i:02d}.webp"
            p = put(m / "context" / png, png.encode())
            q = put(m / "context" / file, file.encode())
            entries.append(dict(file=file, png=png, png_sha256=p, sha256=q, order=len(entries)))
            pages.append(dict(file=name, sha256=p, rows=[dict(frame=j, pts_s=j*5/24)
                                                       for j in range(4*i, 4*i+4)]))
        ev["demo_pages" if demo else "pages"] = pages
        if demo or arm == "A":
            put(folder / "delivery.json", dict(images=entries))
            native(m, [x["sha256"] for x in entries])
        else:
            put(folder / "baseline_delivery.json", dict(images=entries))
        return entries
    baseline = packet(False)
    if arm == "A":
        put(run / "study_events.jsonl", b"")
        put(folder / "evidence.json", dict(**ev, status="baseline"))
        return cfg
    packet(True)
    seed = run / "seed_video"
    fal = seed / "fal"
    pic = put(seed / "frame.png", b"frame")
    put(folder / "frame.png", b"frame")
    prompt = put(seed / "prompt.txt", b"@image_1")
    binding = dict(picture_sha256=pic, description_sha256=put(seed / "description.txt", b"task"),
                   request_sha256=put(seed / "request.txt", b"request"))
    writer = dict(status="ok", session_id="writer", binding=binding, attempt=1)
    put(seed / "receipt.json", dict(**writer, usage=dict(num_turns=1), normalized_sha256=prompt,
                                   final_sha256=put(seed / "original.txt", b"@image_1")))
    native(seed / "call-01", [pic])
    req = dict(schema=1, endpoint_id="kling/v4.5-preview/image-to-video", resolution="480p", duration=5,
               picture_sha256=pic, prompt_sha256=prompt, prompt="@image_1")
    key = sha(json.dumps([base, req], sort_keys=True).encode())
    put(fal / "request.json", dict(**req, key=key))
    clip = put(fal / "clip.mp4", b"clip")
    put(fal / "receipt.json", dict(key=key, status="ok", cost_usd=0.33, request_id="Q", output_sha256=clip))
    put(fal / "media.json", dict(frames=24, fps=24/5, duration_s=5, pts_s=[j*5/24 for j in range(24)],
                                 rgb_sha256=[pic]*24, output_sha256=clip, sample_indices=list(range(24))))
    put(m / "coding_agent_result.json", dict(session_id="cli"))
    put(folder / "stage.json", dict(
        status="ok", session_id="cli", strategy_sha256=put(folder / "strategy.txt", b"proposal"),
        initial_prompt_sha256=put(m / "prompt.md", b"initial"),
        baseline_prompt_sha256=put(m / "baseline_prompt.md", b"ordinary"), prompt_opened=True,
        started_raw=1, sealed_raw=2, unlocked_raw=3, ended_raw=4, view_image_calls=len(baseline),
        views=[dict(file=e["file"], sha256=e["sha256"], opened=True) for e in baseline]))
    put(folder / "evidence.json", dict(**ev, status="paired", picture_sha256=pic, prompt_sha256=prompt,
        cache_key=key, generation="new", alternative="seed_video/fal/clip.mp4",
        fal_request_id="Q", cost_usd=0.33, output_sha256=clip))
    events = [dict(**writer, event="writer_end", mutation="M", ts=0),
              dict(event="fal_start", mutation="M", ts=1, key=key)]
    put(run / "study_events.jsonl", "\n".join(map(json.dumps, events)).encode())
    return cfg


class GateTest(unittest.TestCase):
    def test_control(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = mock_search(root, "A")
            self.assertEqual(verify(root, cfg)["paired_steps"], [])
            put(root / "seed_video/frame.png", b"unexpected")
            with self.assertRaises(AssertionError):
                verify(root, cfg)

    def test_seal_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = mock_search(root, "K")
            report = verify(root, cfg)
            self.assertEqual((report["paired_steps"], report["native_images"], report["clips"]), ([1], 7, 1))
            for path in ("seed_video/fal/clip.mp4", "mutations/M/imagination/strategy.txt",
                         "mutations/M/context/attachments/00.webp", "mutations/M/context/demo/01.webp"):
                p = root / path
                original = p.read_bytes()
                put(p, b"changed")
                with self.assertRaises(AssertionError):
                    verify(root, cfg)
                put(p, original)
            stage = root / "mutations/M/imagination/stage.json"
            record = json.loads(stage.read_bytes())
            record["views"][0]["opened"] = False
            put(stage, record)
            with self.assertRaises(AssertionError):
                verify(root, cfg)


if __name__ == "__main__":
    unittest.main()
