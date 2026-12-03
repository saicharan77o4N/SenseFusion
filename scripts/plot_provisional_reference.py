"""Plot each provisional reference-frame hypothesis without fitted alignment."""
import os
from pathlib import Path
import json
root=Path(__file__).resolve().parents[1]; cache=root/'outputs/matplotlib';cache.mkdir(parents=True,exist_ok=True)
os.environ.setdefault('MPLCONFIGDIR',str(cache))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

d=json.loads((root/'docs/PROVISIONAL_REFERENCE_RESULTS.json').read_text(encoding='utf-8'))
fig=plt.figure(figsize=(12,5))
for i,(name,m) in enumerate(d['hypotheses'].items(),1):
    ax=fig.add_subplot(1,2,i,projection='3d')
    for key,label in (('reference_positions','nominal reference LiDAR'),('aligned_positions','estimated LiDAR')):
        a=np.asarray(m[key]); a-=np.asarray(m['reference_positions'])[0]; ax.plot(a[:,0],a[:,1],a[:,2],label=label)
    ax.set_title(name+' (provisional)'); ax.set_xlabel('x (m)'); ax.set_ylabel('y (m)'); ax.set_zlabel('z (m)'); ax.legend()
fig.tight_layout(); out=root/'outputs/provisional_reference_trajectory.png';fig.savefig(out,dpi=150);print(out)
