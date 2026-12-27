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
        self.pick=center-axis*self.length*.32
        self.pick[2]=max(.008,center[2])
        self.tipdistance=hi-self.pick@axis
        q = np.asarray(obs["eef_quat"])
        current = Rotation.from_quat(q[[1,2,3,0]])
        forward = current.apply(np.array([1.,0.,0.]))
        self.flip = 1. if forward@axis >= 0 else -1.
        self.qpick=self.orientation(axis)
        yellow=np.array(yellows)
        if len(yellow)>10:
            side=yellow[(yellow[:,2]>.025)&(yellow[:,2]<np.percentile(yellow[:,2],98)-.02)]
            if len(side)>20: yellow=side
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
            self.hole=hole
            self.insert_axis=-n
            # Recessed depth inside the face is useful even when its walls
            # share the exterior paint color and leave no binary mask gap.
            tangent=np.array([-n[1],n[0],0.])
            limits=np.percentile(face@tangent,[3,97])
            candidates=[]
            for name,p,ym in self.views:
                ex=obs[self.cameras[name]['extrinsic_key']]
                ray=p-ex[:3,3]
                denom=ray@n
                scale=(edge-ex[:3,3]@n)/np.where(np.abs(denom)>1e-6,denom,1.)
                front=ex[:3,3]+ray*scale[:,:,None]
                recess=edge-p@n
                inside=(front@tangent>limits[0]+.012)&(front@tangent<limits[1]-.012)&(front[:,:,2]>.025)&(front[:,:,2]<np.max(face[:,2])-.02)
                mask=inside&ym&(recess>.008)&(recess<.09)&(scale>0)&(scale<1)
                labels,count=ndimage.label(mask)
                for k in range(1,count+1):
                    patch=labels==k
                    if np.sum(patch)>=2:
                        points=front[patch]
                        span=np.ptp(points,axis=0)
                        if np.max(span)<.065:
                            candidates.append((np.sum(patch),np.mean(points,axis=0)))
            if candidates:
                self.hole=max(candidates,key=lambda item:item[0])[1]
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
            if np.linalg.norm(pos-target)<.015:
                points=[]
                for name in self.cameras:
                    p=self.cloud(obs,name)
                    rgb=obs[name+'_image'].astype(float)
                    r,g,b=rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
                    mask=(r>90)&(r>g*1.5)&(b>g*.65)&(b<r*.85)&(p[:,:,2]>.055)&(np.linalg.norm(p-pos,axis=2)<.22)
                    points.extend(p[mask])
                if len(points)>4:
                    points=np.asarray(points)
                    direction=current.apply(self.qpick.inv().apply(self.axis))
                    tip=points.mean(axis=0)
                    tip+=direction*(np.percentile(points@direction,98)-tip@direction)
                    tip[2]-=self.pick[2]
                    self.offset=current.inv().apply(tip-pos)
                    self.tipdistance=0.
                    self.transition('align')
                elif self.age>12:
                    self.ready=False
                    self.transition('observe')
        if self.stage in ('align','insert'):
            a[self.grip]=-1
            rot=self.orientation(self.insert_axis)
            tipoffset=rot.apply(self.offset)+self.insert_axis*self.tipdistance
            clearance=.09 if self.stage=='align' else -.065
            target=self.hole-self.insert_axis*clearance-tipoffset
            if self.stage=='insert':
                tangent=np.array([-self.insert_axis[1],self.insert_axis[0],0.])
                radius=min(.012,self.age*.0005)
                target+=tangent*radius*np.sin(self.age*.45)
                target[2]+=radius*np.cos(self.age*.45)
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
