"""IMU-only causal orientation under LiDAR outage; labels are read after inference."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
from collections import Counter
import csv
from dataclasses import asdict
import json
import math
from pathlib import Path
import statistics
import sys
import time
import numpy as np

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.acquisition.mission_loader import build_pipeline
from src.navigation import NavigationHealthPipeline, NavigationFailureInjector, NavigationFailureInterval, NavigationFailureMode
from src.navigation.lidar_odometry import LidarOdometry, OdometryStatus
from src.navigation.imu_motion import ImuMotionEstimator, MotionStatus, load_extrinsic, lidar_pose_to_imu


def summary(values):
    return None if len(values)==0 else {'n':len(values),'min':float(np.min(values)),'median':float(np.median(values)),'p95':float(np.percentile(values,95)),'max':float(np.max(values))}


def path_stats(positions):
    xyz=np.asarray(positions,dtype=float)
    return {'count':len(xyz),'displacement_xyz_m':(xyz[-1]-xyz[0]).tolist(),
            'displacement_3d_m':float(np.linalg.norm(xyz[-1]-xyz[0])),
            'path_length_3d_m':float(np.linalg.norm(np.diff(xyz,axis=0),axis=1).sum()),'positions':xyz.tolist()}


def clean_replay(extrinsic):
    estimator=ImuMotionEstimator(); lidar=LidarOdometry(); statuses=Counter(); times=[]; anchors=0
    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions/newer_college_01.json')) as pipeline:
        while True:
            item=pipeline.read()
            if item is None: break
            start=time.perf_counter_ns(); result=estimator.consume(item); times.append((time.perf_counter_ns()-start)/1e6)
            statuses[result.state.status.value]+=1
            odom=lidar.process(item)
            if odom.status==OdometryStatus.ACCEPTED:
                estimator.anchor_lidar(odom,extrinsic,item.observation.timestamp_ns); anchors+=1
    return {'observations':sum(statuses.values()),'prediction_statuses':dict(statuses),'accepted_lidar_anchors':anchors,'imu_processing_ms':summary(times)}


def main():
    ext=load_extrinsic(ROOT/'data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
    interval=NavigationFailureInterval('lidar',NavigationFailureMode.UNAVAILABLE,2_000_000_000,4_000_000_000)
    injector=NavigationFailureInjector((interval,)); estimator=ImuMotionEstimator(); unanchored=ImuMotionEstimator(); lidar=LidarOdometry()
    records=[]; acc=[]; gyro=[]; sample_times=[]; integration_ms=[]; anchor_ms=[]; total_ms=[]; first_ns=None
    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions/newer_college_01.json'),injector=injector) as pipeline:
        while True:
            overall=time.perf_counter_ns(); item=pipeline.read()
            if item is None: break
            obs=item.observation; first_ns=obs.timestamp_ns-obs.relative_timestamp_ns
            for s in obs.imu_readings:
                acc.append(s.acceleration_m_s2); gyro.append(s.angular_velocity_rad_s); sample_times.append(s.timestamp_ns)
            t=time.perf_counter_ns(); prediction=estimator.consume(item); integration_ms.append((time.perf_counter_ns()-t)/1e6)
            free=unanchored.consume(item)
            odom=lidar.process(item)
            if odom.status == OdometryStatus.ACCEPTED:
                t=time.perf_counter_ns(); estimator.anchor_lidar(odom,ext,obs.timestamp_ns); anchor_ms.append((time.perf_counter_ns()-t)/1e6)
            total_ms.append((time.perf_counter_ns()-overall)/1e6)
            records.append({'timestamp_ns':obs.timestamp_ns,'relative_timestamp_ns':obs.relative_timestamp_ns,
                'lidar_status':odom.status.value,'lidar_segment':odom.segment,'prediction':asdict(prediction),'unanchored_status':free.state.status.value})
    clean=clean_replay(ext)
    # Evaluation-only: reference poses and previously produced clean LiDAR trajectory are opened after inference.
    baseline=json.loads((ROOT/'docs/LIDAR_ODOMETRY_RESULTS.json').read_text(encoding='utf-8'))['scenarios']['clean']['trajectory']
    baseline_by_time={r['timestamp_ns']:r for r in baseline if r['pose_local_from_scan'] is not None and r['segment']==0}
    errors=[]; outage=0; available=0
    for r in records:
        if not 2_000_000_000<=r['relative_timestamp_ns']<4_000_000_000: continue
        outage+=1; p=r['prediction']; rot=p['state']['rotation_world_from_imu']
        if p['state']['status']==MotionStatus.ORIENTATION_ONLY and rot is not None:
            available+=1; target=baseline_by_time.get(r['timestamp_ns'])
            if target is not None:
                target_r=lidar_pose_to_imu(np.asarray(target['pose_local_from_scan']),ext)[:3,:3]
                delta=np.asarray(rot).T@target_r
                errors.append({'timestamp_ns':r['timestamp_ns'],'horizon_ns':p['horizon_ns'],
                    'angular_error_rad':float(math.acos(np.clip((np.trace(delta)-1)/2,-1,1)))})
    lidar_positions=[np.asarray(x['pose_local_from_scan'])[:3,3].tolist() for x in baseline if x['pose_local_from_scan'] is not None and x['segment']==0]
    reference=[]
    with (ROOT/'data/trajectories/newer_college/reference/registered_poses.csv').open(newline='',encoding='utf-8-sig') as stream:
        for row in csv.DictReader(stream):
            stamp=int(row['#sec'])*1_000_000_000+int(row['nsec'])
            if stamp<first_ns: continue
            if stamp>records[-1]['timestamp_ns']: break
            reference.append([float(row[x]) for x in ('x','y','z')])
    acc=np.asarray(acc); gyro=np.asarray(gyro)
    result={'metadata':{'gravity_alignment':'unknown; translation abstained','bias':'configured zero; not estimated',
        'time_offset':'camera correction metadata not applied to IMU/LiDAR','extrinsic_source':ext.provenance,
        'imu_from_lidar':ext.imu_from_lidar.tolist(),'lidar_from_imu':ext.lidar_from_imu.tolist(),
        'reference_is_evaluation_only':True,'lidar_consistency_is_not_ground_truth':True},
        'imu_samples':len(acc),'acceleration_norm_m_s2':summary(np.linalg.norm(acc,axis=1)),
        'angular_speed_rad_s':summary(np.linalg.norm(gyro,axis=1)),
        'acceleration_mean_xyz_m_s2':np.mean(acc,axis=0).tolist(),'acceleration_std_xyz_m_s2':np.std(acc,axis=0).tolist(),
        'angular_velocity_mean_xyz_rad_s':np.mean(gyro,axis=0).tolist(),'angular_velocity_std_xyz_rad_s':np.std(gyro,axis=0).tolist(),
        'imu_sample_gap_ns':summary([b-a for a,b in zip(sample_times,sample_times[1:])]),
        'clean_replay':clean,'prediction_statuses':dict(Counter(r['prediction']['state']['status'] for r in records)),
        'unanchored_statuses':dict(Counter(r['unanchored_status'] for r in records)),
        'outage':{'interval_ns':[2_000_000_000,4_000_000_000],'observations':outage,'orientation_predictions':available,
                  'angular_consistency_rad':summary([x['angular_error_rad'] for x in errors]),'comparisons':errors,
                  'translation_predictions':sum(r['prediction']['state']['position_m'] is not None for r in records if 2_000_000_000<=r['relative_timestamp_ns']<4_000_000_000)},
        'imu_processing_ms':summary(integration_ms),'anchor_processing_ms':summary(anchor_ms),'pipeline_observation_ms':summary(total_ms),
        'lidar_local_trajectory':path_stats(lidar_positions),'reference_trajectory_separate_frame':path_stats(reference),'records':records}
    output=ROOT/'docs/IMU_MOTION_CORRECTED_RESULTS.json'; output.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print('wrote',output,'samples',len(acc),'outage',result['outage'],'imu_ms',result['imu_processing_ms'],flush=True)
    print('lidar', {k:v for k,v in result['lidar_local_trajectory'].items() if k!='positions'},'reference',{k:v for k,v in result['reference_trajectory_separate_frame'].items() if k!='positions'})


if __name__=='__main__': main()
