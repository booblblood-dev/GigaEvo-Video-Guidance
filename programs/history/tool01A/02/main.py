import numpy as np
from scipy.spatial.transform import Rotation


class Planner:
    def __init__(self, spec):
        self.name = next(iter(spec['cameras']))
        self.cam = spec['cameras'][self.name]
        self.dim = spec['action_dim']
        self.arm = spec['action_layout']['arm'][0]
        self.grip = next((v[0] for k, v in spec['action_layout'].items() if 'gripper' in k), self.dim - 1)

    def reset(self, info):
        self.stage = 'look'
        self.t = 0
        self.age = 0
        self.target = None
        self.cube = None
        self.handle = None
        self.orientation = None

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

    def hook_point(self, red):
        tip = np.percentile(red[:, 0], 98)
        bar = red[red[:, 0] > tip - .025]
        point = np.median(bar, axis=0)
        point[1] = (np.percentile(bar[:, 1], 5) + np.percentile(bar[:, 1], 95)) * .5
        return point

    def advance(self, stage, target):
        self.stage = stage
        self.age = 0
        self.target = target.copy()

    def act(self, obs):
        self.t += 1
        self.age += 1
        ee = np.asarray(obs['eef_pos']).reshape(-1)[:3]
        a = np.zeros(self.dim)
        q = np.asarray(obs['eef_quat']).reshape(-1)[:4]
        rotation = Rotation.from_quat(q[[1, 2, 3, 0]])
        if self.orientation is None:
            self.orientation = rotation
        a[self.arm+3:self.arm+6] = np.clip((self.orientation * rotation.inv()).as_rotvec() * 5, -1, 1)
        a[self.grip] = 1 if self.stage in ('look', 'approach', 'descend') else -1
        if self.stage == 'look':
            red = self.cloud(obs, 'red')
            blue = self.cloud(obs, 'blue')
            if len(red) < 15 or len(blue) < 5:
                return a
            self.cube = np.median(blue, axis=0)
            # The long shaft runs away from the base. Grip its near end.
            xmin = np.percentile(red[:, 0], 2)
            shaft = red[(red[:, 0] > xmin + .025) & (red[:, 0] < xmin + .085)]
            if len(shaft) < 5:
                shaft = red
            self.handle = np.median(shaft, axis=0)
            far = red[red[:, 0] > np.percentile(red[:, 0], 85)]
            self.hook = self.hook_point(red)
            self.height = np.median(red[:, 2])
            self.advance('approach', self.handle + np.array([0, 0, .13]))
        if self.stage in ('place', 'lower'):
            red = self.cloud(obs, 'red')
            blue = self.cloud(obs, 'blue')
            if len(blue) > 5:
                self.cube = np.median(blue, axis=0)
            if len(red) > 15:
                hook = self.hook_point(red)
                delta = self.cube - hook
                delta[0] += .035
                delta[2] = 0 if self.stage == 'place' else self.height - hook[2]
                self.target = ee + delta
        err = self.target - ee
        reached = np.linalg.norm(err) < .018
        if self.stage == 'approach' and (reached or self.age > 18):
            self.advance('descend', self.handle + np.array([0, 0, .005]))
        elif self.stage == 'descend' and (reached or self.age > 15):
            self.advance('grasp', self.target)
        elif self.stage == 'grasp' and self.age > 5:
            self.advance('lift', ee + np.array([0, 0, .07]))
        elif self.stage == 'lift' and (reached or self.age > 10):
            # Translate the distal crossbar beyond the cube, keeping the shaft beside it.
            shift = self.cube - self.hook
            shift[0] += .035
            shift[1] += 0
            shift[2] = 0
            self.advance('place', ee + shift)
        elif self.stage == 'place' and (reached or self.age > 23):
            goal = self.target.copy()
            goal[2] = self.height + .008
            self.advance('lower', goal)
        elif self.stage == 'lower' and (reached or self.age > 15):
            goal = self.target.copy()
            goal[0] -= .32
            self.advance('pull', goal)
        elif self.stage == 'pull' and reached:
            blue = self.cloud(obs, 'blue')
            if len(blue):
                self.cube = np.median(blue, axis=0)
            if np.linalg.norm(self.cube[:2]) > .58:
                self.target[0] -= .05
        a[self.arm:self.arm+3] = np.clip((self.target-ee)*18, -1, 1)
        return a

    def log(self):
        result = {'stage': self.stage}
        if self.handle is not None:
            result.update({'handle_x': float(self.handle[0]), 'handle_y': float(self.handle[1]), 'height': float(self.height), 'cube_x': float(self.cube[0]), 'cube_y': float(self.cube[1])})
        return result


def make_planner(spec):
    return Planner(spec)
