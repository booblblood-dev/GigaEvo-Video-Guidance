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
        self.previous_rot = None
        self.previous_command = np.zeros(3)
        self.rotation_map = np.eye(3)*.10

    def perceive(self, obs):
        for name, cam in self.spec['cameras'].items():
            rgb = obs[name+'_image'].astype(float)
            r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
            p = cloud(obs,name,cam)
            valid = (obs[name+'_depth'] > 0) & np.isfinite(p).all(-1)
            red = largest(valid & (r>g*1.6) & (b>g*.75) & (b<r*.8) & (r>80))
            if red.sum()<8:
                continue
            rp = p[red]
            c = np.median(rp,axis=0)
            # Fit the long axis of the colored half before associating white pixels.
            vals, vec = np.linalg.eigh(np.cov(rp[:, :2].T))
            axis = np.array([vec[0, -1], vec[1, -1], 0.])
            side = np.array([-axis[1], axis[0], 0.])
            delta = p-c
            lateral = np.abs(delta@side)
            axial = delta@axis
            white = valid & (np.max(rgb,axis=-1)-np.min(rgb,axis=-1)<65) & (g>85)
            white &= (np.linalg.norm(delta[:,:,:2],axis=-1)<.15) & (np.abs(delta[:,:,2])<.04)
            white &= (np.linalg.norm(delta[:,:,:2],axis=-1)>.012) & (b>r*.92)
            labels, count = ndimage.label(white)
            best = None
            score = -1.
            for label in range(1, count+1):
                points = p[labels == label]
                if len(points)<4: continue
                center = np.median(points,axis=0)
                separation = abs((center-c)@axis)
                value = 1./(np.linalg.norm(center-c)+.005)
                if value>score:
                    best=points; score=value
            if best is None:
                continue
            wp=best
            wc=np.median(wp,axis=0)
            axis=c-wc; axis[2]=0; axis/=max(np.linalg.norm(axis),1e-6)
            # Use axial centers on the shared centerline to avoid side-face bias.
            wc=c+axis*np.median((wp-c)@axis)
            axis[2]=0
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
            if not self.perceive(obs):
                a[self.arm+2]=.25 if self.age<10 else 0.
                return a
            self.grasp_rot=self.orient(self.axis)
            alternate=self.orient(-self.axis)
            if (alternate*rot.inv()).magnitude() < (self.grasp_rot*rot.inv()).magnitude():
                self.grasp_rot=alternate
            self.change('above')
        if self.previous_rot is not None:
            motion=(rot*self.previous_rot.inv()).as_rotvec()
            u=self.previous_command
            if np.dot(u,u)>.02 and np.linalg.norm(motion)<.5:
                self.rotation_map += .35*np.outer(motion-self.rotation_map@u,u)/(np.dot(u,u)+.01)
        target=self.peg.copy(); desired=self.grasp_rot
        if self.stage=='above':
            target[2]+=.10
            if np.linalg.norm(target-pos)<.012 and (self.grasp_rot*rot.inv()).magnitude()<.15 and self.age>3:self.change('descend')
        elif self.stage=='descend':
            target[2]-=.003
            if (np.linalg.norm(target-pos)<.014 and self.age>6) or self.age>24:self.change('close')
        elif self.stage=='close':
            a[self.g]=-1
            if self.age>5:
                self.offset=rot.inv().apply(self.peg-pos)
                self.held_axis=rot.inv().apply(self.axis)
                self.change('lift')
        elif self.stage=='lift':
            a[self.g]=-1;target[2]+=.15
            if self.age>8:
                missed=False
                for name,cam in self.spec['cameras'].items():
                    rgb=obs[name+'_image'].astype(float)
                    mask=(rgb[:,:,0]>rgb[:,:,1]*1.4)&(rgb[:,:,2]>rgb[:,:,1]*.65)&(rgb[:,:,2]<rgb[:,:,0]*.8)&(rgb[:,:,0]>80)
                    pts=cloud(obs,name,cam)[mask]
                    if len(pts)>8:
                        ground = (np.linalg.norm(pts[:,:2]-self.peg[:2],axis=1)<self.tipdist+.03) & (pts[:,2]<self.peg[2]+self.width)
                        if ground.sum()>8: missed=True
                if missed:
                    self.peg=None; self.change('observe'); return a
                if np.linalg.norm(target-pos)<.02 or self.age>15:self.change('align')
        elif self.stage in ('align','insert'):
            a[self.g]=-1
            if self.hole is None:
                self.change('lift');return a
            yaw=np.arctan2(self.inward[1],self.inward[0])-np.arctan2(self.axis[1],self.axis[0])
            desired=Rotation.from_rotvec(np.array([0.,0.,yaw]))*self.grasp_rot
            tipoffset=desired.apply(self.offset)+self.inward*self.tipdist
            distance=-.045 if self.stage=='align' else min(.09,-.045+self.age*.006)
            target=self.hole+self.inward*distance-tipoffset
            if self.stage=='align' and np.linalg.norm(target-pos)<.015:self.change('insert')
        err=target-pos
        a[self.arm:self.arm+3]=np.clip(err*12,-1,1)
        dr=(desired*rot.inv()).as_rotvec()
        command=np.linalg.solve(self.rotation_map.T@self.rotation_map+np.eye(3)*.002,self.rotation_map.T@dr)*.65
        a[self.arm+3:self.arm+6]=np.clip(command,-1,1)
        self.previous_rot=rot
        self.previous_command=a[self.arm+3:self.arm+6].copy()
        self.details=' '.join(str(round(float(v),3)) for v in self.peg)
        return a

    def log(self):
        return {'stage':self.stage,'peg':self.details}


def make_planner(spec):
    return Planner(spec)
