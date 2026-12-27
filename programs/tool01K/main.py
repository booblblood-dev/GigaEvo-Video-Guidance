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
        self.attempt = 0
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
    def acquire(self, red):
        self.height = float(np.percentile(red[:,2],85))
        xy = red[red[:,2] > self.height-0.012,:2]
        if len(xy)<8:
            xy = red[:,:2]
        best = None
        for theta in np.linspace(-np.pi/2,np.pi/2,181):
            d = np.array([np.cos(theta),np.sin(theta)])
            l = np.array([-d[1],d[0]])
            uv = np.stack([xy@d,xy@l],axis=1)
            lo,hi = np.percentile(uv,[1,99],axis=0)
            area = np.prod(hi-lo)
            if best is None or area<best[0]:
                best = (area,d,l,lo,hi)
        _,d,l,lo,hi = best
        if hi[1]-lo[1]>hi[0]-lo[0]:
            d,l = l,-d
        if d[0]<0:
            d,l = -d,-l
        t = xy@d
        near = xy[(t>np.min(t)+0.035)&(t<np.min(t)+0.075)]
        if len(near)<3:
            near = xy[t<np.min(t)+0.075]
        gripxy = np.median(near,axis=0)
        far = xy[t>np.max(t)-0.025]
        self.offset = np.median(far,axis=0)-gripxy
        self.grasp = np.r_[gripxy,self.height-0.018]
        self.rot = Rotation.from_matrix(np.array([[d[0],l[0],0],[d[1],l[1],0],[0,0,1]]) @ np.diag([1,-1,-1]))
        self.advance('above',self.grasp+np.array([0.,0.,0.10]))
    def act(self, obs):
        a = np.zeros(self.dim)
        pos = np.asarray(obs['eef_pos']).reshape(-1)[:3]
        q = np.asarray(obs['eef_quat']).reshape(-1)
        rotation = Rotation.from_quat(q[[1,2,3,0]])
        blue = self.cloud(obs,'blue')
        red = self.cloud(obs,'red')
        if len(blue)>2:
            self.cube = np.median(blue,axis=0)
        if self.stage == 'observe':
            a[self.grip] = 1
            if len(red)<8 or self.cube is None:
                return a
            self.acquire(red)
        self.age += 1
        self.error = float(np.linalg.norm(self.goal-pos))
        rerr = (rotation.inv()*self.rot).as_rotvec()
        if self.stage == 'above' and self.error<0.018 and np.linalg.norm(rerr)<0.12:
            self.advance('descend',self.grasp)
        elif self.stage == 'descend' and self.error<0.008:
            self.advance('close',self.grasp)
        elif self.stage == 'close' and self.age>=8:
            self.advance('lift',pos+np.array([0.,0.,0.085]))
        elif self.stage == 'lift' and (self.error<0.018 or self.age>18):
            retained = len(red)>8 and np.percentile(red[:,2],75)>self.height+0.035
            if retained:
                target = self.cube.copy()
                target[:2] -= self.offset
                target[0] += 0.065
                target[2] = self.grasp[2]+0.055
                self.advance('carry',target)
            else:
                self.attempt += 1
                self.advance('retry',pos+np.array([0.,0.,0.04]))
        elif self.stage == 'retry' and self.age>4 and len(red)>8:
            self.acquire(red)
        elif self.stage == 'carry' and (self.error<0.025 or self.age>18):
            target = self.goal.copy()
            target[2] = self.grasp[2]-0.015
            self.advance('lower',target)
        elif self.stage == 'lower' and (self.error<0.015 or self.age>18):
            target = self.goal.copy()
            target[0] -= 0.30
            self.advance('pull',target)
        elif self.stage == 'pull' and self.age>15 and self.cube is not None:
            if np.linalg.norm(self.cube[:2])>=0.6:
                self.goal[0] = max(0.20,self.goal[0]-0.008)
        a[self.grip] = 1 if self.stage in ('observe','above','descend','retry') else -1
        err = self.goal-pos
        a[self.arm:self.arm+3] = np.clip(err*18,-1,1)
        a[self.arm+3:self.arm+6] = np.clip(rerr*3,-0.6,0.6)
        return a
    def log(self):
        return {'stage':self.stage,'error':self.error,'age':self.age,'attempt':self.attempt}

def make_planner(spec):
    return Planner(spec)
