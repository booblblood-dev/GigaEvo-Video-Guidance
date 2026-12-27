import numpy as np


class Planner:
    def __init__(self, spec):
        self.name = next(iter(spec['cameras']))
        self.cam = spec['cameras'][self.name]
        self.dim = spec['action_dim']
        self.arm = spec['action_layout']['arm'][0]
        self.grip = next((v[0] for k, v in spec['action_layout'].items() if 'gripper' in k), self.dim - 1)

    def reset(self, info):
        self.stage = 'look'
        self.age = 0
        self.target = None
        self.handle = None
        self.cube = None
        self.hook = None
        self.error = 1.

    def cloud(self, obs, color):
        rgb = obs[self.name + '_image'].astype(float)
        dep = obs[self.name + '_depth']
        if color == 'red':
            mask = (rgb[:, :, 0] > 70) & (rgb[:, :, 0] > rgb[:, :, 1] * 2) & (rgb[:, :, 0] > rgb[:, :, 2] * 2)
        else:
            mask = (rgb[:, :, 2] > 70) & (rgb[:, :, 2] > rgb[:, :, 0] * 1.8) & (rgb[:, :, 2] > rgb[:, :, 1] * 1.25)
        v, u = np.nonzero(mask & (dep > 0))
        z = dep[v, u]
        c = self.cam
        p = np.stack([(u-c['cx'])*z/c['fx'], (v-c['cy'])*z/c['fy'], z, np.ones_like(z)])
        return (obs[c['extrinsic_key']] @ p)[:3].T

    def distal(self, red):
        # Use the whole crossbar width, rather than its visible-pixel median.
        xmax = np.percentile(red[:, 0], 98)
        bar = red[red[:, 0] > xmax - .035]
        return np.array([np.median(bar[:, 0]),
                         (np.percentile(bar[:, 1], 5) + np.percentile(bar[:, 1], 95)) / 2,
                         np.percentile(bar[:, 2], 75)])

    def advance(self, stage, target):
        self.stage = stage
        self.age = 0
        self.target = target.copy()

    def act(self, obs):
        self.age += 1
        ee = np.asarray(obs['eef_pos']).reshape(-1)[:3]
        a = np.zeros(self.dim)
        red = self.cloud(obs, 'red')
        blue = self.cloud(obs, 'blue')
        if len(blue) > 5:
            self.cube = np.median(blue, axis=0)
        if self.stage == 'look':
            if len(red) < 15 or self.cube is None:
                a[self.grip] = 1
                return a
            xmin = np.percentile(red[:, 0], 2)
            shaft = red[(red[:, 0] > xmin + .025) & (red[:, 0] < xmin + .085)]
            if len(shaft) < 5:
                shaft = red
            self.handle = np.median(shaft, axis=0)
            self.height = np.percentile(red[:, 2], 75)
            self.advance('approach', self.handle + np.array([0, 0, .10]))
        reached = np.linalg.norm(self.target-ee) < .018
        if self.stage == 'approach' and (reached or self.age > 14):
            self.advance('descend', self.handle + np.array([0, 0, .005]))
        elif self.stage == 'descend' and (reached or self.age > 12):
            self.advance('grasp', self.target)
        elif self.stage == 'grasp' and self.age > 5:
            self.advance('lift', ee + np.array([0, 0, .09]))
        elif self.stage == 'lift' and (reached or self.age > 8):
            self.advance('align', ee)
        if self.stage in ('align', 'lower') and len(red) > 15:
            hook = self.distal(red)
            self.hook = hook
            desired = self.cube.copy()
            desired[0] += .085
            desired[2] = self.height + (.09 if self.stage == 'align' else .002)
            delta = desired - hook
            self.error = float(np.linalg.norm(delta[:2]))
            self.target = ee + delta
            if self.stage == 'align' and (self.error < .015 or self.age > 22):
                self.advance('lower', self.target)
            elif self.stage == 'lower' and ((self.error < .02 and abs(delta[2]) < .014) or self.age > 16):
                self.advance('pull', ee + np.array([-.32, 0, 0]))
        elif self.stage == 'pull':
            if len(red) > 15:
                hook = self.distal(red)
                self.target[2] = ee[2] + self.height + .002 - hook[2]
            if reached and np.linalg.norm(self.cube[:2]) > .58:
                self.advance('lift', ee + np.array([0, 0, .09]))
        a[self.grip] = 1 if self.stage in ('look', 'approach', 'descend') else -1
        a[self.arm:self.arm+3] = np.clip((self.target-ee)*18, -1, 1)
        return a

    def log(self):
        result = {'stage': self.stage, 'alignment_error': self.error}
        if self.hook is not None:
            result.update({'hook_x': float(self.hook[0]), 'hook_y': float(self.hook[1]), 'hook_z': float(self.hook[2]), 'tool_height': float(self.height), 'target_x': float(self.target[0]), 'target_y': float(self.target[1]), 'target_z': float(self.target[2])})
        if self.cube is not None:
            result.update({'cube_x': float(self.cube[0]), 'cube_y': float(self.cube[1])})
        return result


def make_planner(spec):
    return Planner(spec)
