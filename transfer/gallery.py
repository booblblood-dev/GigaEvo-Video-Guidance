"""Export examples of both directions of disagreement, then verify every preview."""
import argparse
import base64
import json
from pathlib import Path
import re
import sys

from validate_transfer import HERE, ROOT, read, sha, validate

DEST = HERE / "examples"


def choose(records):
    catalog = {(int(r["search_seed"]), r["arm"], int(r["scene"])): r for r in records}
    ids = read(HERE / "protocol.json")["design"]["scenes"]
    for seed in sorted({k[0] for k in catalog}):
        for winner in ("A", "K"):
            for scene in ids:
                pair = [catalog[seed, arm, scene] for arm in ("A", "K")]
                if all(int(r["success"]) == (r["arm"] == winner) for r in pair):
                    yield "paired", seed, scene, pair
                    break

    # Pick the first event of each kind in protocol order for inspection only.
    for kind in ("fall", "direct"):
        for scene in ids:
            options = []
            for seed in sorted({k[0] for k in catalog}):
                r = catalog[seed, "K", scene]
                fall = float(r["audit_cube_z_m"]) < 0 and int(r["audit_tool_cube_ticks"]) > 0
                direct = (r["success"] == "1" and int(r["audit_robot_cube_ticks"]) > 0
                          and int(r["audit_tool_cube_ticks"]) == 0)
                if (kind == "fall" and fall) or (kind == "direct" and direct):
                    options.append(seed)
            if options:
                seed = options[0]
                yield kind, seed, scene, [catalog[seed, arm, scene] for arm in ("A", "K")]
                break


def specs(original):
    out = dict(original, task="pull_cube_tool", candidate=original["candidate_sha256"],
               scene=int(original["scene"]), seed=int(original["search_seed"]),
               success=original["success"] == "1", steps=int(original["steps"]))
    for key in original:
        if key.startswith("audit_"):
            out[key] = float(original[key]) if key.endswith("_m") else int(original[key]) if key.endswith("_ticks") else original[key]
    return out


def build(records, work):
    import imageio_ffmpeg
    sys.path.insert(0, str(ROOT / "analysis"))
    import rollouts
    rollouts.DEST = DEST
    exe = imageio_ffmpeg.get_ffmpeg_exe()
    DEST.mkdir(exist_ok=True)
    examples = []
    for kind, seed, scene, pair in choose(records):
        clips = []
        for r in pair:
            video = work / r["id"] / "work" / r["request_id"] / f"ep_{scene}_0" / "rollout.mp4"
            index = {(r["id"], r["video_sha256"]): video}
            clips.append(rollouts.transcode(specs(r), index, exe))
        examples.append(dict(seed=seed, scene=scene, kind=kind, task="pull_cube_tool",
                             identical_initial_rgb=True, standard=clips[0], video=clips[1]))
    (DEST / "index.json").write_bytes((json.dumps(examples, indent=2, sort_keys=True)+"\n").encode())


def check(records, decode=True):
    if decode:
        sys.path.insert(0, str(ROOT / "analysis"))
        import rollouts
    examples = read(DEST / "index.json")
    files = set()
    for chosen, record in zip(choose(records), examples, strict=True):
        kind, seed, scene, pair = chosen
        assert record["kind"] == kind
        assert record["seed"] == seed and record["scene"] == scene
        assert record["identical_initial_rgb"] and pair[0]["initial_rgb"] == pair[1]["initial_rgb"]
        for r, side in zip(pair, ("standard", "video")):
            item = record[side]
            assert item["file"] == f'scene-{scene}-{r["id"]}.mp4'
            path = DEST / item["file"]
            assert item["preview_sha256"] == sha(path.read_bytes())
            assert item["frames"] == int(r["frames"]) == len(item["ticks"])
            assert item["physical_s"] == float(r["sim_s"]) == item["ticks"][-1] / 100
            assert item["ticks"][0] == 0 and item["ticks"] == sorted(set(item["ticks"]))
            check = specs(r)
            for key in ("id", "task", "scene", "seed", "arm", "outcome", "success", "steps",
                        "initial_rgb", "video_sha256", "candidate", "audit_grasp_and_tool_cube_ticks",
                        "audit_robot_cube_ticks", "audit_tool_grasp_ticks", "audit_tool_cube_ticks",
                        "audit_cube_base_initial_xy_m", "audit_cube_base_xy_m", "audit_cube_z_m"):
                assert item[key] == check[key]
            if decode:
                rollouts.check_stream(path, item)
            files.add(path)
    assert set(DEST.glob("*.mp4")) == files
    print(len(files), "previews checked")
    return examples


def page(examples, embed):
    for record in examples:
        for name in ("standard", "video"):
            item = record[name]
            path = DEST / item["file"]
            item["url"] = ("data:video/mp4;base64," + base64.b64encode(path.read_bytes()).decode()
                           if embed else "examples/" + item["file"])
    template = (ROOT / "analysis/rollouts.template.html").read_text(encoding="utf-8")
    template = template.replace("Отложенные сцены", "100 новых сцен").replace("23–24 декабря", "24 декабря")
    template = template.replace("Сравнение программ на одних и тех же сценах ManiSkill", "Кубик на 100 новых сценах")
    template = template.replace("Как справились две программы", "Как программы действуют на новых сценах")
    template = re.sub(r'<nav class="nav".*?</nav>',
        '<nav class="nav" aria-label="Выбор пары"><div><h2>Справился только стандартный GigaEvo</h2>'
        '<div class="buttons" id="stdbtn"></div></div><div><h2>Справилась только программа с видео</h2>'
        '<div class="buttons" id="vidbtn"></div></div>'
        '<div style="grid-column:1/-1"><h2>Особые случаи</h2><div class="buttons" id="cases"></div></div></nav>', template)
    template = template.replace('$(p.task==="peg_insertion_side"?"peg":"tool")', '$(p.kind!=="paired"?"cases":p.standard.success?"stdbtn":"vidbtn")')
    template = template.replace("btn.textContent=meaning(p)", 'btn.textContent=p.kind==="paired"?"Семя "+p.seed:labels[p.kind]')
    template = re.sub(r'<p>Внутри задачи.*?</p>', '<p>По каждой паре программ взяли первую сцену, '
        'которую решила только стандартная программа, и первую, которую решила только программа с видео. '
        'Порядок соответствует списку из 100 сцен в заранее зафиксированном протоколе. '
        'Два дополнительных примера показывают первое падение после контакта с инструментом и первый успех '
        'с прямым касанием без контакта крюка. Для оценки частот использованы все 600 исполнений.</p>', template)
    payload = json.dumps(examples, separators=(",", ":"), ensure_ascii=False).replace("<", "\\u003c")
    return template.replace("__DATA__", payload).encode()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, help="Build previews from local raw videos")
    cli.add_argument("--companion", type=Path, help="Optional self-contained copy")
    args = cli.parse_args()
    inputs = validate(HERE / "data")[0]
    if args.out:
        build(inputs, args.out)
    examples = check(inputs)
    if args.out:
        (HERE / "Rollouts.html").write_bytes(page(examples, False))
    else:
        assert (HERE / "Rollouts.html").read_bytes() == page(examples, False)
    if args.companion:
        args.companion.write_bytes(page(examples, True))
