"""Step 32C.2: recorded feasibility and controlled synthetic correction."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
from collections import Counter
import json
import math
from pathlib import Path
import sys
import time
from types import SimpleNamespace as N

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.mission_loader import build_pipeline
from src.navigation.adaptive_navigation import AdaptiveNavigationEngine
from src.navigation.health import NavigationHealthPipeline
from src.navigation.imu_motion import LidarImuExtrinsic, MotionStatus, so3_exp
from src.navigation.lidar_odometry import OdometryStatus
from src.sensor_health import Eligibility


def stats(values):
    return None if not values else {'median':float(np.median(values)),'p95':float(np.percentile(values,95)),'max':float(max(values))}


def recorded(mission):
    engine=AdaptiveNavigationEngine(); reasons=Counter(); modes=Counter(); timings=[]
    count=distinct=aligned=corrected=with_gps=0
    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions'/mission)) as pipeline:
        while (item:=pipeline.read()) is not None:
            begin=time.perf_counter_ns(); decision=engine.process(item); timings.append((time.perf_counter_ns()-begin)/1e6)
            count+=1; distinct+=int(decision.gps_is_distinct); aligned+=int(engine.aligner.alignment is not None)
            corrected+=int(decision.state.position_kind=='corrected'); with_gps+=int(decision.gps_observation is not None)
            modes[decision.mode.value]+=1; reasons[engine.aligner.reason]+=1
    return {'mission':mission,'observations':count,'eligible_gps_observations':with_gps,'distinct_gps':distinct,
            'alignment_available_observations':aligned,'corrected_observations':corrected,
            'alignment_reasons':dict(reasons),'modes':dict(modes),'engine_latency_ms':stats(timings),
            'sensor_origin_compatibility':'unverified' if with_gps else 'no_gps','alignment_rmse_m':None,'transform_error':None,
            'position_rmse_m':None,'note':'Recorded sensor-origin relationship is unverified or GPS is absent; no reference poses are used.'}


class SyntheticImu:
    def consume(self,item): return N(state=N(status=MotionStatus.UNAVAILABLE))
    def anchor_lidar(self,*args): pass


class SyntheticOdometry:
    def __init__(self): self.pose=None; self.index=0
    def process(self,item):
        return N(status=OdometryStatus.INITIALIZED if self.index==0 else OdometryStatus.ACCEPTED,
                 continuity=self.index>0,timestamp_ns=item.observation.timestamp_ns,segment=0,
                 frame='os1_lidar',local_pose=self.pose,registration=N(inlier_rmse_m=.01))


def sensor(modality,now,stamp,eligible,score=1.):
    return N(modality=modality,decision_timestamp_ns=now,measurement_timestamp_ns=stamp,
             reliability=N(eligibility=Eligibility.ELIGIBLE if eligible else Eligibility.INELIGIBLE,
                           effective_score=score if eligible else 0.))


def synthetic():
    rng=np.random.default_rng(3202); rotation=so3_exp((.1,-.15,.5)); translation=np.array((5.,-3.,2.))
    odom=SyntheticOdometry(); engine=AdaptiveNavigationEngine(odometry=odom,imu=SyntheticImu(),
        extrinsic=LidarImuExtrinsic(np.eye(4),np.eye(4),'synthetic'),gps_lidar_origins_compatible=True)
    rows=[]; timings=[]; reading=None; previous_offset=np.zeros(3); align=None
    for i in range(160):
        t=i*.1; stamp=1_000_000_000+i*100_000_000
        truth=np.array((.35*t,1.5*math.sin(.45*t),.3*math.sin(.25*t)))
        drift=np.array((.045*t,-.02*t,.01*t)); lidar=truth+drift
        odom.index=i; odom.pose=np.eye(4); odom.pose[:3,3]=lidar
        outage=65<=i<105; gps_new=(i%5==0 and not outage)
        if outage: selection=None
        else:
            if gps_new:
                measurement=rotation@truth+translation+rng.normal(0,.05,3)
                reading=N(measurement_id='synthetic_'+str(i),timestamp_ns=stamp,position_m=tuple(measurement),
                          horizontal_std_m=.05,vertical_std_m=.05,coordinate_frame='synthetic_gps')
            selection=None if reading is None else N(reading=reading,age_ns=stamp-reading.timestamp_ns,state='new' if gps_new else 'previous')
        gps_stamp=None if selection is None else reading.timestamp_ns
        item=N(observation=N(timestamp_ns=stamp,gps=selection),health=N(timestamp_ns=stamp,sensors=(
            sensor('gps',stamp,gps_stamp,selection is not None),sensor('lidar',stamp,stamp,True),sensor('imu',stamp,stamp,False))))
        begin=time.perf_counter_ns(); result=engine.process(item); timings.append((time.perf_counter_ns()-begin)/1e6)
        offset=engine.position_correction.copy(); step=float(np.linalg.norm(offset-previous_offset)); previous_offset=offset.copy()
        if engine.aligner.alignment is not None and align is None: align=engine.aligner.alignment
        output=None if result.state.position_m is None or result.state.position_frame!='lidar_segment_0' else np.asarray(result.state.position_m)
        rows.append({'index':i,'time_s':t,'gps_new':gps_new,'gps_interrupted':outage,'gps_distinct':result.gps_is_distinct,
            'alignment_available':engine.aligner.alignment is not None,'continuity':result.state.continuity,
            'lidar_position_m':lidar.tolist(),'truth_position_m':truth.tolist(),
            'corrected_position_m':None if output is None else output.tolist(),
            'correction_m':offset.tolist(),'correction_step_m':step,'reasons':list(result.reasons)})
    errors=[(np.linalg.norm(np.asarray(row['lidar_position_m'])-row['truth_position_m']),
             np.linalg.norm(np.asarray(row['corrected_position_m'])-row['truth_position_m']))
            for row in rows if row['corrected_position_m'] is not None]
    rot_error=None if align is None else float(math.acos(float(np.clip((np.trace(align.rotation.T@rotation)-1)/2,-1,1))))
    retained=[r for r in rows if not r['gps_new']]; outage_rows=[r for r in rows if r['gps_interrupted']]
    assert all(r['correction_step_m']<=.05+1e-12 for r in rows), 'correction exceeded its per-measurement limit'
    assert all(r['correction_step_m']<1e-12 for r in retained), 'correction changed without a distinct GPS measurement'
    assert len(outage_rows)==40 and all(r['continuity'] and r['corrected_position_m'] is not None for r in outage_rows), 'position continuity failed during GPS outage'
    assert rows[105]['gps_new'] and rows[105]['correction_step_m']>1e-12 and rows[105]['continuity'], 'GPS restoration did not resume gradual correction'
    return {'description':'Deterministic 3D trajectory; co-located origins, 0.05 m Gaussian GPS noise, linearly accumulating LiDAR drift; GPS every 0.5 s, scan decisions every 0.1 s.',
        'seed':3202,'observations':len(rows),'outage_indices':[65,105],'alignment_available_observations':sum(r['alignment_available'] for r in rows),
        'first_alignment_index':next((r['index'] for r in rows if r['alignment_available']),None),
        'alignment_rmse_m':None if align is None else align.rmse_m,'alignment_correspondences':None if align is None else align.count,
        'rotation_error_rad':rot_error,'translation_error_m':None if align is None else float(np.linalg.norm(align.translation-translation)),
        'position_comparison_count':len(errors),'lidar_only_rmse_m':float(np.sqrt(np.mean([e[0]**2 for e in errors]))),
        'corrected_rmse_m':float(np.sqrt(np.mean([e[1]**2 for e in errors]))),
        'max_correction_offset_m':max(float(np.linalg.norm(r['correction_m'])) for r in rows),
        'max_correction_step_m':max(r['correction_step_m'] for r in rows),
        'non_new_gps_correction_changes':sum(r['correction_step_m']>1e-12 for r in retained),
        'outage_correction_changes':sum(r['correction_step_m']>1e-12 for r in outage_rows),
        'outage_continuous_positions':sum(r['continuity'] for r in outage_rows),
        'outage_positions':sum(r['corrected_position_m'] is not None for r in outage_rows),
        'restoration_correction_step_m':rows[105]['correction_step_m'],
        'restoration_continuity':rows[105]['continuity'],
        'engine_latency_ms':stats(timings),'rows':rows}


def main():
    result={'recorded':[recorded('newer_college_01.json'),recorded('newer_college_extended_12_23.json')],
            'synthetic':synthetic(),'limitations':['Recorded origin compatibility is not assumed; no reference poses are read.',
            'Synthetic truth is used only to generate inputs and score outputs after each engine decision.',
            'Position uncertainty and alignment gates are provisional; one synthetic trajectory is not general validation.']}
    path=ROOT/'docs/GPS_LIDAR_ALIGNMENT_RESULTS.json'
    path.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps({'recorded':result['recorded'],'synthetic':{k:v for k,v in result['synthetic'].items() if k!='rows'}},indent=2))


if __name__=='__main__': main()
