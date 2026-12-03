"""Bounded recorded experiment; reference poses are read only after inference."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
from collections import Counter
import json
import math
from pathlib import Path
import statistics
import sys
import time
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.acquisition.mission_loader import build_pipeline
from src.navigation import NavigationHealthPipeline,NavigationFailureInjector,NavigationFailureInterval,NavigationFailureMode
from src.navigation.lidar_odometry import LidarOdometry,OdometryStatus
from src.navigation.imu_motion import ImuMotionEstimator,MotionStatus,load_extrinsic,lidar_pose_to_imu
from src.navigation.imu_initialization import StationaryInitializer
from scripts.provisional_reference_evaluation import trajectory_metrics,load_reference
from scripts.evaluate_measured_reference import measured_chain
from scripts.verify_recovered_calibration import verify

MISSION=ROOT/'config/missions/newer_college_extended_12_23.json'

def stats(values):
    return None if not values else {'n':len(values),'median':float(np.median(values)),'p95':float(np.percentile(values,95))}

def log_rotation(r):
    angle=math.acos(float(np.clip((np.trace(r)-1)/2,-1,1)))
    v=np.array([r[2,1]-r[1,2],r[0,2]-r[2,0],r[1,0]-r[0,1]])
    return v*.5 if angle<1e-8 else v*(angle/(2*math.sin(angle)))

def run(items,ext,voxel):
    engine=LidarOdometry(overrides={} if voxel is None else {'voxel_size_m':voxel})
    init=StationaryInitializer(ext); rows=[]; reasons=Counter(); windows=0; ready=0; previous=None; angular=[]; durations=[]
    for item in items:
        start=time.perf_counter_ns(); odom=engine.process(item); durations.append((time.perf_counter_ns()-start)/1e6)
        report=init.observe(item,odom); reasons.update(report.reasons)
        if 'gyro_mean_norm_rad_s' in report.metrics: windows+=1;ready+=int(report.ready)
        obs=item.observation
        if previous is not None and odom.status==OdometryStatus.ACCEPTED and odom.continuity and odom.segment==previous.segment and obs.imu_readings:
            p=lidar_pose_to_imu(previous.local_pose,ext); q=lidar_pose_to_imu(odom.local_pose,ext)
            dt=(odom.timestamp_ns-previous.timestamp_ns)/1e9
            gyro=np.mean([s.angular_velocity_rad_s for s in obs.imu_readings],axis=0)
            lidar_rate=log_rotation(p[:3,:3].T@q[:3,:3])/dt
            angular.append({'timestamp_ns':odom.timestamp_ns,'relative_s':obs.relative_timestamp_ns/1e9,'gyro_rad_s':gyro.tolist(),
                            'lidar_average_rate_rad_s':lidar_rate.tolist(),'gyro_minus_lidar_rate_rad_s':(gyro-lidar_rate).tolist(),
                            'imu_samples':len(obs.imu_readings),'dt_s':dt})
        previous=odom if odom.local_pose is not None else None
        reg=odom.registration
        rows.append({'timestamp_ns':odom.timestamp_ns,'status':odom.status.value,'segment':odom.segment,
                     'pose':None if odom.local_pose is None else odom.local_pose.tolist(),
                     'fitness':None if reg is None else reg.fitness,'rmse_m':None if reg is None else reg.inlier_rmse_m,
                     'preprocess_ms':None if odom.preprocessing is None else odom.preprocessing.latency_ms,
                     'registration_ms':None if reg is None else reg.latency_ms,'reason':odom.reason})
    early=[x for x in angular if x['relative_s']<=2.9]; late=[x for x in angular if x['relative_s']>2.9]
    def avg(group,key):return None if not group else np.mean([x[key] for x in group],axis=0).tolist()
    return {'config':engine.config,'statuses':dict(Counter(x['status'] for x in rows)),
            'initialization':{'candidate_windows':windows,'ready_windows':ready,'reason_counts':dict(reasons)},
            'latency_ms':stats(durations),'preprocess_ms':stats([x['preprocess_ms'] for x in rows if x['preprocess_ms'] is not None]),
            'registration_ms':stats([x['registration_ms'] for x in rows if x['registration_ms'] is not None]),
            'fitness':stats([x['fitness'] for x in rows if x['fitness'] is not None]),'rmse_m':stats([x['rmse_m'] for x in rows if x['rmse_m'] is not None]),
            'angular_comparison':{'description':'Pairwise mean gyro minus LiDAR relative rotation rate; descriptive only, not a calibrated bias estimate.',
                 'early_n':len(early),'late_n':len(late),'early_gyro_mean':avg(early,'gyro_rad_s'),
                 'early_lidar_rate_mean':avg(early,'lidar_average_rate_rad_s'),'early_residual_mean':avg(early,'gyro_minus_lidar_rate_rad_s'),
                 'late_residual_mean':avg(late,'gyro_minus_lidar_rate_rad_s'),'pairs':angular},'trajectory':rows}

def interruption(ext,baseline):
    injector=NavigationFailureInjector((NavigationFailureInterval('lidar',NavigationFailureMode.UNAVAILABLE,4_000_000_000,6_000_000_000),))
    lidar=LidarOdometry(); imu=ImuMotionEstimator(); rows=[]
    with NavigationHealthPipeline(build_pipeline(MISSION),injector=injector) as pipe:
        while (item:=pipe.read()) is not None:
            obs=item.observation; pred=imu.consume(item); result=lidar.process(item)
            if result.status==OdometryStatus.ACCEPTED: imu.anchor_lidar(result,ext,obs.timestamp_ns)
            if 4_000_000_000<=obs.relative_timestamp_ns<6_000_000_000:
                rows.append({'timestamp_ns':obs.timestamp_ns,'status':pred.state.status.value,'horizon_ns':pred.horizon_ns,
                             'rotation':pred.state.rotation_world_from_imu,'position':pred.state.position_m})
    clean={r['timestamp_ns']:r for r in baseline['trajectory'] if r['pose'] is not None and r['segment']==0}
    errors=[]
    for row in rows:
        if row['rotation'] is None or row['timestamp_ns'] not in clean:continue
        expected=lidar_pose_to_imu(np.asarray(clean[row['timestamp_ns']]['pose']),ext)[:3,:3]
        delta=np.asarray(row['rotation']).T@expected
        errors.append(float(math.acos(float(np.clip((np.trace(delta)-1)/2,-1,1)))))
    return {'interval_relative_s':[4,6],'decisions':len(rows),'statuses':dict(Counter(x['status'] for x in rows)),
            'translation_predictions':sum(x['position'] is not None for x in rows),'orientation_consistency_rad':stats(errors),'rows':rows}

def main():
    ext=load_extrinsic(ROOT/'data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
    items=[]
    with NavigationHealthPipeline(build_pipeline(MISSION,deep=True)) as pipe:
        while (item:=pipe.read()) is not None: items.append(item)
    timestamps=[x.observation.timestamp_ns for x in items]
    imu_count=0; maximum_gap=0
    if len(items)!=109 or any(a>=b for a,b in zip(timestamps,timestamps[1:])): raise ValueError('Unexpected LiDAR timestamps')
    for item in items[1:]:
        obs=item.observation; previous=obs.previous_scan_timestamp_ns
        samples=[s.timestamp_ns for s in obs.imu_readings]
        if previous is None or any(not previous<t<=obs.timestamp_ns for t in samples) or any(a>=b for a,b in zip(samples,samples[1:])):
            raise ValueError('Invalid causal IMU batch')
        imu_count+=len(samples)
        if len(samples)>1: maximum_gap=max(maximum_gap,max(b-a for a,b in zip(samples,samples[1:])))
    baseline=run(items,ext,None); fine=run(items,ext,.15); outage=interruption(ext,baseline)
    # Evaluation-only reference load occurs after both odometry runs and interruption replay.
    reference=load_reference(ROOT/'data/trajectories/newer_college/reference/registered_poses.csv')
    camera_lidar=measured_chain(verify()['T_cam0_imu'],ext.imu_from_lidar)
    for result in (baseline,fine):
        rows=[r for r in result['trajectory'] if r['pose'] is not None and r['segment']==0 and r['timestamp_ns'] in reference]
        result['conditional_reference']={'matched':len(rows),'metrics':trajectory_metrics([reference[r['timestamp_ns']]@camera_lidar for r in rows],[np.asarray(r['pose']) for r in rows]) if len(rows)>=2 else None,
             'warning':'Conditional world-from-cam0 hypothesis; timing/frame unresolved; reference is LiDAR map-derived.'}
    out={'dataset':'Newer College original 2020, 12–23s; separate experiment','observations':len(items),
         'synchronization':{'first_scan_ns':timestamps[0],'last_scan_ns':timestamps[-1],'imu_samples_in_causal_batches':imu_count,
                            'max_internal_imu_gap_ns':maximum_gap,'reference_exact_matches':sum(t in reference for t in timestamps),
                            'timestamps_are_integer_ns':True},
         'baseline':baseline,'finer_voxel':fine,'interruption':outage,
         'limitations':['Gyro–LiDAR residuals do not distinguish bias from registration error, deskew error and timing mismatch.',
                        'Accelerometer bias not known; no recorded translation initialization.','Reference is never an inference input.']}
    path=ROOT/'docs/NAVIGATION_EXTENDED_RESULTS.json';path.write_text(json.dumps(out,indent=2,allow_nan=False),encoding='utf-8')
    for name in ('baseline','finer_voxel'):
        a=out[name]; m=a['conditional_reference']['metrics']; print(name,'statuses',a['statuses'],'initialization',a['initialization'],'latency',a['latency_ms'],'fitness',a['fitness'],'rmse',a['rmse_m'],'reference',{k:v for k,v in m.items() if not k.endswith('_positions')},flush=True)
    print('outage', {k:v for k,v in outage.items() if k!='rows'},flush=True)

if __name__=='__main__':main()
