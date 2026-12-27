import numpy as np
from scipy.spatial.transform import Rotation
from scipy import ndimage


def cloud(obs, name, cam):
    d = obs[name + '_depth']
    v, u = np.indices(d.shape)
    p = np.stack(((u-cam['cx'])*d/cam['fx'], (v-cam['cy'])*d/cam['fy'], d), -1)
    t = obs[cam['extrinsic_key']]
    return p @ t[:3,:3].T + t[:3,3]


def largest(mask):
    lab, n = ndimage.label(mask)
    if n == 0:
        return mask
    sizes = np.bincount(lab.ravel()); sizes[0] = 0
    return lab == np.argmax(sizes)


class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.dim = spec['action_dim']
        self.layout = spec['action_layout']
        self.arm = self.layout['arm'][0]
        self.grip = next((v[0] for k,v in self.layout.items() if 'gripper' in k), self.dim-1)

    def reset(self, info):
        self.stage = 'observe'
        self.age = 0
        self.t = 0
        self.ready = False
        self.detail = ''
        self.pickup_verified = False
        self.refined = False
        self.tip_local = None

    def perceive(self, obs):
        reds, whites, boxes = [], [], []
        images = []
        for name, cam in self.spec['cameras'].items():
            rgb = obs[name+'_image'].astype(float)
            pts = cloud(obs,name,cam)
            r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
            valid = obs[name+'_depth']>0
            red = (r>100)&(r>1.5*g)&(b>.7*g)&(b<.9*r)&valid
            red &= (pts[:,:,2]>.006)&(pts[:,:,2]<.08)
            red = largest(red)
            reds.append(pts[red])
            white = (r>100)&(np.abs(r-g)<25)&(np.abs(g-b)<30)&valid
            whites.append(pts[white])
            gold = (r>70)&(g>.60*r)&(g<.92*r)&(b<.76*g)&valid
            gold &= pts[:,:,2]>.045
            boxes.append(pts[gold])
            images.append((pts,gold,obs[cam['extrinsic_key']][:3,3]))
        rp = np.concatenate(reds)
        bp = np.concatenate(boxes)
        if len(rp)<5 or len(bp)<10:
            self.detail = 'seeking colored objects'
            return False
        rc = np.median(rp,axis=0)
        wp = np.concatenate(whites)
        values, vectors = np.linalg.eigh(np.cov(rp[:,:2].T))
        long_axis = vectors[:,-1]
        cross_axis = np.array([-long_axis[1],long_axis[0]])
        wp = wp[(np.linalg.norm(wp-rc,axis=1)<.13)&(np.abs(wp[:,2]-rc[2])<.009)
                &(np.abs((wp[:,:2]-rc[:2])@cross_axis)<.014)&(wp[:,2]<.055)]
        if len(wp)>4:
            wc = np.median(wp,axis=0)
        else:
            values,vectors = np.linalg.eigh(np.cov(rp[:,:2].T))
            direction = vectors[:,-1]
            if direction@(np.median(bp[:,:2],axis=0)-rc[:2])<0: direction=-direction
            extent = np.ptp(rp[:,:2]@direction)
            wc = rc-np.r_[direction,0.]*max(.055,extent)
            wp = np.array([wc])
        axis=rc-wc; axis[2]=0; axis/=np.linalg.norm(axis)
        both=np.concatenate((wp,rp))
        lo,hi=np.percentile(both@axis,[1,99])
        self.length=hi-lo
        self.axis=axis
        self.grasp=wc.copy()
        self.grasp -= axis*.035
        self.grasp[2]=max(.012,np.percentile(rp[:,2],90)/2)
        self.tipdist=hi-self.grasp@axis
        # Fit an oriented rectangle to the colored box surfaces.
        best = None
        for theta in np.linspace(-np.pi/2,np.pi/2,181):
            x = np.array([np.cos(theta),np.sin(theta)])
            y = np.array([-x[1],x[0]])
            q = bp[:,:2]@np.stack((x,y),axis=1)
            low,high = np.percentile(q,[1,99],axis=0)
            area = np.prod(high-low)
            if best is None or area<best[0]: best = (area,x,y,low,high)
        _,x,y,low,high=best
        center = (x*(low[0]+high[0])+y*(low[1]+high[1]))/2
        outward = self.grasp[:2]-center
        normal = x if abs(outward@x)>abs(outward@y) else y
        if normal@outward<0: normal=-normal
        inward = np.r_[-normal,0.]
        self.inward = inward
        front = np.percentile(bp[:,:2]@normal,99)
        hole = np.r_[center, (bp[:,2].min()+bp[:,2].max())/2]
        hole[:2] += normal*(front-hole[:2]@normal)
        candidates=[]
        for pts,gold,origin in images:
            plane = gold & (np.abs(pts[:,:,:2]@normal-front)<.004)
            plane = ndimage.binary_closing(plane, iterations=1)
            gaps=ndimage.binary_fill_holes(plane)&~plane
            lab,n=ndimage.label(gaps)
            for k in range(1,n+1):
                mask=lab==k
                if mask.sum()<3: continue
                pp=np.median(pts[mask],axis=0)
                ray=pp-origin
                den=ray[:2]@normal
                if abs(den)<1e-5: continue
                hit=origin+ray*((front-origin[:2]@normal)/den)
                if hit[2]>.025 and hit[2]<np.max(bp[:,2])-.015:
                    candidates.append((int(mask.sum()),hit))
        if candidates: hole=max(candidates,key=lambda x:x[0])[1]
        self.hole = hole
        z = np.array([0.,0.,-1.])
        self.pickrot = np.stack((axis,np.cross(z,axis),z),axis=1)
        self.insertrot = np.stack((inward,np.cross(z,inward),z),axis=1)
        self.detail = 'vision ready'
        self.geometry = str({'grasp':self.grasp.tolist(),'hole':self.hole.tolist(),'axis':self.axis.tolist(),'tipdist':float(self.tipdist)})
        return True

    def transition(self, name):
        self.stage = name
        self.age = 0

    def act(self, obs):
        self.t += 1
        self.age += 1
        a = np.zeros(self.dim)
        a[self.grip] = 1
        pos = np.asarray(obs['eef_pos']).reshape(3)
        quat = np.asarray(obs['eef_quat']).reshape(4)
        rot = Rotation.from_quat(quat[[1,2,3,0]]).as_matrix()
        if not self.ready:
            self.ready = self.perceive(obs)
            if not self.ready: return a
            # Choose the equivalent downward grasp with the smaller wrist turn.
            flip = self.pickrot @ np.diag([-1.,-1.,1.])
            if Rotation.from_matrix(flip@rot.T).magnitude()<Rotation.from_matrix(self.pickrot@rot.T).magnitude():
                self.pickrot=flip
                self.insertrot=self.insertrot@np.diag([-1.,-1.,1.])
            self.transition('reach')
        target = self.grasp.copy(); desired = self.pickrot
        if self.stage == 'reach':
            target[2] += .065
            if (np.linalg.norm(target-pos)<.012 and Rotation.from_matrix(self.pickrot@rot.T).magnitude()<.12) or self.age>28: self.transition('descend')
        elif self.stage == 'descend':
            if np.linalg.norm(target-pos)<.006 and Rotation.from_matrix(self.pickrot@rot.T).magnitude()<.12 or self.age>14: self.transition('close')
        elif self.stage == 'close':
            a[self.grip] = -1
            if self.age>=6: self.transition('lift')
        elif self.stage == 'lift':
            a[self.grip] = -1
            target[2] += .11
            if self.age >= 7:
                seen = []
                for name, cam in self.spec['cameras'].items():
                    rgb = obs[name+'_image'].astype(float)
                    pts = cloud(obs,name,cam)
                    r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
                    mask = (r>100)&(r>1.5*g)&(b>.7*g)&(b<.9*r)&(obs[name+'_depth']>0)
                    seen.extend(pts[mask].tolist())
                if len(seen)>4:
                    redpos = np.median(np.asarray(seen),axis=0)
                    self.pickup_verified = bool(redpos[2] > self.grasp[2]+.035)
                    if not self.pickup_verified and self.t < 65:
                        if self.perceive(obs):
                            self.transition('reach')
                            return a
            if np.linalg.norm(target-pos)<.02 or self.age>12: self.transition('align')
        elif self.stage == 'align':
            a[self.grip] = -1
            desired = self.insertrot
            target = self.hole-self.inward*(self.tipdist+.035)
            if np.linalg.norm(target-pos)<.01 and self.age>5 or self.age>18: self.transition('insert')
        elif self.stage == 'insert':
            a[self.grip] = -1
            desired = self.insertrot
            depth = min(.10, self.age*.004)
            target = self.hole-self.inward*(self.tipdist+.035-depth)
        # Track the carried orange end instead of assuming a perfect grasp.
        if self.stage in ('lift', 'align', 'insert'):
            carried = []
            for name, cam in self.spec['cameras'].items():
                rgb = obs[name+'_image'].astype(float)
                pts = cloud(obs, name, cam)
                r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
                mask = (r>100)&(r>1.5*g)&(b>.7*g)&(b<.9*r)
                mask &= (obs[name+'_depth']>0)&(pts[:,:,2]>.04)
                mask &= np.linalg.norm(pts-pos,axis=2)<.23
                carried.extend(pts[mask].tolist())
            if len(carried)>12:
                p = np.asarray(carried)
                center = np.median(p,axis=0)
                _,v = np.linalg.eigh(np.cov(p.T))
                direction = v[:,-1]
                expected = rot@self.pickrot.T@self.axis
                if direction@expected<0: direction=-direction
                tip = center+direction*(np.percentile(p@direction,98)-center@direction)
                local = rot.T@(tip-pos)
                if self.tip_local is None:
                    self.tip_local = local
                elif np.linalg.norm(local-self.tip_local)<.035:
                    self.tip_local = .7*self.tip_local+.3*local
            if self.tip_local is not None and self.stage in ('align', 'insert'):
                depth = 0. if self.stage=='align' else min(.085,self.age*.003)
                tip_goal = self.hole+self.inward*(depth-.025)
                target = tip_goal-rot@self.tip_local
        err = target-pos
        rv = Rotation.from_matrix(rot.T@desired).as_rotvec()
        a[self.arm:self.arm+3] = np.clip(err*20,-1,1)
        if self.grip-self.arm>=6:
            a[self.arm+3:self.arm+6] = np.clip(rv*.5,-1,1)
        self.err = float(np.linalg.norm(err))
        self.angle_error = float(np.linalg.norm(rv))
        return a

    def log(self):
        return {'stage':self.stage,'detail':self.detail,'error':getattr(self,'err',0.), 'angle_error':getattr(self,'angle_error',0.), 'geometry':getattr(self,'geometry',''), 'pickup_verified':getattr(self,'pickup_verified',False)}


def make_planner(spec):
    return Planner(spec)
