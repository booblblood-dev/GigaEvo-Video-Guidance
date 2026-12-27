"""Generic template planner of the maniskill plugin (the warm start's starting material).

Observe, move toward the first object, stop: the depth of the spec's first camera is
back-projected (OpenCV axes, extrinsic in the robot base frame); the lowest valid points are the
support surface, and the nearest blob standing on it is "the object". The arm slice that
``embodiment.py`` declares as end-effector translation hovers the gripper above it, gripper open
(its open command also comes from ``embodiment.py``). No task fact and no robot number is written
here; the bootstrap agent turns this into a planner. Stages: look, hover, stop, lost.
"""

import numpy as np

from embodiment import FACTS

HOVER = 0.10  # metres above the object's top
GAIN = 10.0  # unitless: command per metre of error, clipped to [-1, 1]
STOP = 0.01  # metres
MIN_HEIGHT, MAX_HEIGHT = 0.01, 0.25  # metres above the support surface that count as objects


def points_in_base(obs, cam, name):
    depth = obs[name + "_depth"]
    v, u = np.nonzero(depth > 0)
    z = depth[v, u]
    pts = np.stack([(u - cam["cx"]) / cam["fx"] * z, (v - cam["cy"]) / cam["fy"] * z, z, np.ones_like(z)])
    return (obs[cam["extrinsic_key"]] @ pts)[:3].T


class Planner:
    def __init__(self, spec):
        self.name = next(iter(spec["cameras"]))
        self.cam = spec["cameras"][self.name]
        self.dim = spec["action_dim"]
        layout = spec["action_layout"]
        slice_name, n = next(iter(FACTS["motion"]["eef_translation"].items()), (None, 0))
        self.move = (layout[slice_name][0], layout[slice_name][0] + n) if slice_name else None
        grip = next((k for k in layout if "gripper" in k), None)
        self.grip = layout[grip][0] if grip and FACTS["gripper"] else None
        keys = spec.get("proprio_keys", ())
        self.eef_key = next((k for k in keys if k.endswith("eef_pos")), None)

    def reset(self, info):
        self.stage, self.target = "look", None

    def _locate(self, obs):
        pts = points_in_base(obs, self.cam, self.name)
        if len(pts) < 10:
            return None
        floor = np.percentile(pts[:, 2], 5)
        up = pts[(pts[:, 2] > floor + MIN_HEIGHT) & (pts[:, 2] < floor + MAX_HEIGHT)]
        if len(up) < 3:
            return None
        first = up[np.argmin(np.linalg.norm(up[:, :2], axis=1))]  # nearest to the base
        blob = up[np.linalg.norm(up[:, :2] - first[:2], axis=1) < 0.03]
        top = blob.mean(axis=0)
        top[2] = blob[:, 2].max()
        return top + np.array([0.0, 0.0, HOVER])

    def act(self, obs):
        a = np.zeros(self.dim)
        if self.grip is not None:
            a[self.grip] = FACTS["gripper"]["open"]
        if self.target is None:
            self.target = self._locate(obs)
        if self.target is None or self.move is None or self.eef_key is None:
            self.stage = "lost"
            return a
        err = self.target - np.asarray(obs[self.eef_key])
        self.stage = "stop" if np.linalg.norm(err) < STOP else "hover"
        s, e = self.move
        a[s:e] = np.clip(GAIN * err, -1.0, 1.0)[: e - s]
        return a

    def log(self):
        return {"stage": self.stage}


def make_planner(spec):
    return Planner(spec)
