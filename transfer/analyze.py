"""Recalculate the separate 100-scene test with the Python standard library only."""
import argparse
import json
import math
from pathlib import Path
import random

from validate_transfer import HERE, N, tabular, validate

SEEDS = (3107, 5197, 7901)
FAR = 0.837575
DRAWS = 20_000
RNG = 2026122401


def estimate(std, vid, n):
    assert 0 <= std <= n and 0 <= vid <= n
    return dict(n=n, standard=std, video=vid, net=vid-std,
                standard_pct=round(100*std/n, 6), video_pct=round(100*vid/n, 6),
                diff_pp=round(100*(vid-std)/n, 6))


def joint(pairs):
    both = sum(x and y for x, y in pairs)
    res = estimate(sum(x for x, y in pairs), sum(y for x, y in pairs), len(pairs))
    return dict(**res, both=both, standard_only=res["standard"]-both,
                video_only=res["video"]-both, neither=len(pairs)-res["video"]-res["standard"]+both)


def interval(differences):
    """Resample whole scenes, keeping the six linked observations together."""
    assert len(differences) == N
    rnd = random.Random(RNG)
    totals = sorted(sum(rnd.choices(differences, k=N)) for _ in range(DRAWS))

    def percentile(p):
        x = p*(DRAWS-1)
        i = math.floor(x)
        val = totals[i] + (x-i)*(totals[math.ceil(x)] - totals[i])
        return round(val * 100 / (N * len(SEEDS)), 6)

    return dict(lower_pp=percentile(.025), upper_pp=percentile(.975), draws=DRAWS,
                unit="scene", rng=RNG, method="CPython random.choices, protocol order, percentile, linear")


def as_pairs(rows):
    by_key = {}
    scenes = {}
    for r in rows:
        key = int(r.get("search_seed") or r["seed"]), int(r["scene"]), r["arm"]
        assert key not in by_key
        by_key[key] = r
        dist = float(r["audit_cube_base_initial_xy_m"])
        assert dist == scenes.setdefault(key[1], dist)

    def measures(r):
        yes = int(r["success"] in ("1", "true"))
        assert yes == (r["outcome"] == "success")
        tool = int(r["audit_grasp_and_tool_cube_ticks"]) > 0
        direct = int(r["audit_robot_cube_ticks"]) > 0
        return dict(win=yes, grasp=int(int(r["audit_tool_grasp_ticks"]) > 0),
                    tool=int(tool), win_tool=int(yes and tool),
                    win_clean=int(yes and tool and not direct), direct=int(direct),
                    below_zero=int(float(r["audit_cube_z_m"]) < 0),
                    steps=int(r["steps"]))

    pairs = []
    for s, d in scenes.items():
        for seed in SEEDS:
            item = dict(scene=s, search_seed=seed, initial_distance_m=d)
            for letter, name in (("A", "standard"), ("K", "video")):
                for key, val in measures(by_key[seed, s, letter]).items():
                    item[name+"_"+key] = val
            item["delta"] = item["video_win"] - item["standard_win"]
            pairs.append(item)
    assert len(pairs)*2 == len(rows)
    return pairs


def compare(pairs, metric="win"):
    return joint([(p["standard_"+metric], p["video_"+metric]) for p in pairs])


def seconds(pairs):
    if not pairs:
        return None
    std, vid = [sum(p[name+"_steps"] for p in pairs) for name in ("standard", "video")]
    return dict(n=len(pairs), standard_s=round(std/20/len(pairs), 6),
                video_s=round(vid/20/len(pairs), 6), diff_s=round((vid-std)/20/len(pairs), 6),
                faster_standard=sum(p["standard_steps"] < p["video_steps"] for p in pairs),
                faster_video=sum(p["standard_steps"] > p["video_steps"] for p in pairs))


def summarize(pairs):
    scene_ids = list(dict.fromkeys(r["scene"] for r in pairs))
    group = []
    for sid in scene_ids:
        ps = [p for p in pairs if p["scene"] == sid]
        assert [p["search_seed"] for p in ps] == list(SEEDS)
        result = compare(ps)
        s = dict(scene=sid, initial_distance_m=ps[0]["initial_distance_m"],
                 standard=result["standard"], video=result["video"], delta=result["net"])
        for p in ps:
            for name in ("standard", "video"):
                s[f'{name}_{p["search_seed"]}'] = p[name+"_win"]
        group.append(s)
    n = len(group)
    assert n in (20, 100)
    primary = compare(pairs)
    assert primary["net"] == sum(g["delta"] for g in group)
    primary["scene_counts"] = dict(standard_more=sum(s["delta"] < 0 for s in group),
                                   video_more=sum(s["delta"] > 0 for s in group),
                                   equal=sum(s["delta"] == 0 for s in group))
    if n == N:
        primary["ci95"] = interval([s["delta"] for s in group])
    coverage = {str(t): joint([(int(g["standard"] >= t), int(g["video"] >= t))
                               for g in group]) for t in (1, 2, 3)}
    searches = {str(k): compare([p for p in pairs if p["search_seed"] == k]) for k in SEEDS}
    omitted = {str(k): compare([p for p in pairs if p["search_seed"] != k]) for k in SEEDS}
    diagnostic = {m: compare(pairs, m) for m in ("grasp", "tool", "win_tool", "win_clean")}
    shared = [p for p in pairs if p["standard_win"] and p["video_win"]]
    result = dict(scenes=n, primary=primary, by_search=searches,
                  coverage_at_least=coverage, diagnostics=diagnostic,
                  seconds_common_success=seconds(shared), seconds_all_capped=seconds(pairs),
                  exploratory=dict(leave_out=omitted, direct=compare(pairs, "direct"),
                                   z_below_zero=compare(pairs, "below_zero")))

    ranked = sorted(group, key=lambda x: (x["initial_distance_m"], x["scene"]))

    def band(items):
        if not items:
            return None
        ids = {x["scene"] for x in items}
        selected = [p for p in pairs if p["scene"] in ids]
        return dict(scenes=len(ids), low_m=items[0]["initial_distance_m"],
                    high_m=items[-1]["initial_distance_m"], **compare(selected))

    result["distance"] = dict(near=band(ranked[:n//2]), far=band(ranked[n//2:]),
                              fixed_far=band([x for x in ranked if x["initial_distance_m"] >= FAR]))
    for rank, item in enumerate(ranked, start=1):
        item["distance_rank"] = rank
    return result, ranked


def calculate(folder):
    raw, old, audit, elapsed = validate(folder)
    pairs = as_pairs(raw)
    current, scenes = summarize(pairs)
    reference, _ = summarize(as_pairs(old))
    assert reference["primary"]["standard"] == 21 and reference["primary"]["video"] == 28
    assert reference["distance"]["fixed_far"]["scenes"] == 6
    assert reference["diagnostics"]["win_clean"]["standard"] == 18
    assert reference["diagnostics"]["win_clean"]["video"] == 24
    meta = dict(protocol_sha256=audit["protocol_sha256"], episodes_sha256=audit["episodes_sha256"],
                episodes=len(raw), frames=audit["decoded_frames"], ticks=sum(int(x["audit_samples"]) for x in raw),
                seconds_wall=elapsed, additional_model_calls=0, additional_fal_usd=0)
    return dict(run=meta, original=reference, transfer=current), scenes, pairs


def build(folder, write=False):
    data, scenes, pairs = calculate(folder)
    tables = {"summary.json": (json.dumps(data, sort_keys=True, indent=2)+"\n").encode(),
              "scenes.csv": tabular(scenes), "pairs.csv": tabular(pairs)}
    for key, content in tables.items():
        dest = folder / key
        if write:
            dest.write_bytes(content)
        else:
            assert dest.read_bytes() == content, f"Summary mismatch: {key}"
    return data


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, default=HERE / "data")
    cli.add_argument("--write", action="store_true", help="Write the three derived tables only")
    opt = cli.parse_args()
    summary = build(opt.data, opt.write)
    print("Transfer verified:", summary["run"]["episodes"], "episodes.")
    print(json.dumps(summary["transfer"]["primary"], indent=2))
