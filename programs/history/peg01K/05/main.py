import numpy as np
from scipy.spatial.transform import Rotation
from scipy import ndimage

MAX_POINTS = 5000

class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.dim = spec['action_dim']
        self.cameras = spec['cameras']
        self.arm = spec['action_layout']['arm'][0]
        self.grip = spec['action_layout']['gripper'][0]

    def reset(self, info):
        self.stage = 'observe'
        self.t = 0
        self.age = 0
        self.data = {}
        self.ready = False
        self.flip = 1.

    def cloud(self, obs, name):
        cam = self.cameras[name]
        d = obs[name+'_depth']
        v,u = np.indices(d.shape)
        local = np.stack(((u-cam['cx'])*d/cam['fx'], (v-cam['cy'])*d/cam['fy'], d),axis=-1)
        ex = obs[cam['extrinsic_key']]
        return local @ ex[:3,:3].T + ex[:3,3]

    def perceive(self, obs):
        reds, whites, yellows = [], [], []
        self.views = []
        for name in self.cameras:
            p = self.cloud(obs,name)
            rgb = obs[name+'_image'].astype(float)
            r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
            valid = (obs[name+'_depth']>0)&(p[:,:,2]>-0.02)&(p[:,:,2]<0.45)
            red = valid&(r>90)&(r>g*1.5)&(b>g*.65)&(b<r*.85)
            white = valid&(r>90)&(np.abs(r-g)<25)&(np.abs(g-b)<25)
            yellow = valid&(r>80)&(g>60)&(r>g*1.08)&(r<g*1.5)&(g>b*1.3)
            reds.extend(p[red]); whites.extend(p[white]); yellows.extend(p[yellow])
            self.views.append((name,p,yellow))
        red = np.array(reds)
        if len(red)<4: return False
        # The red coating has a distinctive blue/green ratio, unlike the wood.
        c = np.median(red,axis=0)
        red = red[np.linalg.norm(red-c,axis=1)<.13]
        if len(red)<4: return False
        c = red.mean(axis=0)
        white = np.array(whites)
        white = white[(np.linalg.norm(white[:,:2]-c[:2],axis=1)<.15)&(np.abs(white[:,2]-c[2])<.025)]
        if len(white)<3: return False
        w = white.mean(axis=0)
        axis = c-w; axis[2]=0; axis/=np.linalg.norm(axis)
        peg = np.concatenate((red,white))
        proj=peg@axis
        lo,hi=np.percentile(proj,[2,98])
        center=peg.mean(axis=0); center += axis*((lo+hi)/2-center@axis)
        center[2]=np.percentile(peg[:,2],90)/2
        self.axis=axis
        self.length=hi-lo
        self.pick=center-axis*self.length*.18
        self.pick[2]=max(.008,center[2])
        self.tipdistance=np.percentile(red@axis,98)-self.pick@axis
        q = np.asarray(obs["eef_quat"])
        current = Rotation.from_quat(q[[1,2,3,0]])
        forward = current.apply(np.array([1.,0.,0.]))
        self.flip = 1. if forward@axis >= 0 else -1.
        self.qpick=self.orientation(axis)
        yellow=np.array(yellows)
        if len(yellow)>10:
            # Select the vertical side plane facing the peg.
            best=None
            for angle in np.linspace(-np.pi,np.pi,181):
                n=np.array([np.cos(angle),np.sin(angle),0.])
                vals=yellow@n
                edge=np.percentile(vals,97)
                inlier=np.abs(vals-edge)<.004
                score=np.sum(inlier)
                if n@(self.pick-yellow.mean(axis=0))<0: continue
                if best is None or score>best[0]: best=(score,n,edge,inlier)
            _,n,edge,mask=best
            # n points into box; reverse the facing test convention if needed.
            # The outward face is the maximum support in direction of the peg.
            vals=yellow@n; edge=np.percentile(vals,97)
            face=yellow[np.abs(vals-edge)<.008]
            hole=face.mean(axis=0) if len(face)>3 else yellow.mean(axis=0)
            hole += n*(edge-hole@n)
            for name,p,ym in self.views:
                gaps=ndimage.binary_fill_holes(ym)&~ym
                labels,count=ndimage.label(gaps)
                for k in range(1,count+1):
                    gap=labels==k
                    if np.sum(gap)<1 or np.sum(gap)>80: continue
                    hit=p[gap].mean(axis=0)
                    if np.linalg.norm(hit[:2]-hole[:2])<.15:
                        ex=obs[self.cameras[name]['extrinsic_key']]
                        ray=hit-ex[:3,3]
                        if abs(ray@n)>1e-6:
                            hit=ex[:3,3]+ray*((edge-ex[:3,3]@n)/(ray@n))
                            if .015<hit[2]<np.max(yellow[:,2])-.01: hole=hit
            # A recess may retain the box hue. Locate enclosed dark patches,
            # then intersect their rays with the surrounding vertical surface.
            candidates=[]
            for name,p,ym in self.views:
                rgb=obs[name+'_image'].astype(float)
                intensity=rgb.mean(axis=2)
                local=ndimage.median_filter(intensity,size=9)
                dark=(intensity < local*.86)
                interior=ndimage.binary_erosion(ndimage.binary_fill_holes(ym),iterations=2)
                labels,count=ndimage.label(dark & interior)
                for k in range(1,count+1):
                    patch=labels==k
                    area=int(np.sum(patch))
                    if area<2 or area>100: continue
                    ring=ndimage.binary_dilation(patch,iterations=3)&~ndimage.binary_dilation(patch,iterations=1)&ym
                    points=p[ring]
                    if len(points)<8: continue
                    center=points.mean(axis=0)
                    cov=np.cov(points[:,:2].T)
                    eig,vec=np.linalg.eigh(cov)
                    normal=np.array([vec[0,0],vec[1,0],0.])
                    if eig[0]>.00002 or eig[1]<.00001: continue
                    if normal@(self.pick-center)<0: normal=-normal
                    ex=obs[self.cameras[name]['extrinsic_key']]
                    v,u=np.mean(np.argwhere(patch),axis=0)
                    cam=self.cameras[name]
                    ray=ex[:3,:3]@np.array([(u-cam['cx'])/cam['fx'],(v-cam['cy'])/cam['fy'],1.])
                    denom=ray@normal
                    if abs(denom)<.05: continue
                    hit=ex[:3,3]+ray*((center-ex[:3,3])@normal/denom)
                    if hit[2]<.02 or hit[2]>np.max(yellow[:,2])-.015: continue
                    if np.linalg.norm(hit-yellow.mean(axis=0))>.20: continue
                    candidates.append((area,hit,normal))
            if candidates:
                _,hole,n=max(candidates,key=lambda item:item[0])
            self.data['hole_candidates']=len(candidates)
            self.hole=hole
            self.insert_axis=-n
        else: return False
        self.data={'peg_length':float(self.length),'pick':str(self.pick),'hole':str(self.hole),'axis':str(self.axis)}
        return True

    def orientation(self, axis):
        z=np.array([0.,0.,-1.])
        x=axis.copy()*self.flip; x[2]=0; x/=np.linalg.norm(x)
        y=np.cross(z,x)
        return Rotation.from_matrix(np.column_stack((x,y,z)))

    def transition(self,stage):
        self.stage=stage; self.age=0

    def act(self,obs):
        self.t+=1; self.age+=1
        a=np.zeros(self.dim); a[self.grip]=1
        pos=np.asarray(obs['eef_pos'])
        q=np.asarray(obs['eef_quat'])
        current=Rotation.from_quat(q[[1,2,3,0]])
        if not self.ready:
            self.ready=self.perceive(obs)
            if not self.ready:
                a[self.arm+2]=.3
                return a
            self.transition('above')
        target=self.pick.copy(); rot=self.qpick
        if self.stage=='above':
            target[2]+=.10
            if (np.linalg.norm(pos-target)<.012 and np.linalg.norm((rot*current.inv()).as_rotvec())<.15) or self.age>25: self.transition('descend')
        if self.stage=='descend':
            target=self.pick.copy()
            if np.linalg.norm(pos-target)<.008 or self.age>18: self.transition('close')
        if self.stage=='close':
            target=self.pick.copy(); a[self.grip]=-1
            if self.age>=6:
                self.offset=current.inv().apply(self.pick-pos)
                self.transition('lift')
        if self.stage=='lift':
            a[self.grip]=-1; target=self.pick+np.array([0.,0.,.12])
            if np.linalg.norm(pos-target)<.015: self.transition('align')
        if self.stage in ('align','insert'):
            a[self.grip]=-1
            rot=self.orientation(self.insert_axis)
            tipoffset=rot.apply(self.offset)+self.insert_axis*self.tipdistance
            clearance=.045 if self.stage=='align' else -.065
            target=self.hole-self.insert_axis*clearance-tipoffset
            if self.stage=='align' and np.linalg.norm(pos-target)<.008 and np.linalg.norm((rot*current.inv()).as_rotvec())<.06: self.transition('insert')
        err=target-pos
        a[self.arm:self.arm+3]=np.clip(err*8,-.7,.7)
        a[self.arm+3:self.arm+6]=np.clip((rot*current.inv()).as_rotvec()*-7,-1,1)
        self.data['error']=float(np.linalg.norm(err))
        self.data['rotation_error']=float(np.linalg.norm((rot*current.inv()).as_rotvec()))
        self.data['actual_quat']=str(q)
        self.data['desired_quat']=str(rot.as_quat())
        return a

    def log(self):
        return dict(self.data,stage=self.stage)

def make_planner(spec):
    return Planner(spec)
