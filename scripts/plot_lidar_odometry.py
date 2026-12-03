"""Plot independent local trajectory segments from the evaluation JSON."""
import json
import os
from pathlib import Path
root=Path(__file__).resolve().parents[1]
cache=root/'outputs/matplotlib'; cache.mkdir(parents=True,exist_ok=True)
os.environ.setdefault('MPLCONFIGDIR',str(cache))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

data=json.loads((root/'docs/LIDAR_ODOMETRY_RESULTS.json').read_text(encoding='utf-8'))
fig,axes=plt.subplots(1,3,figsize=(12,4))
for ax,(name,scenario) in zip(axes,data['scenarios'].items()):
    for segment in sorted({r['segment'] for r in scenario['trajectory'] if r['segment'] is not None}):
        positions=[r['pose_local_from_scan'] for r in scenario['trajectory'] if r['segment']==segment and r['pose_local_from_scan'] is not None]
        ax.plot([p[0][3] for p in positions],[p[1][3] for p in positions],label=f'segment {segment}')
    ax.set_title(name); ax.set_xlabel('local x (m)'); ax.set_ylabel('local y (m)'); ax.axis('equal'); ax.legend()
fig.suptitle('Independent local segments; no cross-gap alignment')
fig.tight_layout(); output=root/'outputs/lidar_odometry.png'; output.parent.mkdir(parents=True,exist_ok=True); fig.savefig(output,dpi=150)
print(output)
