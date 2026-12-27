"""Descriptive A/K statistics for independent searches paired by task and seed.

Adapted from the study's paired_stats.py, using only new exports.
Each row represents one complete search. Summaries are JSON-friendly dictionaries.
Curves contain (observed cumulative cost, value) pairs, including origin and end.
No interpolation, padding, random resampling, or statistical significance tests.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Mapping
from math import fsum, hypot, isfinite, sqrt
from numbers import Integral, Real
from statistics import fmean, stdev

__all__ = [
    "paired_summary", "step_value", "step_auc", "paired_curves",
    "first_success", "paired_first_success",
]
_ARMS = ("A", "K")
_COLUMNS = (*_ARMS, "delta")


def _number(value):
    if isinstance(value, bool) or not isinstance(value, Real) or not isfinite(value):
        raise ValueError(f"expected a finite number, got {value!r}")
    return float(value)


def _pairs(rows, field, parse):
    result = defaultdict(dict)
    for row in rows:
        if not isinstance(row, Mapping) or not {"task", "seed", "arm", field} <= row.keys():
            raise ValueError(f"each row needs task, seed, arm and {field!r}")
        task, seed, arm = row["task"], row["seed"], row["arm"]
        if not isinstance(task, str) or not task.strip() or arm not in _ARMS:
            raise ValueError("expected a nonempty task name and arm A or K")
        if isinstance(seed, bool) or not isinstance(seed, Integral):
            raise ValueError("seed must be an integer")
        key = (task, int(seed))
        if arm in result[key]:
            raise ValueError(f"duplicate search for {key}, arm {arm}")
        result[key][arm] = parse(row[field])
    if not result:
        raise ValueError("at least one matched pair is required")
    for key, arms in result.items():
        if len(arms) != 2:
            raise ValueError(f"unmatched search for {key}")
    return dict(sorted(result.items()))


def _stats(values):
    n = len(values)
    mean = fmean(values)
    lo, hi = min(values), max(values)
    sd = stdev(values) if n > 1 else None
    # Deleting the largest observation gives the smallest remaining mean.
    return dict(mean=mean, min=lo, max=hi, sd=sd,
                se=sd / sqrt(n) if n > 1 else None,
                loo_min=mean + (mean - hi) / (n - 1) if n > 1 else None,
                loo_max=mean + (mean - lo) / (n - 1) if n > 1 else None)


def _macro(parts):
    if len(parts) == 1:
        return dict(parts[0])
    # Tasks are fixed strata of equal weight. Across-task spread describes
    # heterogeneity. The conditional SE uses only within-task replication.
    n = len(parts)
    means = [p["mean"] for p in parts]
    mean = fmean(means)
    out = dict(mean=mean, min=min(means), max=max(means), sd=stdev(means),
               se=None, loo_min=None, loo_max=None)
    if all(p["se"] is not None for p in parts):
        out["se"] = hypot(*(p["se"] for p in parts)) / n
        for key, bound in (("loo_min", min), ("loo_max", max)):
            out[key] = mean + bound(p[key] - p["mean"] for p in parts) / n
    return out


def _summary(data, value):
    by_task = defaultdict(list)
    for (task, seed), pair in data.items():
        a, b = (value(pair[arm]) for arm in _ARMS)
        by_task[task].append(dict(task=task, seed=seed, A=a, K=b, delta=_number(b - a)))
    tasks = {}
    for task, pairs in by_task.items():
        stats = {k: _stats([p[k] for p in pairs]) for k in _COLUMNS}
        tasks[task] = dict(n_pairs=len(pairs), pairs=pairs, **stats)
    macro = {k: _macro([s[k] for s in tasks.values()]) for k in _COLUMNS}
    overall = dict(n_tasks=len(tasks), n_pairs=len(data),
                   task_weights={t: 1 / len(tasks) for t in tasks},
                   dispersion_unit="task_mean" if len(tasks) > 1 else "pair",
                   **macro)
    return dict(tasks=tasks, overall=overall)


def paired_summary(rows, metric="metric"):
    """Match scalar run metrics. Delta is K minus A. Tasks have equal weight."""
    return _summary(_pairs(rows, metric, _number), lambda x: x)


def _bounded(value, end):
    h = _number(value)
    if not 0 <= h <= end:
        raise ValueError(f"cost {h} is outside the common observed range [0, {end}]")
    return h


class _Steps:
    def __init__(self, points):
        self.x, self.y = [], []
        try:
            for x, y in points:
                x, y = _number(x), _number(y)
                if self.x and x < self.x[-1]:
                    raise ValueError("costs must be nondecreasing in observation order")
                self.x.append(x)
                self.y.append(y)
        except TypeError as exc:
            raise ValueError("expected a sequence of (cost, value) observations") from exc
        if not self.x or self.x[0] != 0:
            raise ValueError("each curve must explicitly start at cost 0")
        self.end = self.x[-1]

    def at(self, x):
        # The last event wins at tied costs. Earlier ties have zero width.
        return self.y[bisect_right(self.x, x) - 1]

    def auc(self, h):
        if h == 0:
            return None
        return fsum(y * (min(right, h) - left)
                    for left, right, y in zip(self.x, self.x[1:], self.y)
                    if left < h) / h

    def first(self, h):
        for x, y in zip(self.x, self.y):
            if x > h:
                break
            if y > 0:
                return dict(time=x, event=True, censored=False, horizon=h)
        return dict(time=h, event=False, censored=True, horizon=h)


def step_value(points, at):
    """Right-continuous value within the observed cost interval."""
    data = _Steps(points)
    return data.at(_bounded(at, data.end))


def step_auc(points, horizon=None):
    """Integral of the observed step function divided by H. Returns None at H=0."""
    data = _Steps(points)
    h = data.end if horizon is None else _bounded(horizon, data.end)
    return data.auc(h)


def _matched_curves(rows, curve, horizon):
    data = _pairs(rows, curve, _Steps)
    end = min(c.end for pair in data.values() for c in pair.values())
    return data, end if horizon is None else _bounded(horizon, end)


def paired_curves(rows, curve="curve", horizon=None, grid=None):
    """Compare curves through the smallest observed end or a shorter horizon.

    Points include 0 and H. A supplied display grid leaves integration unchanged.
    AUC and endpoint summaries are calculated from each individual search.
    """
    data, h = _matched_curves(rows, curve, horizon)
    if grid is None:
        grid = (x for pair in data.values() for c in pair.values() for x in c.x if x <= h)
    times = sorted({0., h, *(_bounded(x, h) for x in grid)})
    points = []
    for x in times:
        stats = _summary(data, lambda c: c.at(x))
        points.append(dict(x=x, **stats))
    return dict(horizon=h, grid=times, points=points, endpoint=stats,
                auc=_summary(data, lambda c: c.auc(h)) if h > 0 else None)


def first_success(points, horizon=None):
    """First observed positive success rate through H, or right-censor at H."""
    data = _Steps(points)
    h = data.end if horizon is None else _bounded(horizon, data.end)
    return data.first(h)


def paired_first_success(rows, curve="curve", horizon=None):
    """Report success by H and restricted time min(T, H) for all matched searches."""
    data, h = _matched_curves(rows, curve, horizon)
    results, runs = {}, []
    for (task, seed), pair in data.items():
        results[task, seed] = {}
        for arm in _ARMS:
            event = pair[arm].first(h)
            results[task, seed][arm] = event
            runs.append(dict(task=task, seed=seed, arm=arm, **event))
    return dict(horizon=h, runs=runs,
                event_rate=_summary(results, lambda event: float(event["event"])),
                restricted_time=_summary(results, lambda event: event["time"]))


# Measurements are read only after the audit of the full campaign.
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
METRICS = (
    "heldout", "validation", "selected_dev", "best_dev", "mean_best", "first_best",
    "first_child_valid", "first_observed", "max_dev_subgoal", "heldout_subgoal", "accepted",
    "children", "no_child", "improvements", "regressions", "final_elites", "trial_calls",
    "paid_evaluations", "all_attempts", "tokens", "coding_tokens", "input_uncached", "cache_read",
    "output", "writer_tokens", "writer_elapsed_s", "strategy_s", "fal_s", "fal_cost_usd",
    "search_wall_s", "all_wall_s", "sol_incl_trial_s", "trial_s", "official_s", "overhead_s",
)
TOKEN_METRICS = {"tokens", "coding_tokens", "input_uncached", "cache_read", "output", "writer_tokens"}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def analyze(data):
    runs = [dict(r) for r in data["searches"]]
    assert len({r["id"] for r in runs}) == len(runs) == 12
    assert all(r["series"] == "AK" and not r["pilot"] for r in runs)
    attempts = defaultdict(list)
    progress = defaultdict(list)
    for row in data["attempts"]:
        attempts[row["id"]].append(row)
    for row in data["progress"]:
        progress[row["id"]].append(row)
    raw = []
    groups = defaultdict(dict)
    settings = {s["id"]: s for s in data["settings"]}
    for r in runs:
        tag = r["id"]
        assert [x["step"] for x in attempts[tag]] == list(range(1, 7))
        first = attempts[tag][0]
        assert [x["step"] for x in progress[tag]] == [0, 0, 1, 2, 3, 4, 5, 6, 6]
        assert r["generations"] == r["paired_exposures"] == int(r["arm"] == "K")
        assert r["heldout_count"] == 20 and r["heldout"] == r["heldout_wins"] / 20
        r["first_best"] = first["best"]
        r["first_child_valid"] = int(first["rate"] is not None)
        r["first_observed"] = int(r["first_observed"])
        groups[r["task"], r["seed"]][r["arm"]] = r
        raw.append(dict(id=tag, task=r["task"], seed=r["seed"], arm=r["arm"], ordinal=r["ordinal"],
                        first_child_dev=first["rate"], heldout_wins=r["heldout_wins"],
                        complete_usage=r["session_usage_complete"], **{k: r.get(k) for k in METRICS}))
    assert len(groups) == 6 and len({task for task, seed in groups}) == 2
    for group in groups.values():
        a, k = group["A"], group["K"]
        left, right = settings[a["id"]], settings[k["id"]]
        assert left["splits"] == right["splits"] and dict(left["cfg"], arm="K") == right["cfg"]
        assert a["template_sha256"] == k["template_sha256"] and a["task_digest"] == k["task_digest"]
        assert attempts[a["id"]][0]["initial_rgb"] == attempts[k["id"]][0]["initial_rgb"]
    complete = all(r["session_usage_complete"] for r in runs)
    metrics = {m: paired_summary(runs, m) for m in METRICS if (complete or m not in TOKEN_METRICS)
               and all(r.get(m) is not None for r in runs)}
    assert all(stat["n_pairs"] == 3 for stat in metrics["heldout"]["tasks"].values())
    budgets = {}
    for axis in ("wall_s", "simulations", "tokens"):
        if axis == "tokens" and not complete:
            continue
        curves = [dict(task=r["task"], seed=r["seed"], arm=r["arm"],
                       curve=[(x[axis], x["best_dev"]) for x in progress[r["id"]]]) for r in runs]
        budgets[axis] = dict(progress=paired_curves(curves, grid=[]), first=paired_first_success(curves))
    totals = {}
    for arm in _ARMS:
        sample = [r for r in runs if r["arm"] == arm]
        totals[arm] = {m: sum(r[m] for r in sample) for m in (
            "heldout_wins", "heldout_count", "all_wall_s", "search_wall_s", "tokens", "writer_tokens",
            "writer_elapsed_s", "strategy_s", "fal_s", "fal_cost_usd", "generations", "paid_evaluations",
            "missing_usage", "interrupted_attempts", "rate_limits")}
    return dict(raw=raw, metrics=metrics, budgets=budgets, totals=totals, complete_usage=complete,
                primary_difference_pp=metrics["heldout"]["overall"]["delta"]["mean"] * 100)


def costs(data):
    """Separate technical runs from scored outcomes, and count each fal request exactly once."""
    admission = read(ROOT / "data/admission.json")
    pilot = []
    for tag, expected in admission["checks"].items():
        proof = ROOT / "checks" / f"pilot-{tag}.json"
        assert digest(proof) == expected
        delivery = read(proof)["delivery"]
        if delivery["request_id"]:
            pilot.append(dict(id=tag, request_id=delivery["request_id"], cost_usd=delivery["cost_usd"]))
    scored = [{k: row[k] for k in ("id", "request_id", "cost_usd")} for row in data["clips"]]
    all_rows = pilot + scored
    assert len(pilot) == 2 and len(scored) == 6 and len({x["request_id"] for x in all_rows}) == 8

    def usd(seq):
        return round(fsum(float(x["cost_usd"]) for x in seq), 6)

    assert usd(all_rows) <= read(ROOT / "configs/plan.json")["kling"]["total_cap_usd"]
    return dict(technical=pilot, scored=scored, technical_usd=usd(pilot), scored_usd=usd(scored), total_usd=usd(all_rows))


def report(summary):
    stats = summary["metrics"]
    billed = summary["fal"]
    held = stats["heldout"]["overall"]
    left, right = summary["totals"]["A"], summary["totals"]["K"]
    names = {"peg_insertion_side": "Вставка штыря", "pull_cube_tool": "Куб и инструмент"}
    lines = ["# Стандартный GigaEvo и GigaEvo со стартовым видео Kling", "",
             "Стандартный GigaEvo работал без демонстрации. В эксперименте «GigaEvo со стартовым видео Kling» перед программированием на первом шаге "
             "агент видел начальный кадр и 24 кадра пятисекундного ролика. Он сохранял стратегию, затем "
             "получал обычный контекст в той же сессии.", "",
             "## Финальная проверка на отложенных сценах", "",
             f"Стандартный GigaEvo успешно завершил {left['heldout_wins']} из {left['heldout_count']} эпизодов "
             f"({held['A']['mean']:.2%}). GigaEvo со стартовым видео Kling успешно завершил {right['heldout_wins']} из {right['heldout_count']} "
             f"({held['K']['mean']:.2%}). Средняя парная разница относительно стандартного GigaEvo составила "
             f"**{summary['primary_difference_pp']:+.2f} п. п.**", "",
             "| Задача | Семя поиска | Стандартный GigaEvo | GigaEvo со стартовым видео Kling | Разница, п. п. |",
             "|---|---:|---:|---:|---:|"]
    for task, part in stats["heldout"]["tasks"].items():
        name = names.get(task, task)
        for p in part["pairs"]:
            lines.append(f"| {name} | {p['seed']} | {p['A']:.0%} | {p['K']:.0%} | {p['delta']*100:+.0f} |")
        lines.append(f"| **{name}** | **Среднее** | {part['A']['mean']:.2%} | "
                     f"{part['K']['mean']:.2%} | **{part['delta']['mean']*100:+.2f}** |")
    d = held["delta"]
    lines.extend(["", "Единица сравнения — пара поисков с одной задачей и одним семенем. "
                  "Каждая задача получила вес ½. На задачу приходится три пары. "
                  "Двадцать сцен одной программы дают одну оценку. "
                  "При исключении по одной паре и сохранении весов задач средняя разница менялась "
                  f"от {100*d['loo_min']:+.2f} до {100*d['loo_max']:+.2f} п. п. "
                  "Выборка мала. Сравнение описывает эффект всего модуля вместе с предварительным планированием.",
                  "", "## Средние показатели одного поиска", "",
                  "| Показатель | Стандартный GigaEvo | GigaEvo со стартовым видео Kling | Разница |", "|---|---:|---:|---:|"])
    labels = {"first_best": "Лучший результат после первого шага, %",
              "first_child_valid": "Первый шаг с оценённым потомком, %",
              "best_dev": "Лучший результат при разработке, %",
              "mean_best": "Средний лучший результат по шести шагам, %",
              "selected_dev": "Выбранная программа на сценах разработки, %",
              "validation": "Проверка на валидации, %", "heldout": "Отложенные сцены, %",
              "first_observed": "Хотя бы один успех при разработке, %",
              "paid_evaluations": "Фактические эпизоды поиска", "tokens": "Токены с учётом чтения кэша",
              "writer_tokens": "Из них автор запроса Kling", "writer_elapsed_s": "Работа автора запроса, с",
              "fal_s": "Ожидание Kling, с", "strategy_s": "Подготовка стратегии внутри сессии, с",
              "search_wall_s": "Поиск, с", "all_wall_s": "Поиск и финализация, с"}
    for m, label in labels.items():
        if m not in stats:
            continue
        v = stats[m]["overall"]
        factor = 100 if label.endswith("%") else 1
        a, k, delta = [v[c]["mean"] * factor for c in ("A", "K", "delta")]
        lines.append(f"| {label} | {a:.2f} | {k:.2f} | {delta:+.2f} |")
    lines += ["", "После шага без оценённого потомка сохраняется достигнутый лучший результат. "
              "При подсчёте времени поиск включает ожидание сервиса, работу автора запроса и сеансы программирования. "
              "Стратегия входит в первый сеанс. Её токены отдельно не выделяются.",
              "", "## Расходы fal", "",
              f"Расчёт по тарифу fal для шести зачётных видео даёт {billed['scored_usd']:.2f} USD, "
              f"для двух технических — {billed['technical_usd']:.2f} USD. Всего {billed['total_usd']:.2f} USD. "
              "Технические поиски исключены из сравнения.", ""]
    if not summary["complete_usage"]:
        lines += ["В части сессий отсутствуют данные о токенах. Сравнение по токенам исключено.", ""]
    lines += ["[Данные поисков](searches.csv) · [Результаты по парам и при одинаковых затратах](summary.json)", ""]
    return "\n".join(lines)


def main():
    if not __debug__:
        raise RuntimeError("Run checks without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, default=ROOT / "data/all")
    cli.add_argument("--out", type=Path, default=ROOT / "data/results")
    opt = cli.parse_args()
    file = opt.data / "tables.json.gz"
    expected, = [line.split("  ", 1)[0] for line in (opt.data / "SHA256SUMS").read_text().splitlines()
                 if line.endswith("  tables.json.gz")]
    assert digest(file) == expected and not opt.out.exists()
    with gzip.open(file, "rt", encoding="utf-8") as f:
        tables = json.load(f)
    assert [r["id"] for r in tables["searches"]] == read(ROOT / "data/preregistration.json")["order"]
    summary = dict(source_sha256=expected, **analyze(tables), fal=costs(tables))
    md = report(summary)
    opt.out.mkdir(parents=True)
    (opt.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
                                          + "\n", encoding="utf-8", newline="\n")
    (opt.out / "RESULTS.md").write_text(md, encoding="utf-8", newline="\n")
    with (opt.out / "searches.csv").open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(summary["raw"][0]))
        writer.writeheader()
        writer.writerows(summary["raw"])
    hashes = [digest(opt.out / name) + "  " + name for name in ("summary.json", "RESULTS.md", "searches.csv")]
    (opt.out / "SHA256SUMS").write_text("\n".join(hashes) + "\n", encoding="utf-8", newline="\n")
    print(opt.out / "RESULTS.md")


if __name__ == "__main__":
    main()
