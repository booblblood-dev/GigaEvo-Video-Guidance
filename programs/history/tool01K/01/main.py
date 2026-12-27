import numpy as np
from scipy.spatial.transform import Rotation

class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.name = next(iter(spec['cameras']))
        self.cam = spec['cameras'][self.name]
        self.dim = spec['action_dim']
        self.arm = spec['action_layout']['arm']
        self.grip = next(v[0] for k,v in spec['action_layout'].items() if 'gripper' in k)

    def reset(self, info):
        self.stage = 'locate'
        self.age = 0
        self.t = 0
        self.target = None
        self.cube = None
        self.dist = 9.

    def cloud(self, obs, blue=False):
        rgb = obs[self.name+'_image'].astype(float)
        d = obs[self.name+'_depth']
        if blue:
            mask = (rgb[:,:,2]>70)&(rgb[:,:,2]>rgb[:,:,0]*1.6)&(rgb[:,:,2]>rgb[:,:,1]*1.2)
        else:
            mask = (rgb[:,:,0]>70)&(rgb[:,:,0]>rgb[:,:,1]*1.8)&(rgb[:,:,0]>rgb[:,:,2]*1.8)
        v,u = np.nonzero(mask & (d>0))
        z = d[v,u]
        p = np.stack(((u-self.cam['cx'])*z/self.cam['fx'], (v-self.cam['cy'])*z/self.cam['fy'],z,np.ones_like(z)))
        return (obs[self.cam['extrinsic_key']]@p)[:3].T

    def locate(self, obs):
        p = self.cloud(obs)
        b = self.cloud(obs,True)
        if len(p)<20 or len(b)<5:
            return False
        self.cube = np.median(b,axis=0)
        xy=p[:,:2]
        best=None
        for angle in np.linspace(0,np.pi,181):
            u=np.array([np.cos(angle),np.sin(angle)])
            v=np.array([-u[1],u[0]])
            q=xy@np.stack((u,v),axis=1)
            lo=np.percentile(q,1,axis=0); hi=np.percentile(q,99,axis=0)
            area=np.prod(hi-lo)
            if best is None or area<best[0]: best=(area,u,v,q,lo,hi)
        _,u,v,q,lo,hi=best
        if hi[1]-lo[1]>hi[0]-lo[0]:
            u,v=v,-u
            q=xy@np.stack((u,v),axis=1)
            lo=np.percentile(q,1,axis=0);hi=np.percentile(q,99,axis=0)
        # Hook end has a larger transverse extent than the handle end.
        mid=(lo[0]+hi[0])/2
        if np.ptp(q[q[:,0]<mid,1])>np.ptp(q[q[:,0]>mid,1]):
            u=-u;v=-v
            q=xy@np.stack((u,v),axis=1)
            lo=np.percentile(q,1,axis=0);hi=np.percentile(q,99,axis=0)
        handle=q[q[:,0]<lo[0]+(hi[0]-lo[0])*.45]
        sy=np.median(handle[:,1])
        gx=lo[0]+.055
        self.grasp=np.r_[u*gx+v*sy,np.percentile(p[:,2],90)-.015]
        hooky=hi[1]-.02 if sy<(lo[1]+hi[1])/2 else lo[1]+.02
        self.offset=np.array([hi[0]-.02-gx, hooky-sy])
        self.u=u
        z=np.array([0.,0.,-1.]);x=np.r_[u,0.];y=np.cross(z,x)
        self.rot=Rotation.from_matrix(np.stack((x,y,z),axis=1))
        self.target=self.grasp+np.array([0,0,.12])
        return True

    def switch(self, stage, target):
        self.stage=stage;self.age=0;self.target=target.copy()

    def act(self, obs):
        self.t+=1;self.age+=1
        self.current_quat=obs['eef_quat']
        a=np.zeros(self.dim)
        pos=np.asarray(obs['eef_pos']).reshape(-1)
        b=self.cloud(obs,True)
        if len(b)>5:
            self.cube=np.median(b,axis=0);self.dist=float(np.linalg.norm(self.cube[:2]))
        if self.stage=='locate':
            if not self.locate(obs): return a
            self.switch('above',self.target)
        quat=np.asarray(obs["eef_quat"]).reshape(-1)
        cur=Rotation.from_quat(np.r_[quat[1:],quat[0]])
        self.orient_error=float(np.linalg.norm((cur.inv()*self.rot).as_rotvec()))
        err=self.target-pos
        close=self.stage not in ('above','descend')
        if self.stage=='above' and np.linalg.norm(err)<.025 and self.orient_error<.12:
            self.switch('descend',self.grasp)
        elif self.stage=='descend' and (np.linalg.norm(err)<.012 or self.age>18):
            self.switch('grasp',self.grasp)
        elif self.stage=='grasp' and self.age>7:
            self.switch('lift',self.grasp+np.array([0,0,.12]))
        elif self.stage=='lift' and (np.linalg.norm(err)<.025 or self.age>14):
            # Keep shaft orientation: place the hook just beyond the cube.
            v=np.array([-self.u[1],self.u[0]])
            hook=self.u*self.offset[0]+v*self.offset[1]
            self.place=self.cube.copy();self.place[:2]+=self.u*.045-hook
            self.place[2]=self.grasp[2]+.01
            self.switch('carry',self.place+np.array([0,0,.12]))
        elif self.stage=='carry' and (np.linalg.norm(err)<.025 or self.age>22):
            self.switch('lower',self.place)
        elif self.stage=='lower' and (np.linalg.norm(err)<.018 or self.age>12):
            self.switch('pull',self.place-np.r_[self.u*.32,0])
        elif self.stage=='pull':
            if self.dist<.57:
                self.target=pos.copy()
            elif np.linalg.norm(err)<.03:
                self.target-=np.r_[self.u*.08,0]
        quat=np.asarray(obs["eef_quat"]).reshape(-1)
        cur=Rotation.from_quat(np.r_[quat[1:],quat[0]])
        self.orient_error=float(np.linalg.norm((cur.inv()*self.rot).as_rotvec()))
        err=self.target-pos
        start,end=self.arm
        a[start:start+3]=np.clip(err/.1,-1,1)
        if end-start>=6:
            quat=np.asarray(obs['eef_quat']).reshape(-1)
            cur=Rotation.from_quat(np.r_[quat[1:],quat[0]])
            delta=(cur.inv()*self.rot).as_rotvec()
            self.orient_error=float(np.linalg.norm(delta))
            a[start+3:start+6]=np.clip(delta/.1,-1,1)
        a[self.grip]=-1 if close else 1
        return a

    def log(self):
        return {'stage':self.stage,'distance':self.dist,'target':str(self.target),'rotation_error':self.orient_error,'quat':str(self.current_quat)}

def make_planner(spec):
    return Planner(spec)
