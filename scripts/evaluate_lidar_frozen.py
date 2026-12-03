"""Controlled frozen-content replay; original scan arrays remain untouched."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from scripts.evaluate_lidar_odometry import read_scans, run
from src.navigation.health import NavigationHealthMonitor, MonitoredNavigationObservation


def fingerprint(xyz): return hashlib.blake2b(np.ascontiguousarray(xyz).view(np.uint8),digest_size=16).hexdigest()


def main():
    items,_=read_scans(); originals=[fingerprint(item.observation.lidar.xyz) for item in items]
    health=NavigationHealthMonitor(); transformed=[]; anchor=None; stability=[]
    for item in items:
        obs=item.observation; relative=obs.relative_timestamp_ns
        if relative<2_000_000_000:
            anchor=obs.lidar.xyz.copy()
        if 2_000_000_000<=relative<4_000_000_000:
            frozen=anchor.copy(); frozen.flags.writeable=False
            obs=replace(obs,lidar=replace(obs.lidar,xyz=frozen))
        report=health.assess(obs)
        stability.append(next(s.temporal_stability.value for s in report.sensors if s.modality=='lidar'))
        transformed.append(MonitoredNavigationObservation(obs,report))
    result=run(transformed,with_trajectory=True)
    out={'description':'Previous real scan content copied into distinct advancing scan timestamps during [2,4) s; evaluation stimulus only.',
         'original_arrays_unchanged':all(fingerprint(item.observation.lidar.xyz)==digest for item,digest in zip(items,originals)),
         'frozen_interval_ns':[2_000_000_000,4_000_000_000],
         'temporal_degraded_count':sum(x=='degraded' for x in stability),'result':result}
    path=ROOT/'docs/LIDAR_FROZEN_RESULTS.json'; path.write_text(json.dumps(out,indent=2,allow_nan=False),encoding='utf-8')
    print('wrote',path,'statuses',result['statuses'],'degraded',out['temporal_degraded_count'],'source_unchanged',out['original_arrays_unchanged'])


if __name__=='__main__': main()
