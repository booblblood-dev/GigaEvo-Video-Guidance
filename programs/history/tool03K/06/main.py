import numpy as np
from scipy.spatial.transform import Rotation

class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.name = next(iter(spec['cameras']))
        self.cam = spec['cameras'][self.name]
        self.dim = spec['action_dim']
        self.layout = spec['action_layout']
    def reset(self, info):
        self.stage = 'look'
        self.t = 0
        self.age = 0
        self.target = None
        self.diag = ''
        self.target_error = 0.0
    def cloud(self, obs, color):
        rgb = obs[self.name+'_image'].astype(float)
        d = obs[self.name+'_depth']
        if color == 'red':
            mask = (rgb[:,:,0]>80)&(rgb[:,:,0]>rgb[:,:,1]*1.8)&(rgb[:,:,0]>rgb[:,:,2]*1.8)
        else:
            mask = (rgb[:,:,2]>65)&(rgb[:,:,2]>rgb[:,:,0]*1.6)&(rgb[:,:,2]>rgb[:,:,1]*1.2)
        v,u = np.nonzero(mask & (d>0))
        z=d[v,u]
        c=self.cam
        p=np.stack([(u-c['cx'])*z/c['fx'],(v-c['cy'])*z/c['fy'],z,np.ones_like(z)])
        return (obs[c['extrinsic_key']]@p)[:3].T
    def perceive(self, obs):
        p=self.cloud(obs,'red'); b=self.cloud(obs,'blue')
        if len(p)<15 or len(b)<5: return False
        self.cube=np.median(b,axis=0)
        xy=p[:,:2]
        best=None
        for theta in np.linspace(-np.pi/2,np.pi/2,181):
            u=np.array([np.cos(theta),np.sin(theta)]); v=np.array([-u[1],u[0]])
            q=xy@np.stack([u,v],axis=1)
            lo=np.percentile(q,1,axis=0); hi=np.percentile(q,99,axis=0)
            size=hi-lo
            score=np.prod(size)
            if size[0]>size[1] and (best is None or score<best[0]): best=(score,u,v,q,lo,hi)
        _,u,v,q,lo,hi=best
        if np.dot(u,self.cube[:2]-xy.mean(axis=0))<0:
            u=-u; v=-v
            q=xy@np.stack([u,v],axis=1);lo=np.percentile(q,1,axis=0);hi=np.percentile(q,99,axis=0)
        near=q[q[:,0]<lo[0]+0.10]
        stem=np.median(near[:,1])
        # Short handles need more exposed length to reach behind the cube.
        grasp_offset=0.025 if hi[0]-lo[0]<0.155 else 0.065
        self.grasp=np.r_[u*(lo[0]+grasp_offset)+v*stem,np.percentile(p[:,2],90)-0.012]
        far=q[q[:,0]>hi[0]-0.045]
        self.hookside=1 if np.mean(far[:,1])-stem>0 else -1
        self.length=hi[0]-(lo[0]+grasp_offset)
        self.width=hi[1]-lo[1]
        self.u=u; self.v=v
        self.z=self.grasp[2]
        self.yaw=np.arctan2(u[1],u[0])
        self.diag=str({'grasp':self.grasp.tolist(),'cube':self.cube.tolist(),'length':float(self.length),'width':float(self.width),'u':u.tolist()})
        return True
    def change(self, stage):
        self.stage=stage; self.age=0
    def act(self, obs):
        self.t+=1;self.age+=1
        pos=np.asarray(obs['eef_pos']).reshape(3)
        a=np.zeros(self.dim)
        grip=1
        if self.stage=='look':
            if not self.perceive(obs): return a
            quat=np.asarray(obs['eef_quat']).reshape(4)
            self.initial=Rotation.from_quat(np.r_[quat[1:],quat[0]]).as_matrix()
            self.initial_yaw=np.arctan2(self.initial[1,0],self.initial[0,0])
            self.change('above')
        if self.stage=='above':
            self.target=self.grasp+np.array([0,0,0.12])
            if np.linalg.norm(pos-self.target)<0.025: self.change('descend')
        if self.stage=='descend':
            self.target=self.grasp.copy()
            if np.linalg.norm(pos-self.target)<0.012 or self.age>18:self.change('close')
        if self.stage=='close':
            grip=-1
            if self.age>6:self.change('lift')
        if self.stage=='lift':
            grip=-1;self.target=self.grasp+np.array([0,0,0.14])
            if np.linalg.norm(pos-self.target)<0.025 or self.age>12:
                self.change('place_above')
                self.yaw=0.0
                self.target_place=self.cube.copy()
                self.target_place[0]-=self.length-0.085
                self.target_place[1]-=self.hookside*0.055
                self.target_place[2]=self.z
        if self.stage=='place_above':
            grip=-1;self.target=self.target_place+np.array([0,0,0.14])
            if np.linalg.norm(pos-self.target)<0.03 or self.age>18:self.change('lower')
        if self.stage=='lower':
            grip=-1;self.target=self.target_place.copy()
            if np.linalg.norm(pos-self.target)<0.018 or self.age>12:self.change('pull')
        if self.stage=='pull':
            grip=-1;self.target=self.target_place.copy();self.target[0]-=min(0.40,0.012*self.age)
            b=self.cloud(obs,'blue')
            if len(b)>5:self.cube=np.median(b,axis=0)
        err=self.target-pos
        self.target_error=float(np.linalg.norm(err))
        a[:3]=np.clip(err/0.1,-1,1)
        # Panda TCP: downward approach, jaws across the handle.
        mat=Rotation.from_euler('z',self.yaw-self.initial_yaw).as_matrix()@self.initial
        quat=np.asarray(obs['eef_quat']).reshape(4)
        current=Rotation.from_quat(np.r_[quat[1:],quat[0]])
        rot=(Rotation.from_matrix(mat)*current.inv()).as_rotvec()
        if self.dim>=7:a[3:6]=0
        a[-1]=grip
        return a
    def log(self):
        return {'stage':self.stage,'age':self.age,'geometry':self.diag,
                'target_error_m':self.target_error}

def make_planner(spec):
    return Planner(spec)
