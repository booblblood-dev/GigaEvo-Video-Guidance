import numpy as np
from scipy.spatial.transform import Rotation


class Planner:
    def __init__(self, spec):
        self.name = next(iter(spec['cameras']))
        self.cam = spec['cameras'][self.name]
        self.dim = spec['action_dim']
        self.layout = spec['action_layout']
        self.arm = self.layout['arm']
        self.grip = next(v[0] for k, v in self.layout.items() if 'gripper' in k)
        self.notes = str(spec.get('notes', ''))

    def reset(self, info):
        self.stage = 'detect'
        self.age = 0
        self.t = 0
        self.target = None
        self.cube = None
        self.tool = None
        self.retries = 0

    def cloud(self, obs, kind):
        rgb = obs[self.name + '_image'].astype(float)
        d = obs[self.name + '_depth']
        r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
        mask = (r > 65) & (r > 1.8*g) & (r > 1.8*b) if kind == 'red' else (b > 65) & (b > 1.6*r) & (b > 1.3*g)
        v, u = np.nonzero(mask & (d > 0))
        z = d[v, u]
        p = np.stack(((u-self.cam['cx'])*z/self.cam['fx'], (v-self.cam['cy'])*z/self.cam['fy'], z, np.ones_like(z)))
        return (obs[self.cam['extrinsic_key']] @ p)[:3].T

    def change(self, stage, target):
        self.stage = stage
        self.target = target.copy()
        self.age = 0

    def act(self, obs):
        self.t += 1
        self.age += 1
        a = np.zeros(self.dim)
        pos = np.asarray(obs['eef_pos']).reshape(3)
        a[self.grip] = 1 if self.stage in ('detect', 'above', 'down') else -1
        if self.stage == 'detect':
            red = self.cloud(obs, 'red')
            blue = self.cloud(obs, 'blue')
            if len(red) < 10 or len(blue) < 3:
                return a
            self.tool = np.median(red, axis=0)
            self.cube = np.median(blue, axis=0)
            xy = red[:, :2]
            _, vec = np.linalg.eigh(np.cov(xy.T))
            axis = vec[:, -1]
            if np.dot(axis, self.tool[:2]) < 0:
                axis = -axis
            proj = xy @ axis
            lo, hi = np.percentile(proj, [5, 95])
            shaft = red[(proj > lo + .03) & (proj < lo + .09)]
            if len(shaft) < 3:
                shaft = red
            if self.retries:
                # Fit the rectangular footprint rather than a diagonal through the L.
                best = None
                for angle in np.linspace(-np.pi/2, np.pi/2, 91):
                    direction = np.array([np.cos(angle), np.sin(angle)])
                    normal = np.array([-direction[1], direction[0]])
                    along = xy @ direction
                    across = xy @ normal
                    bounds = np.percentile(along, [2, 98])
                    sides = np.percentile(across, [2, 98])
                    area = np.diff(bounds)[0] * np.diff(sides)[0]
                    if best is None or area < best[0]:
                        best = (area, direction, normal, bounds, sides)
                _, axis, normal, bounds, sides = best
                if np.diff(bounds)[0] < np.diff(sides)[0]:
                    axis, normal = normal, -axis
                proj = xy @ axis
                cross = xy @ normal
                lo, hi = np.percentile(proj, [2, 98])
                near = (proj < lo + .065)
                far = (proj > hi - .065)
                width_near = np.ptp(np.percentile(cross[near], [10, 90]))
                width_far = np.ptp(np.percentile(cross[far], [10, 90]))
                if width_far < width_near:
                    axis = -axis
                    proj = -proj
                    lo, hi = -hi, -lo
                shaft = red[(proj > lo + .025) & (proj < lo + .075)]
                if len(shaft) < 3:
                    shaft = red
            self.grasp = np.median(shaft, axis=0)
            self.grasp[2] = np.percentile(red[:, 2], 90) - .012
            tip = red[red[:, 0] > np.percentile(red[:, 0], 85)]
            self.offset = np.median(tip[:, :2], axis=0) - self.grasp[:2]
            yaw = np.arctan2(axis[1], axis[0])
            yaw = (yaw + np.pi/2) % np.pi - np.pi/2
            q = np.asarray(obs['eef_quat']).reshape(4)
            self.rot = Rotation.from_quat(q[[1, 2, 3, 0]])
            target = self.grasp.copy()
            target[2] += .15
            self.change('above', target)
        err = self.target - pos
        reached = np.linalg.norm(err) < .018
        if self.stage == 'above' and (reached or self.age > 18):
            self.change('down', self.grasp)
        elif self.stage == 'down' and (reached or self.age > 15):
            self.change('grasp', self.grasp)
        elif self.stage == 'grasp' and self.age >= 6:
            target = self.target.copy()
            target[2] += .12
            self.change('lift', target)
        elif self.stage == 'lift' and (reached or self.age > 10):
            red = self.cloud(obs, 'red')
            if len(red) > 10 and np.percentile(red[:, 2], 80) < self.grasp[2] + .045 and self.retries < 1:
                self.retries += 1
                self.stage = 'detect'
                self.age = 0
                a[self.grip] = 1
                return a
            target = self.cube.copy()
            target[:2] -= self.offset
            target[0] += .085
            target[2] = self.grasp[2] + .12
            self.change('extend', target)
        elif self.stage == "extend" and self.age < 12:
            red = self.cloud(obs, "red")
            if len(red) > 10:
                tip = red[red[:, 0] > np.percentile(red[:, 0], 85)]
                offset = np.median(tip[:, :2], axis=0) - pos[:2]
                self.target[:2] = self.cube[:2] - offset
                self.target[0] += .065
                self.target[1] -= .04
        elif self.stage == 'extend' and (reached or self.age > 16):
            target = self.target.copy()
            target[2] = self.grasp[2] - .008
            self.change('engage', target)
        elif self.stage == 'engage' and (reached or self.age > 10):
            target = self.target.copy()
            target[0] -= .35
            self.change('pull', target)
        elif self.stage == 'pull':
            blue = self.cloud(obs, 'blue')
            if len(blue) > 3:
                self.cube = np.median(blue, axis=0)
            red = self.cloud(obs, "red")
            if len(red) > 10 and len(blue) > 3:
                tip = red[red[:, 0] > np.percentile(red[:, 0], 85)]
                lateral = self.cube[1] - .04 - np.median(tip[:, 1])
                self.target[1] = pos[1] + np.clip(lateral, -.025, .025)
            if reached:
                target = self.target.copy()
                target[0] -= .06
                self.target = target
        err = self.target - pos
        s, e = self.arm
        a[s:s+3] = np.clip(err / .12, -1, 1)
        if self.stage == "pull":
            a[s:s+3] = np.clip(err / .12, -.5, .5)
        if e-s >= 6:
            q = np.asarray(obs['eef_quat']).reshape(4)
            cur = Rotation.from_quat(q[[1, 2, 3, 0]])
            rv = (self.rot * cur.inv()).as_rotvec()
            a[s+3:s+6] = 0
        return a

    def log(self):
        return {'stage': self.stage, 'notes': self.notes, 'target': str(self.target), 'tool': str(self.tool), 'cube': str(self.cube)}


def make_planner(spec):
    return Planner(spec)
