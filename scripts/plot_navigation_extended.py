"""Plot baseline and finer-voxel trajectories against conditional reference."""
import json
import os
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('MPLCONFIGDIR',str(ROOT/'outputs/matplotlib'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

d=json.loads((ROOT/'docs/NAVIGATION_EXTENDED_RESULTS.json').read_text(encoding='utf-8'))
fig=plt.figure(figsize=(12,5))
for i,name in enumerate(('baseline','finer_voxel'),1):
    m=d[name]['conditional_reference']['metrics']; origin=np.asarray(m['reference_positions'][0])
    ax=fig.add_subplot(1,2,i,projection='3d')
    for key,label in (('reference_positions','conditional reference'),('aligned_positions','estimated LiDAR')):
        p=np.asarray(m[key])-origin;ax.plot(p[:,0],p[:,1],p[:,2],label=label)
    ax.set(title=name+' (provisional)',xlabel='x (m)',ylabel='y (m)',zlabel='z (m)');ax.legend()
fig.tight_layout();out=ROOT/'outputs/navigation_extended_trajectory.png';fig.savefig(out,dpi=150);print(out)
