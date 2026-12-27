import numpy as np
from scipy.spatial.transform import Rotation

class Planner:
    def __init__(self, spec):
        self.dim = spec['action_dim']
        self.name = next(iter(spec['cameras']))
        self.cam = spec['cameras'][self.name]
        self.arm = spec['action_layout']['arm'][0]
        self.grip = spec['action_layout']['gripper'][0]
    def reset(self, info):
        self.stage = 'observe'
        self.age = 0
        self.goal = None
        self.rot = None
        self.cube = None
        self.error = 0.
    def cloud(self, obs, color):
        rgb = obs[self.name+'_image'].astype(float)
        d = obs[self.name+'_depth']
        if color == 'red':
            mask = (rgb[:,:,0] > 65) & (rgb[:,:,0] > 1.8*rgb[:,:,1]) & (rgb[:,:,0] > 1.8*rgb[:,:,2])
        else:
            mask = (rgb[:,:,2] > 65) & (rgb[:,:,2] > 1.5*rgb[:,:,0]) & (rgb[:,:,2] > 1.2*rgb[:,:,1])
        v,u = np.nonzero(mask & (d > 0))
        z = d[v,u]
        p = np.stack([(u-self.cam['cx'])*z/self.cam['fx'],(v-self.cam['cy'])*z/self.cam['fy'],z,np.ones_like(z)])
        return (obs[self.cam['extrinsic_key']] @ p)[:3].T
    def advance(self, stage, goal):
        self.stage = stage
        self.age = 0
        self.goal = goal.copy()
    def act(self, obs):
        a = np.zeros(self.dim)
        a[self.grip] = 1 if self.stage in ('observe','above','descend') else -1
        pos = np.asarray(obs['eef_pos']).reshape(-1)[:3]
        q = np.asarray(obs['eef_quat']).reshape(-1)
        rotation = Rotation.from_quat(q[[1,2,3,0]])
        blue = self.cloud(obs,'blue')
        if len(blue)>2:
            self.cube = np.median(blue,axis=0)
        if self.stage == 'observe':
            red = self.cloud(obs,'red')
            if len(red)<6 or self.cube is None:
                return a
            xy = red[:,:2]
            center = xy.mean(axis=0)
            best = None
            for angle in np.linspace(0, np.pi/2, 91):
                axes = np.array([[np.cos(angle), -np.sin(angle)],
                                 [np.sin(angle), np.cos(angle)]])
                projected = xy @ axes
                span = np.percentile(projected,99,axis=0)-np.percentile(projected,1,axis=0)
                area = np.prod(span)
                if best is None or area < best[0]:
                    best = (area, axes[:,int(np.argmax(span))])
            direction = best[1]
            if direction[0]<0: direction = -direction
            lateral = np.array([-direction[1],direction[0]])
            t = xy @ direction
            # The proximal portion of the long bar is clear of the hook.
            near = xy[(t > np.min(t)+0.045) & (t < np.min(t)+0.10)]
            if len(near)<3:
                near = xy[t < np.min(t)+0.10]
            gripxy = np.mean(near,axis=0)
            self.height = float(np.percentile(red[:,2],80))
            self.grasp = np.r_[gripxy,self.height+0.006]
            far = xy[t > np.max(t)-0.045]
            self.hook = np.mean(far,axis=0)
            self.offset = self.hook-gripxy
            # Keep the observed downward wrist attitude and align only its yaw.
            mat = rotation.as_matrix()
            heading = np.arctan2(mat[1,0],mat[0,0])
            desired = np.arctan2(direction[1],direction[0]) + np.pi/2
            yaw = (desired-heading+np.pi/2)%np.pi-np.pi/2
            self.rot = Rotation.from_rotvec(np.array([0.,0.,yaw])) * rotation
            self.advance('above',self.grasp+np.array([0.,0.,0.13]))
        self.age += 1
        err = self.goal-pos
        rerr = (self.rot * rotation.inv()).as_rotvec()
        self.error = float(np.linalg.norm(err))
        if self.stage == 'above' and (self.error<0.025 and np.linalg.norm(rerr)<0.15 or self.age>22):
            self.advance('descend',self.grasp)
        elif self.stage == 'descend' and (self.error<0.012 or self.age>16):
            self.advance('close',self.goal)
        elif self.stage == 'close' and self.age>=7:
            self.advance('lift',pos+np.array([0.,0.,0.13]))
        elif self.stage == 'lift' and (self.error<0.025 or self.age>10):
            red = self.cloud(obs,'red')
            if len(red)>6 and np.percentile(red[:,2],80)<self.height+0.035:
                self.advance('observe',pos)
                return a
            target = self.cube.copy()
            target[:2] -= self.offset
            target[0] += 0.055
            target[2] = self.grasp[2]+0.13
            self.advance('carry',target)
        elif self.stage == 'carry' and (self.error<0.03 or self.age>16):
            target = self.goal.copy()
            target[2] = self.grasp[2]+0.005
            self.advance('lower',target)
        elif self.stage == 'lower' and (self.error<0.02 or self.age>10):
            target = self.goal.copy()
            target[0] -= 0.32
            self.advance('pull',target)
        elif self.stage == 'pull' and self.age>18 and self.cube is not None:
            if np.linalg.norm(self.cube[:2]) >= 0.6:
                self.goal[0] = max(0.22,self.goal[0]-0.01)
        err = self.goal-pos
        a[self.arm:self.arm+3] = np.clip(err*12,-1,1)
        a[self.arm+3:self.arm+6] = np.clip(rerr*4,-1,1)
        return a
    def log(self):
        return {'stage':self.stage,'error':self.error,'age':self.age}

def make_planner(spec):
    return Planner(spec)
