"""Substep RGB recorder and evaluator-private contact audit for GigaEvo-Robotics.

Install in a private copy only:
    python src/render_sync.py install /path/to/private/repo --width 832 --height 480

Runtime code uses the pre-existing single CPU PhysX scene and a separate SAPIEN
camera. No control steps, changes of state, trajectory replay or post-roll are
added. The installer anchors to the pinned GigaEvo-Robotics source revision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

FPS = 24
WIDTH, HEIGHT = 832, 480  # replaced at installation
# eye, target and vertical field of view (radians), fixed within each task.
VIEWS = {
    "StackCube-v1": ((0.52, 0.07, 0.39), (0.016, 0.0, 0.079), 1.0),
    "StackPyramid-v1": ((0.52, 0.07, 0.39), (0.016, 0.0, 0.079), 1.0),
    "PegInsertionSide-v1": ((0.68, -0.36, 0.40), (-0.015, 0.026, 0.057), 0.98),
    "PullCubeTool-v1": ((0.18, -0.60, 0.39), (-0.005, -0.14, 0.060), 0.965),
}
CONTACT_N = 1e-3


def camera_kwargs(task: Any) -> dict[str, Any]:
    """Only alter the display camera. The two robot sensors belong to the adapter."""
    from mani_skill.utils import sapien_utils

    eye, target, fov = VIEWS[task.env_name]
    return {
        "width": WIDTH,
        "height": HEIGHT,
        "fov": fov,
        "pose": sapien_utils.look_at(eye=list(eye), target=list(target)),
    }


def frame_schedule(horizon: int, control_freq: int, sim_freq: int) -> list[int]:
    """Closest 17k+5 frame count. Each timestamp is mapped once to a real tick."""
    if min(horizon, control_freq, sim_freq) <= 0 or sim_freq % control_freq:
        raise ValueError("Non-integer simulation/control ratio or empty horizon")
    ticks = horizon * (sim_freq // control_freq)
    count = 5 + 17 * round((FPS * horizon / control_freq - 5) / 17)
    if count < 5 or count > ticks + 1:
        raise ValueError("Cannot obtain distinct ticks at the required frame count")
    return [round(i * ticks / (count - 1)) for i in range(count)]


def frame_time(meta: dict, i: int) -> float:
    if "frame_ticks" in meta:
        return meta["frame_ticks"][i] / meta["sim_freq"]
    return meta["first_sim_time"] + i * meta["stride"] / meta["control_freq"]


def frame_step(meta: dict, i: int) -> int:
    """State is labelled like GigaEvo's pre-action observations. Last = T+1."""
    if "frame_ticks" in meta:
        return int(meta["first_step"]) + round(frame_time(meta, i) * meta["control_freq"])
    return int(meta["first_step"]) + i * int(meta["stride"])


def nearest_frame(meta: dict, sim_s: float) -> int:
    from bisect import bisect_left

    if "frame_ticks" in meta:
        ticks = meta["frame_ticks"]
        target = sim_s * meta["sim_freq"]
        i = bisect_left(ticks, target)
        if i >= len(ticks):
            return len(ticks) - 1
        return i - 1 if i and target - ticks[i - 1] <= ticks[i] - target else i
    index = round((sim_s - meta["first_sim_time"]) * meta["control_freq"] / meta["stride"])
    return min(int(meta["frames"]) - 1, max(0, index))


def step_frame(meta: dict, step: int) -> int:
    if "frame_ticks" in meta:
        return nearest_frame(meta, (step - meta["first_step"]) / meta["control_freq"])
    index = (step - int(meta["first_step"])) // int(meta["stride"])
    return min(int(meta["frames"]) - 1, max(0, index))


def effective_rate(meta: dict) -> float:
    """Sample rate in physical time. Container PTS use the common FPS instead."""
    if "frame_ticks" not in meta:
        return float(meta["control_freq"]) / int(meta["stride"])
    ticks, n = meta["frame_ticks"], int(meta["frames"])
    if (
        len(ticks) != n
        or not 1 <= int(meta["sim_freq"]) <= 10000
        or ticks[0] != 0
        or any(not isinstance(t, int) or t < 0 for t in ticks)
        or any(a >= b for a, b in zip(ticks, ticks[1:]))
    ):
        raise ValueError("Invalid physical timestamps")
    return (n - 1) * meta["sim_freq"] / ticks[-1] if n > 1 else FPS


def _peg_geometry(transform: Any, length: float, half_width: float, radius: float) -> dict:
    """Diagnostic geometry only. Test passage of the four longitudinal edges.

    In the hole frame x=-length is the front mouth. Intersect each edge of
    the square peg with this plane, check that its local x lies on the finite
    rod, and that all four intersections are inside the square aperture.
    """
    import numpy as np

    rot, center = transform[:3, :3], transform[:3, 3]
    head = center + rot[:, 0] * length
    cosine = float(rot[0, 0])
    entry = -length
    depth = float(head[0] - entry)
    trans_max = float(max(abs(head[1]), abs(head[2])))
    margin = None
    if cosine > 1e-8:
        sides = np.array([[-1, -1], [-1, 1], [1, -1], [1, 1]]) * half_width
        x = (entry - center[0] - sides @ rot[0, 1:]) / cosine
        if np.max(np.abs(x)) <= length + 1e-6:
            cross = center[1:] + np.column_stack((x, sides)) @ rot[1:, :].T
            margin = float(radius - np.max(np.abs(cross)))
    return {
        "peg_depth_m": depth,  # signed, relative to the front entrance
        "peg_axis_cos": cosine,
        "peg_head_linf_m": trans_max,
        "peg_head_in_channel": bool(0 <= depth <= 2 * length and trans_max <= radius),
        "peg_front_section_present": margin is not None,
        "peg_front_section_fits": margin is not None and margin >= -1e-6,
        **({"peg_entry_margin_m": margin} if margin is not None else {}),
    }


class PhysicsAudit:
    """Read-only 100 Hz audit. These scalar diagnostics never enter video metadata."""

    def __init__(self, u: Any, name: str):

        self.u, self.name = u, name
        self.labels = {
            link._bodies[0].entity.per_scene_id: "robot" for link in u.agent.robot.get_links()
        }
        if name == "PullCubeTool-v1":
            actors = {"tool": u.l_shape_tool, "cube": u.cube}
            self.grasp_target = "tool"
            self.base = u.agent.robot.get_links()[0].pose.p[0, :2].cpu().numpy().copy()
            self.initial_d = self._cube_distance()
            self.min_d = self.initial_d
            self.both = 0
            self.grasp_and_cube = 0
        else:
            actors = {"peg": u.peg, "box": u.box}
            self.grasp_target = "peg"
            self.hole_inv = u.box_hole_pose.inv().to_transformation_matrix()[0].cpu().numpy()
            self.length, self.half_width = map(float, u.peg_half_sizes[0, :2])
            self.radius = float(u.box_hole_radii.item())
            self.max_inserted = 0.0
            self.in_channel = 0
            self.min_offset = math.inf
        self.target = actors[self.grasp_target]
        self.labels.update({actor._bodies[0].entity.per_scene_id: k for k, actor in actors.items()})
        self.pairs = {frozenset(("robot", obj)): "robot_" + obj for obj in actors}
        self.pairs[frozenset(actors)] = "_".join(actors)
        self.counts = dict.fromkeys(self.pairs.values(), 0)
        self.first = dict.fromkeys(self.pairs.values(), -1)
        self.peaks = dict.fromkeys(self.pairs.values(), 0.0)
        self.grasped = 0
        self.first_grasp = -1
        self.dt = float(u.scene.px.timestep)
        self.last = {}
        self.n = 0

    def _cube_distance(self) -> float:
        import numpy as np

        return float(np.linalg.norm(self.u.cube.pose.p[0, :2].cpu().numpy() - self.base))

    def observe(self, tick: int) -> None:
        import numpy as np

        # A contact is a nontrivial net impulse on an individual rigid pair.
        # Robot contacts include all Panda links, not just the two fingers.
        impulses = {}
        for contact in self.u.scene.px.get_contacts():
            a, b = [v.entity.per_scene_id for v in contact.bodies]
            pair = self.pairs.get(frozenset((self.labels.get(a), self.labels.get(b))))
            if not pair:
                continue
            key = pair, min(a, b), max(a, b)
            v = impulses.setdefault(key, np.zeros(3))
            for point in contact.points:
                v += point.impulse if a < b else -point.impulse
        active = set()
        for (pair, _, _), v in impulses.items():
            force = float(np.linalg.norm(v) / self.dt)
            self.peaks[pair] = max(force, self.peaks[pair])
            if force > CONTACT_N:
                active.add(pair)
        for pair in active:
            self.counts[pair] += 1
            if self.first[pair] < 0:
                self.first[pair] = tick
        grip = "robot_" + self.grasp_target in active and bool(
            self.u.agent.is_grasping(self.target).item()
        )
        if grip:
            self.grasped += 1
            if self.first_grasp < 0:
                self.first_grasp = tick
        if self.name == "PullCubeTool-v1":
            self.both += int({"robot_tool", "tool_cube"} <= active)
            self.grasp_and_cube += int(grip and "tool_cube" in active)
            d = self._cube_distance()
            self.min_d = min(self.min_d, d)
            self.last = {"cube_base_xy_m": d, "cube_z_m": float(self.u.cube.pose.p[0, 2])}
        else:
            transform = self.hole_inv @ self.u.peg.pose.to_transformation_matrix()[0].cpu().numpy()
            self.last = _peg_geometry(transform, self.length, self.half_width, self.radius)
            self.min_offset = min(self.min_offset, self.last["peg_head_linf_m"])
            if self.last["peg_head_in_channel"]:
                self.in_channel += 1
                self.max_inserted = max(self.max_inserted, self.last["peg_depth_m"])
        self.n += 1

    def diagnostics(self) -> dict:
        info = {
            "samples": self.n,
            "hz": int(self.u.sim_freq),
            **{k + "_ticks": v for k, v in self.counts.items()},
            **{k + "_first_tick": v for k, v in self.first.items()},
            **{k + "_peak_n": v for k, v in self.peaks.items()},
            self.grasp_target + "_grasp_ticks": self.grasped,
            self.grasp_target + "_first_grasp_tick": self.first_grasp,
            **self.last,
        }
        if self.name == "PullCubeTool-v1":
            info.update(
                cube_base_initial_xy_m=self.initial_d,
                cube_base_min_xy_m=self.min_d,
                robot_tool_and_tool_cube_ticks=self.both,
                grasp_and_tool_cube_ticks=self.grasp_and_cube,
            )
        elif self.n:
            info.update(
                peg_max_depth_in_channel_m=self.max_inserted,
                peg_in_channel_ticks=self.in_channel,
                peg_min_head_linf_m=self.min_offset,
                peg_half_length_m=self.length,
                peg_half_width_m=self.half_width,
                hole_half_width_m=self.radius,
            )
        return {"audit_" + k: v for k, v in info.items()}


class SynchronizedCapture:
    """Instance-local hook called immediately after each PhysX substep.

    Only the recorder's video stream is replaced. Original diagnostic traces,
    planner images, step-indexed PNGs and contact sheets remain untouched.
    """

    def __init__(self, u: Any, task: Any, work: Path, mode: str):
        self.u, self.work, self.mode = u, Path(work), mode
        self.sim, self.ctl = int(u.sim_freq), int(task.control_freq)
        self.schedule = frame_schedule(task.horizon, self.ctl, self.sim)
        self.target_ticks = frozenset(self.schedule)
        self.tick = 0
        self.frame_ticks: list[int] = []
        self.hashes: list[str] = []
        self.own_seconds = 0.0
        self.proc = None
        self.errors = {}
        self.tmp = self.work / "rollout.partial.mp4"
        self.stream = self.work / "rollout.mp4"
        self.audit = None
        self.original = u._after_simulation_step
        self.overridden = "_after_simulation_step" in vars(u)
        self.hooked = False
        if task.env_name in ("PullCubeTool-v1", "PegInsertionSide-v1"):
            try:
                self.audit = PhysicsAudit(u, task.env_name)
            except Exception as exc:
                self.errors["audit_error"] = type(exc).__name__
        if mode != "off":
            try:
                self._open()
                self._capture()
            except Exception as exc:
                self._video_error(exc)
        u._after_simulation_step = self._after_simulation_step
        self.hooked = True

    def _open(self) -> None:
        from gigaevo_robotics.evaluation.video import find_ffmpeg

        if self.u.gpu_sim_enabled or self.u.num_envs != 1 or self.u._hidden_objects:
            raise RuntimeError("Only one CPU scene without hidden markers is supported")
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise FileNotFoundError("FFmpeg unavailable")
        self.proc = subprocess.Popen(
            [
                ffmpeg,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{WIDTH}x{HEIGHT}",
                "-r",
                str(FPS),
                "-i",
                "pipe:0",
                "-an",
                "-c:v",
                "libx264rgb",
                "-preset",
                "veryfast",
                "-threads",
                "2",
                "-crf",
                "0",
                "-pix_fmt",
                "rgb24",
                "-movflags",
                "+faststart",
                "-y",
                str(self.tmp),
            ],
            stdin=subprocess.PIPE,
        )

    def _capture(self) -> None:
        import numpy as np

        start = time.monotonic()
        rgb = self.u.render_rgb_array("render_camera")[0].cpu().numpy()
        if rgb.shape != (HEIGHT, WIDTH, 3) or rgb.dtype != np.uint8:
            raise ValueError(f"Unexpected observer buffer {rgb.shape}, {rgb.dtype}")
        data = np.ascontiguousarray(rgb).tobytes()
        if self.proc.stdin.write(data) != len(data):
            raise OSError("Truncated write to ffmpeg")
        self.hashes.append(hashlib.sha256(data).hexdigest())
        self.frame_ticks.append(self.tick)
        self.own_seconds += time.monotonic() - start

    def _after_simulation_step(self) -> None:
        self.original()
        self.tick += 1
        if self.audit is not None:
            try:
                self.audit.observe(self.tick)
            except Exception as exc:
                self.errors["audit_error"] = type(exc).__name__
                self.audit = None
        if self.proc is not None and self.tick in self.target_ticks:
            try:
                self._capture()
            except Exception as exc:
                self._video_error(exc)

    def _stop(self) -> None:
        if self.proc is not None:
            proc, self.proc = self.proc, None
            try:
                proc.stdin.close()
                if proc.wait(timeout=120):
                    raise OSError("FFmpeg failed")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def _video_error(self, exc: Exception) -> None:
        self.errors["render_sync_error"] = type(exc).__name__
        with suppress(Exception):
            self._stop()

    def _publish(self, success: bool) -> list[str]:
        if not self.frame_ticks or self.frame_ticks[-1] != self.tick:
            # Early terminal state between scheduled samples. No extra physics.
            self._capture()
        self._stop()
        if self.mode == "failed" and success:
            self.tmp.unlink(missing_ok=True)
            return []
        meta = {
            "width": WIDTH,
            "height": HEIGHT,
            "fps": FPS,
            "control_freq": self.ctl,
            "sim_freq": self.sim,
            "stride": 1,
            "first_step": 1,
            "first_sim_time": 0.0,
            "cameras": ["render_camera"],
            "frames": len(self.frame_ticks),
            "frame_ticks": self.frame_ticks,
            "physical_s": self.tick / self.sim,
            "video_s": len(self.frame_ticks) / FPS,
            "rgb_sha256": self.hashes,
            "video_sha256": hashlib.sha256(self.tmp.read_bytes()).hexdigest(),
            "h3_eligible": bool(not success and self.frame_ticks == self.schedule),
            "timing": "frame_ticks/sim_freq; PTS=i/fps; stride ignored when frame_ticks exists",
        }
        self.tmp.replace(self.stream)
        (self.work / "video.json").write_text(json.dumps(meta))
        return ["rollout.mp4", "video.json"]

    def finish(self, success: bool) -> tuple[dict, list[str]]:
        uris = []
        if self.proc is not None:
            try:
                uris = self._publish(success)
            except Exception as exc:
                self._video_error(exc)
        diag = {
            "render_sync_ticks": self.tick,
            "render_sync_frames": len(self.frame_ticks),
            "render_sync_capture_s": round(self.own_seconds, 6),
            **self.errors,
        }
        if self.audit is not None:
            diag.update(self.audit.diagnostics())
        self.close()
        return diag, uris

    def close(self) -> None:
        if self.hooked:
            if self.overridden:
                self.u._after_simulation_step = self.original
            else:
                del self.u._after_simulation_step
            self.hooked = False
        with suppress(Exception):
            self._stop()
        with suppress(OSError):
            self.tmp.unlink(missing_ok=True)


def attach_capture(env: Any, task: Any, work: Path, recorder: Any) -> SynchronizedCapture | None:
    if task.simulator != "maniskill" or task.env_name not in VIEWS:
        return None
    capture = SynchronizedCapture(env.u, task, work, recorder.video_mode if recorder else "off")
    if recorder is not None:
        recorder.video_mode = "off"  # SynchronizedCapture now owns this video stream
    return capture


def install(repo: Path, width: int = WIDTH, height: int = HEIGHT) -> None:
    """Apply the recorder to a clean *private* checkout with anchored edits."""
    repo = Path(repo).resolve()
    root = repo / "src" / "gigaevo_robotics"
    import os
    if repo.name != "repo" or not repo.is_relative_to(Path(os.environ["L"]).resolve()):
        raise ValueError("A disposable destination under L is required")
    if min(width, height) < 32 or max(width, height) > 4096 or width % 32 or height % 32:
        raise ValueError("H3 width and height must be multiples of 32 in [32,4096]")
    target = root / "evaluation/render_sync.py"
    if target.exists():
        raise FileExistsError("Render integration already present, install on a clean private copy")
    edits: dict[Path, str] = {}

    def patch(name: str, *pairs: tuple[str, str]) -> None:
        p = root / name
        text = p.read_text()
        for old, new in pairs:
            if text.count(old) != 1:
                raise RuntimeError(f"Patch mismatch in {p}: {old[:80]!r}")
            text = text.replace(old, new)
        edits[p] = text

    patch(
        "simulators/maniskill/adapter.py",
        (
            '        kwargs.setdefault("render_backend", "gpu")',
            """        from gigaevo_robotics.evaluation.render_sync import VIEWS, camera_kwargs
        if task.env_name in VIEWS:
            kwargs.setdefault("render_backend", "cpu")
            kwargs["human_render_camera_configs"] = camera_kwargs(task)
        else:
            kwargs.setdefault("render_backend", "gpu")""",
        ),
    )
    patch(
        "evaluation/episode.py",
        (
            "    def _t(self, env: Any) -> float | None:",
            """        from .render_sync import attach_capture
        self.sync_capture = attach_capture(env, task, work, self.rec)

    def _t(self, env: Any) -> float | None:""",
        ),
        (
            "        diag.update(telemetry)",
            """        diag.update(telemetry)
        if dx.sync_capture is not None:
            measured, saved = dx.sync_capture.finish(outcome is Outcome.SUCCESS)
            diag.update(measured)
            uris = (*uris, *saved)""",
        ),
        (
            "            dx.close_motion()",
            """            dx.close_motion()
            if dx.sync_capture is not None:
                dx.sync_capture.close()""",
        ),
    )
    patch(
        "evaluation/video.py",
        (
            '    meta = json.loads((episode_dir / "video.json").read_text())',
            """    from .render_sync import frame_step, frame_time, step_frame

    meta = json.loads((episode_dir / "video.json").read_text())""",
        ),
        (
            '    n, stride, first = int(meta["frames"]), int(meta["stride"]), int(meta["first_step"])',
            '    n = int(meta["frames"])',
        ),
        (
            'picks.add(min(n - 1, max(0, (int(rec["step"]) - first) // stride)))',
            'picks.add(step_frame(meta, int(rec["step"])))',
        ),
        (
            '''        step = first + i * stride
        sim_time = round(
            float(meta["first_sim_time"]) + i * stride / float(meta["control_freq"]), 3
        )
        name = f"frame_{step:05d}.png"''',
            '''        step = frame_step(meta, i)
        sim_time = round(frame_time(meta, i), 6)
        name = f"frame_{step:05d}.png"
        if "frame_ticks" in meta:
            name = f"frame_{i:05d}_step_{step:05d}.png"''',
        ),
    )
    patch(
        "evaluation/rollout_diagnosis/evidence.py",
        (
            '    first, stride, n = int(meta["first_step"]), int(meta["stride"]), int(meta["frames"])',
            "    from gigaevo_robotics.evaluation.render_sync import frame_step, step_frame",
        ),
        (
            "            idx = min(n - 1, max(0, (s - first) // stride))",
            "            idx = step_frame(meta, s)",
        ),
        ("first + idx * stride", "frame_step(meta, idx)"),
        ("{first + i * stride}", "{frame_step(meta, i)}"),
        (
            "[(first + i * stride, img) for i, img in tiles]",
            "[(frame_step(meta, i), img) for i, img in tiles]",
        ),
    )
    patch(
        "evolution/video_inspection.py",
        (
            "    clean = {key: raw[key] for key in keys}",
            """    clean = {key: raw[key] for key in keys}
    if "frame_ticks" in raw:
        for key in ("sim_freq", "frame_ticks", "fps", "physical_s", "video_s", "h3_eligible"):
            clean[key] = raw[key]""",
        ),
        (
            """        source_fps = freq / stride
        end = first_time + (n - 1) / source_fps""",
            """        from gigaevo_robotics.evaluation.render_sync import (
            effective_rate, frame_step, frame_time, nearest_frame,
        )
        source_fps = effective_rate(meta)
        end = frame_time(meta, n - 1)""",
        ),
        ("min(n - 1, max(0, round((t - first_time) * source_fps)))", "nearest_frame(meta, t)"),
        (
            """            step = int(meta["first_step"]) + index * stride
            time_s = first_time + index / source_fps""",
            """            step = frame_step(meta, index)
            time_s = frame_time(meta, index)""",
        ),
    )

    body = Path(__file__).read_text()
    edits[target] = body.replace(
        "WIDTH, HEIGHT = 832, 480  # replaced at installation\n",
        f"WIDTH, HEIGHT = {width}, {height}  # fixed in this experiment\n",
        1,
    )
    for path, data in edits.items():
        if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
            raise ValueError("Unexpected patch target")
        compile(data, str(path), "exec")
    for path, data in edits.items():
        # Write by replacement so even a hard-linked working copy stays independent.
        tmp = path.with_suffix(".render-sync.tmp")
        with tmp.open("x") as f:
            f.write(data)
        tmp.replace(path)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["install"])
    cli.add_argument("repo", type=Path)
    cli.add_argument("--width", type=int, default=WIDTH)
    cli.add_argument("--height", type=int, default=HEIGHT)
    args = cli.parse_args()
    install(args.repo, args.width, args.height)
