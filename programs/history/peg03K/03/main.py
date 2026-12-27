import numpy as np
from scipy import ndimage
from scipy.spatial.transform import Rotation


def cloud(obs, name, cam):
    d = obs[name + '_depth']
    v, u = np.indices(d.shape)
    p = np.stack(((u-cam['cx'])*d/cam['fx'], (v-cam['cy'])*d/cam['fy'], d), -1)
    t = obs[cam['extrinsic_key']]
    return p @ t[:3, :3].T + t[:3, 3]


def largest(mask):
    lab, n = ndimage.label(mask)
    if not n:
        return mask
    sizes = np.bincount(lab.ravel()); sizes[0] = 0
    return lab == np.argmax(sizes)


class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.dim = spec['action_dim']
        self.arm = spec['action_layout']['arm'][0]
        self.g = next((v[0] for k,v in spec['action_layout'].items() if 'gripper' in k), self.dim-1)

    def reset(self, info):
        self.stage = 'observe'
        self.t = 0
        self.age = 0
        self.peg = None
        self.hole = None
        self.details = ''

    def perceive(self, obs):
        for name, cam in self.spec['cameras'].items():
            rgb = obs[name+'_image'].astype(float)
            r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
            p = cloud(obs,name,cam)
            valid = (obs[name+'_depth'] > 0) & np.isfinite(p).all(-1)
            red = largest(valid & (r>g*1.4) & (b>g*.65) & (b<r*.8) & (r>80))
            if red.sum()<8:
                continue
            rp = p[red]
            c = np.median(rp,axis=0)
            white = valid & (np.max(rgb,axis=-1)-np.min(rgb,axis=-1)<45) & (g>100) & (np.linalg.norm(p-c,axis=-1)<.12) & (np.abs(p[:,:,2]-np.percentile(rp[:,2],80))<.008)
            white = largest(white)
            wp = p[white]
            if len(wp)<5:
                vals, vec = np.linalg.eigh(np.cov(rp[:,:2].T))
                axis = np.array([vec[0,-1],vec[1,-1],0.])
                # Orange end points away from the camera-side table edge.
                yellow0=valid & (r>g*1.05)&(r<g*1.5)&(b<g*.85)&(b>g*.35)&(g>65)
                if yellow0.sum()>10:
                    bc=np.median(p[yellow0],axis=0)
                    if np.dot(axis,bc-c)<0: axis=-axis
                length=np.percentile(rp@axis,98)-np.percentile(rp@axis,2)
                wc=c-axis*length
                wp=np.array([wc, wc+axis*.001, wc-axis*.001, wc+np.array([0.,0.,.001])])
            # Closest white surface belongs to the other half of the peg.
            wc = np.median(wp,axis=0)
            axis = c-wc; axis[2]=0
            axis /= max(np.linalg.norm(axis),1e-6)
            near = np.abs((wp-c)@np.array([-axis[1],axis[0],0]))<.025
            wp=wp[near]
            if len(wp)<4: continue
            wc=np.median(wp,axis=0)
            axis=c-wc; axis[2]=0; axis/=max(np.linalg.norm(axis),1e-6)
            top=np.median(np.concatenate((rp[:,2],wp[:,2])))
            width=np.clip(np.percentile(np.concatenate((rp,wp))@np.array([-axis[1],axis[0],0]),95)-np.percentile(np.concatenate((rp,wp))@np.array([-axis[1],axis[0],0]),5),.012,.045)
            self.peg=wc.copy(); self.peg[2]=top-width*.5
            self.axis=axis
            self.tipdist=float(np.percentile((rp-self.peg)@axis,98))
            self.width=float(width)
            yellow=valid & (r>g*1.05)&(r<g*1.5)&(b<g*.85)&(b>g*.35)&(g>65)
            yellow=largest(yellow)
            bp=p[yellow]
            if len(bp)>20:
                # The opening is a gap in the box's projected silhouette.
                filled=ndimage.binary_fill_holes(yellow)
                holes=largest(filled & ~yellow)
                if holes.sum()>3:
                    self.hole=np.median(p[holes & valid],axis=0)
                else:
                    self.hole=np.median(bp,axis=0)
                # Fit the vertical face nearest the peg from horizontal PCA.
                xy=bp[:,:2]; cov=np.cov(xy.T)
                vals,vec=np.linalg.eigh(cov)
                candidates=[vec[:,0],vec[:,1]]
                normal=min(candidates,key=lambda n: np.percentile(xy@n,10))
                # Choose the axis whose face is most directly approached from peg.
                center=np.median(bp,axis=0)
                normal=max(candidates,key=lambda n: abs(np.dot(n,(center-self.peg)[:2])))
                self.inward=np.array([normal[0],normal[1],0.])
                if np.dot(self.inward,center-self.peg)<0:self.inward=-self.inward
                face=np.percentile(bp@self.inward,5)
                self.hole+=self.inward*(face-self.hole@self.inward)
            return True
        return False

    def orient(self, axis):
        z=np.array([0.,0.,-1.]); x=axis.copy(); x[2]=0; x/=np.linalg.norm(x)
        y=np.cross(z,x)
        return Rotation.from_matrix(np.stack((x,y,z),axis=1))

    def change(self, stage):
        self.stage=stage; self.age=0

    def act(self, obs):
        self.t+=1;self.age+=1
        a=np.zeros(self.dim); a[self.g]=1
        pos=np.asarray(obs['eef_pos']).reshape(3)
        q=np.asarray(obs['eef_quat']).reshape(4)
        rot=Rotation.from_quat(q[[1,2,3,0]])
        if self.peg is None:
            if not self.perceive(obs): return a
            self.grasp_rot=self.orient(self.axis)
            alternative=self.orient(-self.axis)
            if (alternative*rot.inv()).magnitude() < (self.grasp_rot*rot.inv()).magnitude():
                self.grasp_rot=alternative
            self.change('above')
        target=self.peg.copy(); desired=self.grasp_rot
        if self.stage=='above':
            target[2]+=.10
            if np.linalg.norm(target-pos)<.018 and self.age>3:
                self.perceive(obs)
                self.change('descend')
        elif self.stage=='descend':
            target[2]-=.003
            if np.linalg.norm(target-pos)<.006 or self.age>22:self.change('close')
        elif self.stage=='close':
            a[self.g]=-1
            if self.age>7:
                self.offset=rot.inv().apply(self.peg-pos)
                self.transport_rot=Rotation.from_rotvec(np.array([0.,0.,np.arctan2(self.inward[1],self.inward[0])-np.arctan2(self.axis[1],self.axis[0])]))*rot
                self.change('lift')
        elif self.stage=='lift':
            a[self.g]=-1;target[2]+=.15
            if np.linalg.norm(target-pos)<.02 or self.age>15:
                old=self.peg.copy()
                geometry=(self.axis.copy(),self.inward.copy(),self.tipdist,self.width,self.hole.copy())
                if self.perceive(obs) and self.peg[2]<old[2]+.025:
                    a[self.g]=1
                    self.change('above')
                else:
                    self.peg=old
                    self.axis,self.inward,self.tipdist,self.width,self.hole=geometry
                    self.change('align')
        elif self.stage in ('align','insert'):
            a[self.g]=-1
            if self.hole is None:
                self.change('lift');return a
            desired=self.transport_rot
            tipoffset=desired.apply(self.offset)+self.inward*self.tipdist
            distance=-.045 if self.stage=='align' else min(.09,-.045+self.age*.006)
            target=self.hole+self.inward*distance-tipoffset
            if self.stage=='align' and np.linalg.norm(target-pos)<.015:self.change('insert')
        err=target-pos
        a[self.arm:self.arm+3]=np.clip(err*12,-1,1)
        dr=(rot.inv()*desired).as_rotvec()
        a[self.arm+3:self.arm+6]=np.clip(dr*12,-1,1)
        self.details=' '.join(str(round(float(v),3)) for v in self.peg)
        return a

    def log(self):
        return {'stage':self.stage,'peg':self.details}


def make_planner(spec):
    return Planner(spec)
