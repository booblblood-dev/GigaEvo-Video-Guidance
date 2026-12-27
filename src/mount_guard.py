"""Inspect only the newly created local sandbox's bind list, before starting it.

Keep a count by class. Never record the environment, command or local filenames.
"""
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import time


def check_mounts(docker, name, env, task, reads, writes):
    session = Path(os.environ["SESSION"])
    lab = session.parent
    sid = (session / "sandbox-id.txt").read_text().strip()
    scratch = lab / "sc" / sid
    temp = lab / "tm" / sid
    giga = Path(os.environ["GIGAEVO_HOME"])
    assert scratch == Path(os.environ["STUDY_SCRATCH"])
    assert temp == Path(os.environ["TMPDIR"])
    assert task.workspace.is_relative_to(scratch)
    assert task.task_id == "initial-picture" or task.task_id.startswith("mutation-")
    markers = json.loads((Path(os.environ["STUDY"]) / "checks/isolation-markers.json").read_bytes())
    for key, label in markers.items():
        assert (lab / "guard" / key / "unavailable.txt").read_text().strip() == label

    allowed = {
        scratch: "run_scratch", temp: "run_temp", giga / "repo/.venv-gigaevo": "python_env",
        giga / "tools/codex": "codex_binary", Path("/usr/bin/python3.12"): "interpreter",
        Path("/usr/lib/python3.12"): "standard_library",
    }
    access = {p: False for p in reads}
    access.update({p: True for p in writes})
    mounts = json.loads(subprocess.check_output(
        [docker, "inspect", "--format", "{{json .Mounts}}", name], env=env, timeout=15))
    counts = Counter()
    for entry in mounts:
        source = Path(entry["Source"])
        assert entry["Type"] == "bind" and str(source) == entry["Destination"]
        assert source.resolve() == source and access.pop(source) == entry["RW"]
        matches = [label for base, label in allowed.items() if source.is_relative_to(base)]
        assert len(matches) == 1, "unexpected container mount"
        label = matches[0]
        if label in ("run_temp", "run_scratch"):
            hold = task.workspace.parent / "stage_hold"
            assert source not in (scratch, temp, task.workspace.parent)
            assert not hold.is_relative_to(source) and not source.is_relative_to(hold)
            if label == "run_scratch":
                assert source.is_relative_to(task.workspace.parent)
        else:
            assert not entry["RW"]
        counts[label] += 1
    assert not access and counts["run_scratch"] >= 2 and counts["codex_binary"] == 1
    row = dict(ts=time.time(), task_id=task.task_id, mounts=len(mounts), counts=dict(counts),
               other_searches_mounted=False, study_mounted=False, markers_checked=len(markers))
    with (session / "mounts.jsonl").open("a") as out:
        out.write(json.dumps(row) + "\n")
