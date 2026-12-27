import numpy as np
from scipy.spatial.transform import Rotation
from scipy import ndimage


class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.dim = spec['action_dim']
        self.arm = spec['action_layout']['arm']
        self.grip = next((v[0] for k, v in spec['action_layout'].items() if 'gripper' in k), self.dim - 1)

    def reset(self, info):
        self.stage = 'survey'
        self.t = 0
        self.age = 0
        self.target = None
        self.axis = None
        self.grasp = None
        self.rot = None
        self.rotation_response = np.eye(3) * .07
        self.previous_rotation = None
        self.previous_command = np.zeros(3)

    def cloud(self, obs, name, cam):
        d = np.asarray(obs[name + '_depth']).squeeze()
        im = np.asarray(obs[name + '_image'])[..., :3].astype(float)
        v, u = np.indices(d.shape)
        p = np.stack(((u-cam['cx'])*d/cam['fx'], (v-cam['cy'])*d/cam['fy'], d), -1)
        ex = obs[cam['extrinsic_key']]
        p = p @ ex[:3, :3].T + ex[:3, 3]
        return p, im, d > 0

    def detect(self, obs):
        best = None
        for name, cam in self.spec['cameras'].items():
            p, im, valid = self.cloud(obs, name, cam)
            r, g, b = im[..., 0], im[..., 1], im[..., 2]
            mask = valid & (r > 80) & (g < r*.65) & (b > g*.70) & (b < r*.8)
            lab, count = ndimage.label(mask)
            for i in range(1, count+1):
                pts = p[lab == i]
                if len(pts) < 8:
                    continue
                center = np.median(pts, axis=0)
                if np.max(np.ptp(pts, axis=0)) > .18:
                    continue
                white = valid & (np.min(im, axis=-1)>90) & (np.max(im, axis=-1)-np.min(im, axis=-1)<65)
                white &= np.linalg.norm(p-center, axis=-1) < .14
                wp = p[white]
                if len(wp) < 5:
                    continue
                # The white half must lie at approximately the same height as the red half.
                wp = wp[np.abs(wp[:, 2]-center[2]) < .02]
                if len(wp) < 5:
                    continue
                wc = np.median(wp, axis=0)
                axis = center-wc
                axis[2] = 0
                length = np.linalg.norm(axis)
                if length < .015:
                    continue
                axis /= length
                score = len(pts)
                if best is None or score > best[0]:
                    best = (score, wc, axis, center)
        return best

    def change(self, stage):
        self.stage = stage
        self.age = 0

    def act(self, obs):
        self.t += 1
        self.age += 1
        a = np.zeros(self.dim)
        a[self.grip] = 1 if self.stage in ('survey', 'detect', 'reach', 'descend') else -1
        pos = np.asarray(obs['eef_pos']).reshape(3)
        q = np.asarray(obs['eef_quat']).reshape(4)
        current = Rotation.from_quat(q[[1,2,3,0]])
        self.last_pos = pos.copy()
        self.last_q = q.copy()
        if self.previous_rotation is not None:
            observed = (current*self.previous_rotation.inv()).as_rotvec()
            cmd = self.previous_command
            if np.dot(cmd, cmd) > .02:
                residual = observed-self.rotation_response@cmd
                self.rotation_response += .6*np.outer(residual, cmd)/np.dot(cmd, cmd)
        self.previous_rotation = current
        if self.stage == 'survey':
            if self.target is None:
                self.target = pos + np.array([-.06, 0., .18])
            a[:3] = np.clip((self.target-pos)/.1, -1, 1)
            if np.linalg.norm(self.target-pos)<.02 or self.age>14:
                self.change('detect')
            return a
        if self.stage == 'detect':
            found = self.detect(obs)
            if found is None:
                return a
            _, self.grasp, self.axis, red = found
            self.grasp[2] -= .006
            x = self.axis.copy()
            if np.dot(x, current.as_matrix()[:, 0]) < 0:
                x = -x
            z = np.array([0., 0., -1.])
            y = np.cross(z, x)
            self.rot = Rotation.from_matrix(np.stack((x,y,z), axis=1))
            self.target = self.grasp + np.array([0.,0.,.09])
            self.change('reach')
        if self.stage == 'reach':
            if np.linalg.norm(pos-self.target) < .018 and (self.rot*current.inv()).magnitude()<.15:
                self.target = self.grasp.copy()
                self.change('descend')
        elif self.stage == 'descend':
            if np.linalg.norm(pos-self.target) < .009 or self.age > 22:
                self.change('close')
        elif self.stage == 'close':
            if self.age > 6:
                self.target = pos + np.array([0.,0.,.12])
                self.change('lift')
        elif self.stage == 'lift':
            if np.linalg.norm(pos-self.target)<.015:
                self.change('verify')
        elif self.stage == 'verify':
            # Keep looking for a peg left on the support and retry during the remaining horizon.
            found = self.detect(obs)
            if found is not None and found[1][2] < self.grasp[2]+.035 and self.age > 4:
                self.change('detect')
        err = self.target-pos
        s,e = self.arm
        a[s:s+3] = np.clip(err/.1, -1, 1)
        if e-s >= 6:
            error = (self.rot*current.inv()).as_rotvec()
            response = self.rotation_response
            command = response.T @ np.linalg.solve(response@response.T + np.eye(3)*.0001, error)
            command *= min(1., .8/(np.linalg.norm(command)+1e-8))
            a[s+3:s+6] = command
            self.previous_command = command.copy()
        return a

    def log(self):
        return {'stage': self.stage, 'age': self.age, 'target': str(self.target), 'pos': str(self.last_pos), 'q': str(self.last_q), 'notes': str(self.spec['notes'])}


def make_planner(spec):
    return Planner(spec)
