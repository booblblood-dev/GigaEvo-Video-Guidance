import numpy as np

class Planner:
    def __init__(self, spec):
        self.spec = spec
        self.name = next(iter(spec['cameras']))
        self.cam = spec['cameras'][self.name]
        self.dim = spec['action_dim']
        self.layout = spec['action_layout']
        self.arm = self.layout['arm']
        self.grip = next((v[0] for k,v in self.layout.items() if 'gripper' in k), self.dim-1)

    def reset(self, info):
        self.stage = 'locate'
        self.t = 0
        self.age = 0
        self.target = None
        self.debug = {}

    def cloud(self, obs, color):
        rgb = obs[self.name+'_image'].astype(float)
        d = obs[self.name+'_depth']
        r,g,b = rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
        mask = (r > 65) & (r > 2*g) & (r > 2*b) if color == 'red' else (b > 60) & (b > 1.5*r) & (b > 1.3*g)
        v,u = np.nonzero(mask & (d > 0))
        z = d[v,u]
        pts = np.stack(((u-self.cam['cx'])*z/self.cam['fx'],(v-self.cam['cy'])*z/self.cam['fy'],z,np.ones_like(z)))
        return (obs[self.cam['extrinsic_key']] @ pts)[:3].T

    def transition(self, name):
        self.stage = name
        self.age = 0

    def pocket(self, red):
        far = np.percentile(red[:,0],98)
        hook = red[red[:,0] > far-.055]
        low, high = np.percentile(hook[:,1],[5,95])
        shaft = red[red[:,0] < far-.08]
        middle = (low+high)*.5
        if len(shaft)>5:
            side = np.sign(middle-np.median(shaft[:,1]))
            middle += side*min(.04, (high-low)*.3)
        return np.array([far,middle])

    def act(self, obs):
        self.t += 1
        self.age += 1
        a = np.zeros(self.dim)
        eef = np.asarray(obs['eef_pos']).reshape(-1)[:3]
        if self.stage == 'locate':
            red = self.cloud(obs,'red')
            blue = self.cloud(obs,'blue')
            if len(red) < 10 or len(blue) < 3:
                return a
            self.cube = np.median(blue,axis=0)
            # The long bar is identified by its dominant horizontal extent.
            xy = red[:,:2]
            lo,hi = np.percentile(xy,[2,98],axis=0)
            axis = int(np.argmax(hi-lo))
            other = 1-axis
            # Find the bar's centreline from the narrow cross-section at its near end.
            end = lo[axis] + .25*(hi[axis]-lo[axis])
            strip = red[np.abs(red[:,axis]-end)<.018]
            if len(strip)<3:
                strip=red
            self.grasp = np.median(strip,axis=0)
            self.grasp[axis] = end
            self.top = float(np.percentile(red[:,2],90))
            self.grasp[2] = self.top-.012
            self.target = self.grasp.copy(); self.target[2] += .14
            self.debug = {'red_x':float(np.median(red[:,0])), 'red_y':float(np.median(red[:,1])), 'red_z':self.top,'cube_x':float(self.cube[0]),'cube_y':float(self.cube[1]),'grasp_x':float(self.grasp[0]), 'grasp_y':float(self.grasp[1])}
            self.transition('approach')
        closed = self.stage in ('close','lift','place','lower','pull')
        if self.stage == 'approach' and (np.linalg.norm(eef-self.target)<.025 or self.age>18):
            self.target = self.grasp.copy(); self.transition('descend')
        elif self.stage == 'descend' and (np.linalg.norm(eef-self.target)<.012 or self.age>14):
            self.transition('close')
        elif self.stage == 'close' and self.age>=7:
            self.target = eef.copy(); self.target[2] += .16; self.transition('lift')
        elif self.stage == 'lift' and (np.linalg.norm(eef-self.target)<.025 or self.age>12):
            # Translate the hook beyond the cube while preserving the original orientation.
            red = self.cloud(obs,'red')
            tip = self.pocket(red) if len(red)>5 else self.grasp[:2]
            self.target = eef + np.array([self.cube[0]+.065-tip[0], self.cube[1]-tip[1],0])
            self.transition('place')
        elif self.stage == 'place' and (np.linalg.norm(eef-self.target)<.025 or self.age>17):
            self.target[2] = self.grasp[2]-.02; self.transition('lower')
        elif self.stage == 'lower' and (abs(eef[2]-self.target[2])<.015 or self.age>10):
            self.target = eef.copy(); self.target[0]-=.36; self.transition('pull')
        if self.stage == 'lower' and self.age < 8:
            red = self.cloud(obs,'red')
            blue = self.cloud(obs,'blue')
            if len(red)>10 and len(blue)>5:
                cube = np.median(blue,axis=0)
                error = cube[:2] + np.array([.065,0]) - self.pocket(red)
                self.target[:2] = eef[:2] + np.clip(error,-.04,.04)
        if self.stage == 'pull':
            blue = self.cloud(obs,'blue')
            if len(blue)>3:
                self.cube = np.median(blue,axis=0)
                self.debug['distance'] = float(np.linalg.norm(self.cube[:2]))
                if self.age>14 and np.linalg.norm(eef-self.target)<.025 and np.linalg.norm(self.cube[:2])>.57:
                    self.target=eef.copy(); self.target[2]+=.16; self.transition('lift')
        a[self.grip] = -1 if closed else 1
        s,e=self.arm
        a[s:s+3]=np.clip((self.target-eef)*12,-1,1)
        self.debug['eef_x']=float(eef[0]); self.debug['eef_y']=float(eef[1]); self.debug['eef_z']=float(eef[2])
        self.debug['target_x']=float(self.target[0]); self.debug['target_y']=float(self.target[1]); self.debug['target_z']=float(self.target[2])
        return a

    def log(self):
        return dict(self.debug,stage=self.stage)

def make_planner(spec):
    return Planner(spec)
