import numpy as np
from scipy import ndimage


def peg_pair(p, rgb, depth):
    r, g, b = rgb[:,:,0], rgb[:,:,1], rgb[:,:,2]
    white = (np.max(rgb,axis=2)-np.min(rgb,axis=2)<65) & (g>100) & (b>.95*r) & (depth>0)
    labels, count = ndimage.label(white)
    red = (r>100) & (r>1.65*g) & (g>40) & (b>.68*g) & (b<.65*r) & (depth>0)
    pairs = []
    for i in range(1,count+1):
        pts = p[labels==i]
        if len(pts)<5 or np.max(np.ptp(pts,axis=0))>.16:
            continue
        wc = np.median(pts,axis=0)
        nearby = red & (np.linalg.norm(p-wc,axis=2)<.13) & (np.abs(p[:,:,2]-wc[2])<.012)
        rl, rc = ndimage.label(nearby)
        for j in range(1,rc+1):
            rp = p[rl==j]
            if len(rp)<3:
                continue
            c = np.median(rp,axis=0)
            if .02<np.linalg.norm(c-wc)<.14:
                pairs.append((len(pts)+len(rp), c, wc))
    return max(pairs,key=lambda v:v[0]) if pairs else None
