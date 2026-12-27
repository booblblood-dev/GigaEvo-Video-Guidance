"""Split presentation inside ONE ordinary Codex exec session, only for K step 1.

The engine builds the normal task exactly as in A. Before Docker is created,
the coordinator moves the code and ordinary context into unmounted storage.
The only new command sends a small strategy over the existing trial socket.
The coordinator commits it before exposing any of those files.
"""
import ctypes
import json
import os
import struct
import time
from pathlib import Path

from gigaevo_robotics.coding_agents.limiter import AgentUnavailable
from .imagination import ARM, event, guard, sha, store

COMMAND = "qd-strategy"
HELPER = r'''#!{python}
import argparse, json, os, socket, sys
p = argparse.ArgumentParser()
p.add_argument("--status", action="store_true")
a = p.parse_args()
message = dict(strategy_status=True) if a.status else dict(strategy=sys.stdin.read(6001))
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
    conn.connect(os.environ["QD_TRY_SOCKET"])
    conn.sendall(json.dumps(message).encode() + b"\n")
    reply = json.loads(b"".join(iter(lambda: conn.recv(65536), b"")))
print(reply["text"])
sys.exit(0 if reply["ok"] else 2)
'''

INTRO = """This is one uninterrupted robot programming session with two stages.
Public task:
{description}

First, inspect the original pre-motion simulator RGB image and then the six
chronological sheets marked GENERATED. They sample one synthetic five-second
video that proposes a solution. Evaluate its physical plausibility critically.
You may reject any part or all of it. Only the simulator determines success.
Before seeing any code, actual execution or evaluation, formulate a preliminary
strategy in your own words. Include the action sequence, relative positions,
necessary physical interactions and any unreliable parts of the demonstration.
Give a concise plan, not code. If you reject the example, propose your own plan.

Your first command must be the following, replacing the placeholder with your
strategy (plain English, 40 to 6000 characters):

qd-strategy <<'PLAN'
<your preliminary strategy>
PLAN

Do not finish your turn after this command. Its reply opens the second stage
of this SAME session: the full programming task, editable code, recorded data
and tools. Follow those instructions and produce the program, revising your
plan as necessary. Do not copy the preliminary strategy into the package."""


def staged(record):
    evidence = record.get("imagination", {})
    return ARM == "K" and evidence.get("step") == 1 and evidence.get("status") == "paired"


def initial_prompt(root, ctx, record, description, prompt):
    if not staged(record):
        return prompt
    (root / "baseline_prompt.md").write_text(prompt)
    (ctx / "BASELINE_REQUEST.md").write_text(prompt)
    return INTRO.format(description=description)


def monotonic():
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


class Reads:
    """Observe reads of each expected physical file while the CLI is live.

    This verifies reads, not comprehension. File names do not appear in the
    CLI view_image events, so the two signals are recorded separately.
    """
    def __init__(self, base: Path, images):
        libc = ctypes.CDLL(None, use_errno=True)
        self.fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        guard(self.fd >= 0, "cannot monitor released files")
        self.watches = {}
        self.views = []
        try:
            for entry in images:
                path = base / entry["file"]
                guard(path.resolve().is_relative_to(base.resolve()) and not path.is_symlink(),
                      "baseline attachment path")
                watch = libc.inotify_add_watch(self.fd, os.fsencode(path), 1)  # IN_ACCESS
                guard(watch >= 0 and watch not in self.watches, "inotify watch unavailable")
                row = dict(file=entry["file"], sha256=entry["sha256"], opened=False)
                self.views.append(row)
                self.watches[watch] = row
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def missing(self):
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                break
            i = 0
            while i < len(data):
                wd, mask, _, size = struct.unpack_from("iIII", data, i)
                guard(not mask & 0x4000, "inotify queue overflow")
                if mask & 1 and wd in self.watches:
                    self.watches[wd]["opened"] = True
                i += 16 + size
        return [v["file"] for v in self.views if not v["opened"]]


class Stage:
    def __init__(self, root, scratch, record, task, python):
        guard(staged(record), "unexpected stage")
        self.root, self.scratch, self.run = root, scratch, root.parents[1]
        self.folder = root / "imagination"
        self.ctx, self.workspace = scratch / "context", task.workspace
        self.hold = scratch / "stage_hold"
        self.mid = record["mutation_id"]
        self.open = False
        self.error = None
        self.reads = None
        self.rows = json.loads((self.folder / "baseline_delivery.json").read_text())["images"]
        guard(self.rows and task.workspace == scratch / "workspace" and not task.log_dirs
              and not (self.folder / "strategy.txt").exists()
              and len(task.image_inputs) == 7 and all(p.parent == self.ctx / "demo" for p in task.image_inputs)
              and all(p.parent == scratch and p.name in ("context", "videoframes")
                      for p in task.read_only_dirs), "unexpected stage capability")
        # All paths mounted into Docker stay at their original absolute names.
        # Only the individual directories below scratch are mounted, never scratch.
        self.hold.mkdir(mode=0o700)
        for path in (self.workspace, self.ctx):
            path.rename(self.hold / path.name)
            path.mkdir(mode=0o700)
        (self.hold / "context/demo").rename(self.ctx / "demo")
        helper = scratch / "bin" / COMMAND
        helper.write_text(HELPER.format(python=python))
        helper.chmod(0o555)
        self.info = dict(status="pending", started_raw=monotonic(),
                         initial_prompt_sha256=sha(task.prompt.encode()),
                         baseline_prompt_sha256=sha((root / "baseline_prompt.md").read_bytes()),
                         initial_context=["demo"], initial_workspace=[], blocked_trials=0)
        guard(not any(self.workspace.iterdir()) and list(self.ctx.iterdir()) == [self.ctx / "demo"],
              "pre-strategy files visible")
        self.save()
        event(self.run, "strategy_start", mutation=self.mid)

    def save(self):
        store(self.folder / "stage.json", self.info)

    def handle(self, request):
        if self.error:
            return "REFUSED: infrastructure fault. End the session."
        try:
            if "strategy_status" in request:
                return self.status() if self.open else "REFUSED: submit your strategy first."
            if "strategy" in request:
                if self.open:
                    return "REFUSED: strategy already committed. " + self.status()
                s = request["strategy"]
                if (set(request) != {"strategy"} or not isinstance(s, str)
                        or not 40 <= len(s.strip()) <= len(s) <= 6000 or "\x00" in s):
                    return "REFUSED: submit 40 to 6000 characters as plain text."
                return self.release(s.strip())
            if not self.open:
                self.info["blocked_trials"] += 1
                return "REFUSED: submit your strategy first."
            missing = self.instructions()
            if missing:
                return "REFUSED: before running trials, " + missing
            return None  # ordinary trial, ordinary budgets
        except (Exception, AgentUnavailable) as exc:
            self.error = type(exc).__name__ + ": " + str(exc)[:300]
            return "REFUSED: infrastructure fault. End the session."

    def paths(self, files):
        return "\n".join(str(self.ctx / f) for f in files)

    def instructions(self):
        left = self.reads.missing()
        if "BASELINE_REQUEST.md" in left:
            return "read the complete task with cat " + str(self.ctx / "BASELINE_REQUEST.md")
        if left:
            return "open each remaining file with view_image:\n" + self.paths(left)
        return ""

    def status(self):
        return (self.instructions() or
                "All baseline attachments have been read. Follow BASELINE_REQUEST.md and complete your edits.")

    def release(self, strategy):
        guard(not any(self.workspace.iterdir()), "the workspace was modified before strategy commitment")
        with (self.folder / "strategy.txt").open("x", encoding="utf-8") as file:
            file.write(strategy)
            file.flush()
            os.fsync(file.fileno())
        self.info.update(strategy_sha256=sha(strategy.encode()), sealed_raw=monotonic())
        self.save()
        event(self.run, "strategy_sealed", mutation=self.mid,
              strategy_sha256=self.info["strategy_sha256"])
        task_text = dict(file="BASELINE_REQUEST.md", sha256=self.info["baseline_prompt_sha256"])
        self.reads = Reads(self.hold / "context", [task_text, *self.rows])
        for dest in (self.ctx, self.workspace):
            for path in sorted((self.hold / dest.name).iterdir()):
                # Same filesystem, no descendant traversal through the writable mount.
                path.rename(dest / path.name)
        self.info.update(unlocked_raw=monotonic())
        self.save()
        event(self.run, "context_unlocked", mutation=self.mid)
        (self.hold / "released").touch(exist_ok=False)
        self.open = True
        return (
            "Strategy recorded. You are now editing the parent package in the current directory. "
            "First read the complete task with cat " + str(self.ctx / "BASELINE_REQUEST.md")
            + ". Follow it in full. Before editing or running trials, inspect each of the following "
            "ordinary attachments with view_image. They include all normal diagnostic images and "
            "the six sheets of the actual simulation. Use qd-strategy --status to check remaining "
            "paths. Continue in this session until the program is ready.\n" +
            self.paths([row["file"] for row in self.rows])
        )

    def finish(self, result):
        calls = 0
        try:
            if self.reads:
                self.reads.missing()
                self.info["prompt_opened"] = self.reads.views[0]["opened"]
                self.info["views"] = self.reads.views[1:]
            for log in (self.root / "agent").glob("*.stdout"):
                for line in log.read_text(errors="replace").splitlines():
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if (e.get("type") == "item.completed" and
                            (e.get("item") or {}).get("tool") == "view_image"):
                        calls += 1
        finally:
            if self.reads:
                self.reads.close()
        ok = (not self.error and self.open and self.info["prompt_opened"] and result is not None
              and result.session_id and len(self.rows) <= calls
              and all(v["opened"] for v in self.info["views"]))
        self.info.update(status="ok" if ok else "incomplete", error=self.error,
                         session_id=result.session_id if result else None,
                         view_image_calls=calls, ended_raw=monotonic())
        self.save()
        event(self.run, "strategy_end", mutation=self.mid, status=self.info["status"])
        return self.info["status"]
