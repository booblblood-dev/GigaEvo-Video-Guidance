"""RGB-D peg acquisition with feedback-controlled grasping."""
import numpy as np
from scipy.spatial.transform import Rotation
from scipy import ndimage

class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.dim = spec['action_dim']
        self.arm = spec['action_layout']['arm']
        self.grip = next(v[0] for k,v in spec['action_layout'].items() if 'gripper' in k)

    def reset(self, info):
        self.stage = 'observe'
        self.age = 0
        self.target = None
        self.axis = None
        self.tick = 0
        self.debug = ''
        self.hole = None
        self.inward = None
        self.tip_length = .10
        self.held_axis = None
        self.hole_quality = 0.

    def find_hole(self, obs):
        best = None
        for name, cam in self.spec['cameras'].items():
            rgb = obs[name+'_image'].astype(float)
            r,g,b = rgb[:,:,:3].transpose(2,0,1)
            depth = obs[name+'_depth']
            pose = obs[cam['extrinsic_key']]
            yellow = (r > g*1.12)&(g > b*1.18)&(r < g*1.65)
            interior=ndimage.binary_erosion(yellow,iterations=2)
            contrast=(ndimage.median_filter(r,size=19)-r)>12
            contrast |= (ndimage.maximum_filter(r,size=7)-r)>18
            dark=interior & contrast
            for level in range(60,211,10):
                mask = yellow & (r > level)
                gaps = ndimage.binary_fill_holes(mask)&~mask
                gaps |= dark
                labels, count = ndimage.label(gaps)
                for label in range(1,count+1):
                    vv,uu = np.nonzero(labels == label)
                    if len(vv)<2 or len(vv)>250:
                        continue
                    if max(vv)-min(vv)>25 or max(uu)-min(uu)>25:
                        continue
                    ring = ndimage.binary_dilation(labels==label, iterations=4)&mask&(depth>0)
                    v,u = np.nonzero(ring)
                    if len(v)<12:
                        continue
                    z=depth[v,u]
                    pts=np.stack(((u-cam['cx'])*z/cam['fx'],(v-cam['cy'])*z/cam['fy'],z),axis=1)
                    pts=pts@pose[:3,:3].T+pose[:3,3]
                    center=np.median(pts,axis=0)
                    _,_,axes=np.linalg.svd(pts-center,full_matrices=False)
                    normal=axes[-1]
                    if abs(normal[2])>.25 or np.std((pts-center)@normal)>.004:
                        continue
                    ray=np.array([(np.mean(uu)-cam['cx'])/cam['fx'],(np.mean(vv)-cam['cy'])/cam['fy'],1.])@pose[:3,:3].T
                    denom=ray@normal
                    if abs(denom)<.15:
                        continue
                    point=pose[:3,3]+ray*((center-pose[:3,3])@normal/denom)
                    # A real aperture has returns behind the surrounding face.
                    valid=depth[vv,uu]>0
                    if np.sum(valid)<2:
                        continue
                    hv,hu=vv[valid],uu[valid]
                    hz=depth[hv,hu]
                    hp=np.stack(((hu-cam['cx'])*hz/cam['fx'],(hv-cam['cy'])*hz/cam['fy'],hz),axis=1)
                    hp=hp@pose[:3,:3].T+pose[:3,3]
                    recess=(hp-point)@normal
                    if denom<0:
                        recess=-recess
                    recessed=recess>.004
                    depth_support=np.mean(recessed)
                    # Use all recessed pixels to avoid the shadow's biased centre.
                    selection=recessed if depth_support>.25 else np.ones(len(hu),dtype=bool)
                    hray=np.array([(np.mean(hu[selection])-cam['cx'])/cam['fx'],(np.mean(hv[selection])-cam['cy'])/cam['fy'],1.])@pose[:3,:3].T
                    point=pose[:3,3]+hray*((center-pose[:3,3])@normal/(hray@normal))
                    if point[2]<.035 or point[2]>.20:
                        continue
                    if normal@(point-pose[:3,3])<0:
                        normal=-normal
                    normal[2]=0
                    normal/=np.linalg.norm(normal)
                    score=float(len(vv))*(1.+depth_support)
                    if self.hole is not None and np.linalg.norm(point-self.hole)>.035 and score<self.hole_quality:
                        continue
                    if best is None or score>best[0]:
                        best=(score,point,normal)
        if best is not None:
            self.hole,self.inward=best[1:]
            self.hole_quality=best[0]

    def cloud(self, obs, name, cam):
        d = obs[name+'_depth']
        v,u = np.nonzero(d > 0)
        z = d[v,u]
        p = np.stack(((u-cam['cx'])*z/cam['fx'], (v-cam['cy'])*z/cam['fy'], z),axis=1)
        t = obs[cam['extrinsic_key']]
        return p @ t[:3,:3].T+t[:3,3], obs[name+'_image'][v,u,:3].astype(float)

    def locate(self, obs):
        for name,cam in self.spec['cameras'].items():
            p,c = self.cloud(obs,name,cam)
            r,g,b = c.T
            red = (r>100)&(g<r*.68)&(b>g*.70)&(b<r*.80)
            self.debug = name+': red '+str(int(red.sum()))
            if red.sum()<8:
                continue
            rp = p[red]
            center = np.median(rp,axis=0)
            rp = rp[np.linalg.norm(rp-center,axis=1)<.07]
            if len(rp)<8:
                continue
            center = np.mean(rp,axis=0)
            white = (np.max(c,axis=1)-np.min(c,axis=1)<45)&(g>110)
            # Fit the long direction using only the coloured peg surface.
            planar=rp[:,:2]-center[:2]
            _,vec=np.linalg.eigh(planar.T@planar)
            direction=vec[:,-1]
            offsets=p[:,:2]-center[:2]
            along=offsets@direction
            across=offsets@np.array([-direction[1],direction[0]])
            near = white & (np.abs(along)<.075)&(np.abs(across)<.012)&(np.abs(p[:,2]-center[2])<.009)
            wp=p[near]
            self.debug += ' white '+str(len(wp))+' center '+str(center)
            if len(wp)<8:
                continue
            w=np.median(wp,axis=0)
            axis=center-w
            axis[2]=0
            if np.linalg.norm(axis)<.015:
                continue
            axis/=np.linalg.norm(axis)
            # Grasp behind the colour boundary, preserving the insertion tip.
            target=w.copy()
            target[:2]=center[:2]-axis[:2]*np.linalg.norm(w[:2]-center[:2])
            target[2]=np.percentile(wp[:,2],90)-.008
            self.tip_length=float(np.percentile((rp-target)@axis,98))
            return target,axis
        return None

    def change(self, stage):
        self.stage=stage
        self.age=0

    def act(self, obs):
        self.tick+=1
        self.age+=1
        a=np.zeros(self.dim)
        a[self.grip]=1
        pos=np.asarray(obs['eef_pos']).reshape(3)
        q=np.asarray(obs['eef_quat']).reshape(4)
        rot=Rotation.from_quat(q[[1,2,3,0]])
        if self.tick%3==1 and (self.hole is None or self.stage in ('approach','lift')):
            self.find_hole(obs)
        if self.target is None:
            found=self.locate(obs)
            if found is None:
                if self.tick<9:
                    a[self.arm[0]+2]=.4
                return a
            self.target,self.axis=found
            self.change('approach')
        x=self.axis
        z=np.array([0.,0.,-1.])
        y=np.cross(z,x)
        desired=Rotation.from_matrix(np.stack((x,y,z),axis=1))
        alternate=Rotation.from_matrix(np.stack((-x,-y,z),axis=1))
        if (alternate*rot.inv()).magnitude() < (desired*rot.inv()).magnitude():
            desired=alternate
        delta=(rot.inv()*desired).as_rotvec()
        delta[:2]=0
        target=self.target.copy()
        if self.stage=='approach':
            target[2]+=.10
            if self.age==10:
                found=self.locate(obs)
                if found is not None:
                    self.target,self.axis=found
            if (np.linalg.norm(target-pos)<.025 and np.linalg.norm(delta)<.20) or self.age>18:
                self.change('descend')
        elif self.stage=='descend':
            if np.linalg.norm(target-pos)<.009 or self.age>22:
                self.change('grasp')
        elif self.stage=='grasp':
            a[self.grip]=-1
            if self.age>=7:
                self.change('lift')
        elif self.stage=='lift':
            a[self.grip]=-1
            target[2]+=.10
            if np.linalg.norm(target-pos)<.02 or self.age>15:
                self.change('verify')
        elif self.stage=='verify':
            a[self.grip]=-1
            target[2]+=.10
            if self.age>2:
                joints=np.asarray(obs['joint_pos']).reshape(-1)
                if joints[-2:].sum()<.012:
                    self.target=None
                    self.change('observe')
                elif self.hole is not None:
                    self.held_axis=rot.inv().apply(self.axis)
                    self.change('transport')
        elif self.stage in ('transport','align','insert'):
            a[self.grip]=-1
            current_axis=rot.apply(self.held_axis)
            yaw=np.arctan2(self.inward[1],self.inward[0])-np.arctan2(current_axis[1],current_axis[0])
            desired=Rotation.from_rotvec(np.array([0.,0.,yaw]))*rot
            delta=(rot.inv()*desired).as_rotvec()
            delta[:2]=0
            clearance=.055 if self.stage=='transport' else .012
            if self.stage=='insert':
                clearance=.012-min(.09,self.age*.003)
            target=self.hole-self.inward*(self.tip_length+clearance)
            if self.stage=='transport':
                target[2]=max(target[2],self.target[2]+.10)
                if np.linalg.norm(target-pos)<.025 and abs(yaw)<.15:
                    self.change('align')
            elif self.stage=='align':
                if np.linalg.norm(target-pos)<.008 and abs(yaw)<.06:
                    self.change('insert')
        s,e=self.arm
        a[s:s+3]=np.clip((target-pos)/.05,-1,1)
        if e-s>=6:
            a[s+3:s+6]=np.clip(delta/.1,-1,1)
        return a

    def log(self):
        return {'stage':self.stage, 'debug':self.debug, 'target':str(self.target), 'hole':str(self.hole), 'inward':str(self.inward), 'tip_length':self.tip_length}

def make_planner(spec):
    return Planner(spec)
