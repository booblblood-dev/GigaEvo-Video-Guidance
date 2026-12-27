import numpy as np
from scipy import ndimage
from scipy.spatial.transform import Rotation


class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.dim = spec['action_dim']
        self.arm = spec['action_layout']['arm'][0]
        self.grip = next((v[0] for k, v in spec['action_layout'].items() if 'gripper' in k), self.dim - 1)

    def reset(self, info):
        self.stage = 'detect'
        self.age = 0
        self.target = None
        self.peg = None
        self.axis = None
        self.rot = None
        self.tick = 0
        self.debug = ''

    def cloud(self, obs, name):
        cam = self.spec['cameras'][name]
        dep = np.asarray(obs[name + '_depth']).squeeze()
        v, u = np.indices(dep.shape)
        xyz = np.stack(((u-cam['cx'])*dep/cam['fx'], (v-cam['cy'])*dep/cam['fy'], dep), axis=-1)
        ext = obs[cam['extrinsic_key']]
        return xyz @ ext[:3,:3].T + ext[:3,3], dep

    def detect(self, obs):
        name = 'base_camera' if 'base_camera' in self.spec['cameras'] else next(iter(self.spec['cameras']))
        p, d = self.cloud(obs, name)
        rgb = np.asarray(obs[name+'_image'])[:,:,:3].astype(float)
        r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
        mask = (r > 100) & (r > 1.65*g) & (g > 40) & (b > .68*g) & (b < .65*r) & (d > 0)
        labels, count = ndimage.label(mask)
        self.debug = {'cam':name, 'count':int(mask.sum()), 'range':str(np.percentile(p[d>0], [5,50,95],axis=0))}
        candidates = []
        for i in range(1,count+1):
            pts = p[labels == i]
            if len(pts) >= 3:
                c = np.median(pts,axis=0)
                if np.max(np.ptp(pts,axis=0)) < .22:
                    candidates.append((len(pts),pts))
        if not candidates:
            return False
        # Restrict components in metric space before labeling. The white peg
        # is blue tinted; global neutral components can join the background.
        whites = (b > .92*r) & (g > .96*r) & (g > 75) & (d > 0)
        pairs = []
        self.debug['candidates'] = str([(n, np.median(v,axis=0).tolist(), np.ptp(v,axis=0).tolist()) for n,v in candidates])
        for size, red in candidates:
            c = np.median(red,axis=0)
            near = whites & (np.linalg.norm(p-c,axis=2)<.15) & (np.abs(p[:,:,2]-c[2])<.045)
            self.debug['near'] = int(near.sum())
            self.debug['nearest_white'] = float(np.min(np.linalg.norm(p[whites]-c,axis=1))) if np.any(whites) else -1
            white_labels, white_count = ndimage.label(near)
            for j in range(1, white_count+1):
                w = p[white_labels == j]
                if len(w) < 4:
                    continue
                wc = np.median(w,axis=0)
                distance = np.linalg.norm(c-wc)
                if .02 < distance < .14 and np.max(np.ptp(w,axis=0)) < .14:
                    pairs.append((size,c,wc))
        self.debug['pairs'] = len(pairs)
        if not pairs:
            # The trailing half can lie outside the wrist camera view. Use
            # the visible orange prism axis and its image-border truncation.
            for size, red in candidates:
                c = np.median(red,axis=0)
                flat = red[:,:2] - np.mean(red[:,:2],axis=0)
                values, vectors = np.linalg.eigh(flat.T @ flat)
                direction = np.array([vectors[0,-1],vectors[1,-1],0.])
                extent = np.percentile(flat @ direction[:2], [5,95])
                length = extent[1]-extent[0]
                if length < .025 or values[-1] < 2*values[0]:
                    continue
                component = mask & (np.linalg.norm(p-c,axis=2)<.10)
                rows, cols = np.nonzero(component)
                if len(rows)<4:
                    continue
                # Correlate metric axis with image direction. The unseen
                # continuation points toward the nearest image boundary.
                coordinates = p[component] @ direction
                pixel_axis = np.array([np.sum((cols-cols.mean())*(coordinates-coordinates.mean())), np.sum((rows-rows.mean())*(coordinates-coordinates.mean()))])
                outward = np.array([cols.mean()-d.shape[1]/2, rows.mean()-d.shape[0]/2])
                if np.dot(pixel_axis,outward)<0:
                    direction = -direction
                wc = c + direction*length
                pairs.append((size,c,wc))
            if not pairs:
                return False
        size,c,wc = max(pairs,key=lambda x:x[0])
        axis = c-wc
        axis[2]=0
        axis /= max(np.linalg.norm(axis),1e-6)
        self.peg = wc.copy()
        self.axis = axis
        self.red = c
        # Fingers close across the peg; the tool points down.
        z = np.array([0.,0.,-1.])
        y = np.cross(z,axis)
        self.rot = Rotation.from_matrix(np.column_stack((axis,y,z)))
        self.target = wc + np.array([0.,0.,.09])
        return True

    def transition(self, stage):
        self.stage = stage
        self.age = 0

    def act(self, obs):
        self.tick += 1
        self.age += 1
        a = np.zeros(self.dim)
        a[self.grip] = 1.
        pos = np.asarray(obs['eef_pos']).reshape(3)
        q = np.asarray(obs['eef_quat']).reshape(4)
        current = Rotation.from_quat(q[[1,2,3,0]])
        if self.stage == 'detect':
            if not self.detect(obs):
                return a
            self.transition('approach')
        if self.stage == 'approach':
            if np.linalg.norm(pos-self.target)<.015 and self.age>3:
                self.target = self.peg.copy()
                self.target[2] -= .004
                self.transition('descend')
        elif self.stage == 'descend':
            if np.linalg.norm(pos-self.target)<.009 or self.age>20:
                self.transition('grasp')
        elif self.stage == 'grasp':
            a[self.grip] = -1.
            if self.age>5:
                self.target = pos + np.array([0.,0.,.10])
                self.transition('lift')
        elif self.stage == 'lift':
            a[self.grip] = -1.
            if np.linalg.norm(pos-self.target)<.015 or self.age>15:
                self.transition('verify')
        elif self.stage == 'verify':
            a[self.grip] = -1.
            fingers = np.asarray(obs['joint_pos']).reshape(-1)[-2:]
            if np.sum(fingers)<.008:
                self.transition('detect')
                self.target = pos.copy()
            else:
                self.transition('transport')
        elif self.stage == 'transport':
            a[self.grip] = -1.
        err = self.target-pos
        a[self.arm:self.arm+3] = np.clip(err/.06,-1,1)
        if self.rot is not None and self.grip-self.arm >= 6:
            rv = (self.rot * current.inv()).as_rotvec()
            a[self.arm+3:self.arm+6] = np.clip(rv/.15,-1,1)
        return a

    def log(self):
        return {'stage':self.stage, 'age':self.age, 'peg':str(self.peg), 'debug':str(self.debug)}


def make_planner(spec):
    return Planner(spec)
