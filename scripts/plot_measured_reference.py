"""Plot provisional measured-chain reference and estimated trajectory."""
import json
import os
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('MPLCONFIGDIR',str(ROOT/'outputs/matplotlib'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

metrics=json.loads((ROOT/'docs/MEASURED_REFERENCE_RESULTS.json').read_text(encoding='utf-8'))['metrics']
origin=np.asarray(metrics['reference_positions'][0])
fig=plt.figure(figsize=(8,6)); ax=fig.add_subplot(111,projection='3d')
for key,label in (('reference_positions','measured-chain reference (provisional)'),('aligned_positions','estimated LiDAR')):
    p=np.asarray(metrics[key])-origin; ax.plot(p[:,0],p[:,1],p[:,2],label=label)
ax.set(xlabel='x (m)',ylabel='y (m)',zlabel='z (m)',title='Measured-chain reference hypothesis')
ax.legend(); fig.tight_layout()
out=ROOT/'outputs/measured_reference_trajectory.png'; fig.savefig(out,dpi=150); print(out)
