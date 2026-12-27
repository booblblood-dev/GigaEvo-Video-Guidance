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
        self.hole = None
        self.inward = None
        self.tip_local = None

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
                lateral = pts @ np.array([-axis[1], axis[0], 0.])
                thickness = np.percentile(lateral, 98)-np.percentile(lateral, 2)
                center[2] = np.percentile(pts[:, 2], 95)-thickness*.5
                score = len(pts)
                if best is None or score > best[0]:
                    best = (score, wc, axis, center)
        return best

    def find_hole(self, obs):
        best = None
        for name, cam in self.spec['cameras'].items():
            p, im, valid = self.cloud(obs, name, cam)
            r, g, b = im[..., 0], im[..., 1], im[..., 2]
            color = valid & (r > 70) & (g > 65) & (r > g*1.05) & (r < g*1.65) & (g > b*1.25)
            masks = [color & (r > threshold) for threshold in range(70, 231, 10)]
            # Separate the front face from the visible walls inside the bore
            # using depth, even when their colors coincide.
            dv = np.gradient(p, axis=0)
            du = np.gradient(p, axis=1)
            normals = np.cross(du, dv)
            normals /= np.maximum(np.linalg.norm(normals, axis=-1, keepdims=True), 1e-9)
            vertical = color & (np.abs(normals[..., 2]) < .15)
            angles = np.mod(np.arctan2(normals[..., 1], normals[..., 0]), np.pi)
            bins = np.floor(angles / np.pi * 36).astype(int)
            for index in range(36):
                selected = vertical & (bins == index)
                if np.sum(selected) < 40:
                    continue
                n = np.median(normals[selected], axis=0)
                n[2] = 0
                n /= max(np.linalg.norm(n), 1e-9)
                distances = p @ n
                values, counts = np.unique(np.round(distances[selected]/.004), return_counts=True)
                for peak in np.argsort(counts)[-2:]:
                    offset = np.median(distances[selected & (np.abs(distances-values[peak]*.004)<.004)])
                    masks.append(color & (np.abs(distances-offset)<.002))
            for yellow in masks:
                labels, count = ndimage.label(yellow)
                for k in range(1, count+1):
                    face = labels == k
                    if np.sum(face) < 70:
                        continue
                    filled = ndimage.binary_fill_holes(face)
                    holes, nh = ndimage.label(filled & ~face)
                    for j in range(1, nh+1):
                        pixels = holes == j
                        if np.sum(pixels) < 3:
                            continue
                        ring = ndimage.binary_dilation(pixels, iterations=4) & face
                        points = p[ring]
                        if len(points) < 8:
                            continue
                        center = np.median(points, axis=0)
                        _, _, vh = np.linalg.svd(points-center, full_matrices=False)
                        normal = vh[-1]
                        if np.sqrt(np.mean(((points-center) @ normal)**2)) > .002:
                            continue
                        if abs(normal[2]) > .3:
                            continue
                        normal[2] = 0
                        normal /= np.linalg.norm(normal)
                        boxcenter = np.mean(p[face], axis=0)
                        if np.dot(normal, center-obs[cam['extrinsic_key']][:3,3]) < 0:
                            normal = -normal
                        vv, uu = np.mean(np.argwhere(pixels), axis=0)
                        ray = np.array([(uu-cam['cx'])/cam['fx'], (vv-cam['cy'])/cam['fy'], 1.])
                        ex = obs[cam['extrinsic_key']]
                        ray = ex[:3,:3] @ ray
                        origin = ex[:3,3]
                        denom = np.dot(ray, normal)
                        if abs(denom) < .1:
                            continue
                        hole = origin + ray*np.dot(center-origin, normal)/denom
                        score = np.sum(pixels)
                        if best is None or score > best[0]:
                            best = (score, hole, normal)
        return best

    def insertion_target(self, distance):
        self.target = self.hole + self.inward*distance - self.rot.apply(self.tip_local)

    def change(self, stage):
        self.stage = stage
        self.age = 0

    def act(self, obs):
        self.t += 1
        if self.stage in ('survey', 'detect', 'verify'):
            opening = self.find_hole(obs)
            if opening is not None:
                _, self.hole, self.inward = opening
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
            # Identify the rotation mapping while moving to the clear survey
            # pose, before precision alignment depends on its inverse.
            probe = np.zeros(3)
            if self.age <= 12:
                probe[(self.age-1)//4] = .5
            s, e = self.arm
            if e-s >= 6:
                a[s+3:s+6] = probe
            self.previous_command = probe.copy()
            if self.age >= 13 and (np.linalg.norm(self.target-pos)<.02 or self.age>14):
                self.change('detect')
            return a
        if self.stage == 'detect':
            found = self.detect(obs)
            if found is None:
                return a
            _, self.grasp, self.axis, red = found
            self.grasp[2] -= .006
            self.tip = red + self.axis * .5 * np.linalg.norm(red-self.grasp)
            self.tip[2] = red[2]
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
                self.tip_local = current.inv().apply(self.tip-pos)
                self.target = pos + np.array([0.,0.,.12])
                self.change('lift')
        elif self.stage == 'lift':
            if np.linalg.norm(pos-self.target)<.015:
                self.change('verify')
        elif self.stage == 'verify':
            found = self.detect(obs)
            if found is not None and found[1][2] < self.grasp[2]+.035 and self.age > 4:
                self.change('detect')
            elif self.hole is not None and self.age >= 2:
                x = self.inward.copy() * (1 if self.tip_local[0] > 0 else -1)
                z = np.array([0., 0., -1.])
                y = np.cross(z, x)
                self.rot = Rotation.from_matrix(np.stack((x,y,z), axis=1))
                self.insertion_target(-.07)
                self.change('align')
        elif self.stage == 'align':
            if np.linalg.norm(pos-self.target) < .012 and (self.rot*current.inv()).magnitude() < .12:
                self.insertion_target(-.01)
                self.change('approach')
        elif self.stage == 'approach':
            if np.linalg.norm(pos-self.target) < .008 or self.age > 12:
                self.insertion_target(.045)
                self.change('insert')
        elif self.stage == 'insert':
            # Continue correcting the held tip through the remaining horizon.
            if self.age > 10:
                self.insertion_target(.055)
        err = self.target-pos
        s,e = self.arm
        a[s:s+3] = np.clip(err/.1, -1, 1)
        if e-s >= 6:
            error = (self.rot*current.inv()).as_rotvec()
            response = self.rotation_response
            command = response.T @ np.linalg.solve(response@response.T + np.eye(3)*.0001, error)
            command *= min(1., .8/(np.linalg.norm(command)+1e-8))
            command = np.clip(command, -1., 1.)
            a[s+3:s+6] = command
            self.previous_command = command.copy()
        return a

    def log(self):
        return {'stage': self.stage, 'age': self.age, 'target': str(self.target), 'pos': str(self.last_pos), 'q': str(self.last_q), 'hole': str(self.hole), 'inward': str(self.inward), 'tip_local': str(self.tip_local)}


def make_planner(spec):
    return Planner(spec)
