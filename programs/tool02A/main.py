import numpy as np
from scipy.spatial.transform import Rotation

class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.name = next(iter(spec['cameras']))
        self.cam = spec['cameras'][self.name]
        self.dim = spec['action_dim']
        self.arm = spec['action_layout']['arm']
        self.grip = next((v[0] for k,v in spec['action_layout'].items() if 'gripper' in k), self.dim-1)

    def reset(self, info):
        self.stage = 'look'
        self.age = 0
        self.target = None
        self.tool = None
        self.cube = None
        self.offset = None
        self.rotation = None
        self.steps = 0
        self.pull_start = None

    def align(self, red, pos, height):
        if len(red)>15 and self.cube is not None:
            distal = red[red[:,0] > np.percentile(red[:,0],97)-0.025]
            hook = np.median(distal,axis=0)
            goal = pos.copy()
            goal[:2] += self.cube[:2]-hook[:2]
            goal[0] += 0.045
            goal[2] = pos[2] + height - hook[2]
            self.target = goal

    def cloud(self, obs, mask):
        d = obs[self.name+'_depth']
        v,u = np.nonzero(mask & (d>0))
        z = d[v,u]
        p = np.stack(((u-self.cam['cx'])*z/self.cam['fx'], (v-self.cam['cy'])*z/self.cam['fy'], z, np.ones_like(z)))
        return (obs[self.cam['extrinsic_key']] @ p)[:3].T

    def sense(self, obs):
        rgb = obs[self.name+'_image'].astype(float)
        r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
        red = self.cloud(obs,(r>65)&(r>g*1.8)&(r>b*1.8))
        blue = self.cloud(obs,(b>60)&(b>r*1.6)&(b>g*1.15))
        return red,blue

    def next(self, stage, target):
        self.stage = stage
        self.age = 0
        self.target = target.copy()

    def act(self, obs):
        a = np.zeros(self.dim)
        a[self.grip] = 1 if self.stage in ('look','above','down') else -1
        pos = np.asarray(obs['eef_pos']).reshape(-1)[:3]
        self.steps += 1
        red,blue = self.sense(obs)
        if len(blue)>5:
            self.cube = np.median(blue,axis=0)
        if self.stage == 'look' and len(red)>10 and self.cube is not None:
            # Grasp the proximal straight shaft, away from the hook.
            xy = red[:,:2]
            center = np.median(xy,axis=0)
            values, vectors = np.linalg.eigh(np.cov(xy.T))
            axis = vectors[:,-1]
            if axis[0]<0:
                axis = -axis
            along = (xy-center) @ axis
            low,high = np.percentile(along,[3,97])
            near = xy[along<low+0.055]
            far = xy[along>high-0.045]
            # Select the end nearest the robot as the handle.
            if np.linalg.norm(np.mean(near,axis=0))>np.linalg.norm(np.mean(far,axis=0)):
                axis = -axis
                along = -along
                low,high = -high,-low
                near = xy[along<low+0.055]
                far = xy[along>high-0.045]
            self.tool = np.r_[np.median(near,axis=0),np.percentile(red[:,2],90)]
            self.hook = np.r_[np.median(far,axis=0),self.tool[2]]
            self.offset = self.hook-self.tool
            xaxis = np.r_[axis,0.0]
            zaxis = np.array([0.0,0.0,-1.0])
            yaxis = np.cross(zaxis,xaxis)
            self.rotation = Rotation.from_matrix(np.stack([xaxis,yaxis,zaxis],axis=1))
            self.next('above',self.tool+np.array([0,0,0.12]))
        if self.target is None:
            return a
        if self.stage == 'place':
            self.align(red,pos,self.tool[2]+0.09)
        elif self.stage == 'lower':
            self.align(red,pos,self.tool[2]+0.005)
        err = self.target-pos
        reached = np.linalg.norm(err)<0.012
        if self.stage=='above' and (reached or self.age>18):
            self.next('down',self.tool+np.array([0,0,-0.018]))
        elif self.stage=='down' and (reached or self.age>14):
            self.next('grasp',self.target)
        elif self.stage=='grasp' and self.age>=5:
            self.next('lift',pos+np.array([0,0,0.10]))
        elif self.stage=='lift' and (reached or self.age>10):
            if len(red)>10:
                distal = red[red[:,0]>np.percentile(red[:,0],95)-0.035]
                hook_now = np.median(distal,axis=0)
                self.offset = hook_now-pos
            goal = self.cube-self.offset
            goal[0] += 0.045
            goal[2] = self.tool[2]+0.15
            self.next('place',goal)
        elif self.stage=='place' and (reached or self.age>18):
            goal = self.target.copy()
            goal[2] = self.tool[2]-0.008
            self.next('lower',goal)
        elif self.stage=='lower' and (reached or self.age>10):
            goal = self.target.copy()
            goal[0] -= 0.36
            self.pull_start = self.cube.copy()
            self.next('pull',goal)
        elif self.stage=='pull' and self.age>12 and self.steps<78 and self.cube is not None and np.linalg.norm(self.cube[:2]-self.pull_start[:2])<0.035:
            self.next('lift',pos+np.array([0,0,0.15]))
        elif self.stage=='pull' and reached and self.cube is not None:
            if np.linalg.norm(self.cube[:2])>0.57:
                self.target[0] -= 0.08
        err = self.target-pos
        a[self.arm[0]:self.arm[0]+3] = np.clip(err*18,-1,1)
        self.age += 1
        return a

    def log(self):
        return {'stage':self.stage, 'target':str(self.target), 'tool':str(self.tool), 'cube':str(self.cube)}

def make_planner(spec):
    return Planner(spec)
