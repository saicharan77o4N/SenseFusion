"""Plot LiDAR and reference motion in separately labeled frames."""
import json
import os
from pathlib import Path
root=Path(__file__).resolve().parents[1]; cache=root/'outputs/matplotlib'; cache.mkdir(parents=True,exist_ok=True)
os.environ.setdefault('MPLCONFIGDIR',str(cache))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

d=json.loads((root/'docs/IMU_MOTION_RESULTS.json').read_text(encoding='utf-8'))
fig=plt.figure(figsize=(10,5))
for i,(key,title) in enumerate((('lidar_local_trajectory','LiDAR local frame'),('reference_trajectory_separate_frame','Reference RS_C1 frame')),1):
    ax=fig.add_subplot(1,2,i,projection='3d'); a=np.asarray(d[key]['positions']); a=a-a[0]
    ax.plot(a[:,0],a[:,1],a[:,2]); ax.set_title(title); ax.set_xlabel('x (m)'); ax.set_ylabel('y (m)'); ax.set_zlabel('z (m)')
fig.suptitle('Separate frames; no reference alignment claimed'); fig.tight_layout()
output=root/'outputs/imu_lidar_motion.png'; fig.savefig(output,dpi=150); print(output)
