"""Build a local, dependency-free research overview from the public tables."""
from argparse import ArgumentParser
import csv
import sys
import json
from pathlib import Path
from compare import ROOT, TASKS, analyze, get


def transfer_report():
    folder = ROOT / "transfer/data"
    sys.path.insert(0, str(folder.parent))
    from analyze import build as verify
    res = verify(folder)
    with (folder / "scenes.csv").open(newline="", encoding="utf-8") as f:
        scenes = [{name: (float(x) if name == "initial_distance_m" else int(x))
                   for name, x in line.items()} for line in csv.DictReader(f)]
    return dict(result=res["transfer"], reference=res["original"]["by_search"], scenes=scenes)


def build(out, companion_files=False):
    data = analyze()
    assert data == get(ROOT / "data/results/comparison.json")
    examples = get(ROOT / "examples/simulator/index.json")
    proof = get(ROOT / "data/results/diagnostics.json")
    links = {"100 новых сцен": "#transfer", "Статья в PDF": "../report/GigaEvo-Video-Guidance.pdf",
             "Новые парные записи": "Transfer_Rollouts.html" if companion_files else "../transfer/Rollouts.html",
             "Видео симулятора": "GigaEvo_Rollouts.html" if companion_files else "Rollouts.html",
             "Демонстрации Kling": "Kling_Audit.html" if companion_files else "Kling.html",
             "Проверка Kling": "../data/verification/kling.json"}
    if companion_files:
        links.update({"Таблицы Excel": "GigaEvo_Comparison.xlsx", "600 эпизодов": "episodes.csv", "Для сдачи": "GigaEvo_Submission.zip"})
    else:
        links.update({"Исходные эпизоды": "../data/public/final_episodes.csv",
                      "600 эпизодов": "../transfer/data/episodes.csv"})
    items = []
    for key in ("all", TASKS[1], TASKS[0]):
        all_tasks = key == "all"
        pairs = [p for p in data["pairs"] if all_tasks or p["task"] == key]
        group = data["tasks"][key]
        raw = []
        for p in pairs:
            raw.append(dict(seed=p["seed"], task="Кубик" if p["task"] == TASKS[1] else "Штифт",
                            std=p["standard_wins"], vid=p["video_wins"], gain=p["difference_pp"],
                            both=p["both"], neither=p["neither"], only_std=p["standard_only"],
                            only_vid=p["video_only"], affected=p["interrupted"]))
        items.append(dict(key=key, pairs=raw, meta=group["paired"], horizon=data["budget"]["horizon"],
                          scores=[group[a]["wins"] for a in "AK"], episodes=group["A"]["episodes"],
                          rate=[group[a]["mean"]["heldout"] for a in "AK"],
                          source=data["budget"]["points"][key],
                          curves={a: group[a]["curve"] for a in "AK"},
                          scenes=None if all_tasks else proof["tasks"][key]["scenes"],
                          examples=[dict(idx=i, scene=p["scene"], seed=p["seed"], kind=p["kind"],
                                         task="Кубик" if p["task"] == TASKS[1] else "Штифт",
                                         std=p["standard"]["success"], vid=p["video"]["success"])
                                    for i,p in enumerate(examples) if all_tasks or p["task"] == key]))
    info = dict(links=links, items=items, transfer=transfer_report(), sensitivity=data["uninterrupted"]["heldout"]["delta"]*100)
    template = (ROOT / "analysis/overview.template.html").read_text(encoding="utf-8")
    page = template.replace("__DATA__", json.dumps(info, ensure_ascii=False, separators=(",", ":")).replace("<","\\u003c"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(page.encode())
    print(out.name, "generated")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--companion", type=Path, help="Additional index for the full local delivery folder")
    args = cli.parse_args()
    build(ROOT / "docs/Results.html")
    if args.companion:
        build(args.companion, True)
