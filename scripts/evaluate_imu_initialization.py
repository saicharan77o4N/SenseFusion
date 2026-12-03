"""Causal stationary gates on recorded data and labeled synthetic outage demonstration."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
from collections import Counter
from dataclasses import asdict
import json
import csv
import math
from pathlib import Path
import statistics
import sys
import time
from types import SimpleNamespace
import numpy as np

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.acquisition.imu_sensor import ImuReading
from src.acquisition.mission_loader import build_pipeline
from src.navigation import NavigationHealthPipeline
from src.navigation.lidar_odometry import LidarOdometry, OdometryStatus
from src.navigation.imu_motion import ImuMotionEstimator, load_extrinsic, lidar_pose_to_imu, so3_exp
from src.navigation.imu_initialization import StationaryInitializer, velocity_from_poses
from src.sensor_health import Eligibility


def recorded(ext):
    initializer=StationaryInitializer(ext); lidar=LidarOdometry(); reports=[]; design=[]; times=[]; observations=0; poses=[]
    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions/newer_college_01.json')) as pipeline:
        while True:
            item=pipeline.read()
            if item is None: break
            obs=item.observation; odom=lidar.process(item); start=time.perf_counter_ns()
            report=initializer.observe(item,odom); times.append((time.perf_counter_ns()-start)/1e6); observations+=1
            if report.metrics.get('imu_speed_m_s') is not None:
                reports.append({'relative_timestamp_ns':obs.relative_timestamp_ns,'ready':report.ready,'reasons':report.reasons,'metrics':report.metrics})
            if odom.status==OdometryStatus.ACCEPTED:
                converted=lidar_pose_to_imu(odom.local_pose,ext); r=converted[:3,:3]
                design.append(np.hstack((np.eye(3),-r)))
                poses.append((obs.relative_timestamp_ns,obs.timestamp_ns,odom.segment,converted[:3,3].copy()))
    a=np.vstack(design); singular=np.linalg.svd(a,compute_uv=False)
    condition=float(singular[0]/singular[-1]) if singular[-1]>1e-12 else None
    history=[p for p in poses if p[0]<2_000_000_000][-8:]
    v,spread=velocity_from_poses([(p[1],p[3]) for p in history]); anchor=history[-1]
    comparisons=[]
    for relative,stamp,segment,truth in poses:
        horizon=(stamp-anchor[1])/1e9
        if relative>=2_000_000_000 and 0<horizon<=.5 and segment==anchor[2]:
            prediction=anchor[3]+v*horizon
            comparisons.append({'timestamp_ns':stamp,'horizon_s':horizon,'constant_velocity_lidar_consistency_m':float(np.linalg.norm(prediction-truth))})
    return {'observations':observations,'candidate_windows':len(reports),'ready_windows':sum(x['ready'] for x in reports),
        'gate_counts':dict(Counter(reason for x in reports for reason in x['reasons'])),
        'best_minima':{key:min(x['metrics'][key] for x in reports) for key in ('gyro_mean_norm_rad_s','gyro_std_norm_rad_s','accel_std_norm_m_s2','imu_speed_m_s','velocity_inconsistency_m_s','max_lidar_angular_speed_rad_s')},
        'windows':reports,'observability':{'description':'SVD of [I,-R_world_imu] for gravity and constant accelerometer bias; ignores other errors and does not estimate parameters.',
            'singular_values':singular.tolist(),'condition_number':condition,'sample_count':len(design)},
        'withheld_lidar_constant_velocity':{'description':'Post-hoc 0.5 s outage check; fit eight earlier poses only, withheld targets never enter the predictor. Not independent ground truth.',
            'prior_pose_count':len(history),'velocity_imu_m_s':v.tolist(),'velocity_inconsistency_m_s':spread,
            'passes_initializer_velocity_gate':bool(spread<=initializer.config['max_velocity_inconsistency_m_s']),'comparisons':comparisons,
            'imu_position_available':False},
        'initialization_latency_ms':{'median':statistics.median(times),'p95':float(np.percentile(times,95))}}


def synthetic_item(decision_ns,previous_ns,samples,pose,ext):
    rel=SimpleNamespace(eligibility=Eligibility.ELIGIBLE,effective_score=1.)
    sensors=(SimpleNamespace(modality='imu',decision_timestamp_ns=decision_ns,sensor_id='ouster_imu',reliability=rel),
             SimpleNamespace(modality='lidar',decision_timestamp_ns=decision_ns,sensor_id='lidar',reliability=rel))
    obs=SimpleNamespace(timestamp_ns=decision_ns,relative_timestamp_ns=decision_ns,previous_scan_timestamp_ns=previous_ns,
                        imu_availability='available',imu_readings=tuple(samples))
    item=SimpleNamespace(observation=obs,health=SimpleNamespace(timestamp_ns=decision_ns,sensors=sensors))
    reg=SimpleNamespace(status='accepted',fitness=.99,inlier_rmse_m=.01,source_timestamp_ns=decision_ns,target_timestamp_ns=previous_ns,source_sensor_id='lidar',target_sensor_id='lidar')
    odom=SimpleNamespace(status=OdometryStatus.ACCEPTED,continuity=True,timestamp_ns=decision_ns,frame='os1_lidar',
        sensor_id='lidar',local_pose=pose,registration=reg,sensor_reliability=1.,segment=0)
    return item,odom


def synthetic(ext):
    gyro_bias=np.array([.005,-.003,.002]); accel_bias=np.array([.02,-.01,.03]); gravity=np.array([0.,0.,-9.80665])
    init=StationaryInitializer(ext,overrides={'accelerometer_bias_m_s2':accel_bias.tolist(),'accelerometer_bias_provenance':'synthetic known bias'})
    engine=ImuMotionEstimator(); report=None
    # World-from-IMU is identity at rest; world-from-LiDAR includes the lever arm.
    pose=ext.imu_from_lidar.copy()
    for step in range(1,12):
        now=step*100_000_000; previous=now-100_000_000
        samples=[ImuReading(t,t,tuple(gyro_bias),tuple(-gravity+accel_bias),'ouster_imu') for t in range(previous+10_000_000,now+1,10_000_000)]
        item,odom=synthetic_item(now,previous,samples,pose,ext); report=init.observe(item,odom)
    if not report.ready: raise RuntimeError('Synthetic initialization failed: '+str(report.reasons))
    init.initialize_estimator(engine,report)
    start=report.timestamp_ns; acceleration=np.array([1.,.2,0.]); omega=np.array([0.,0.,.1]); rows=[]; durations=[]
    for step in range(1,6):
        now=start+step*100_000_000; previous=now-100_000_000; samples=[]
        for t in range(previous+10_000_000,now+1,10_000_000):
            elapsed=(t-start)/1e9; r=so3_exp(omega*elapsed)
            force=r.T@(acceleration-gravity)+accel_bias
            samples.append(ImuReading(t,t,tuple(omega+gyro_bias),tuple(force),'ouster_imu'))
        item,_=synthetic_item(now,previous,samples,pose,ext)
        begin=time.perf_counter_ns(); pred=engine.consume(item); durations.append((time.perf_counter_ns()-begin)/1e6)
        elapsed=(now-start)/1e9; truth=.5*acceleration*elapsed**2; r_truth=so3_exp(omega*elapsed)
        estimated=np.asarray(pred.state.position_m); rotation=np.asarray(pred.state.rotation_world_from_imu)
        # This noiseless synthetic LiDAR pose is withheld until after IMU prediction.
        true_imu_pose=np.eye(4); true_imu_pose[:3,:3]=r_truth; true_imu_pose[:3,3]=truth
        withheld_lidar=true_imu_pose@ext.imu_from_lidar
        withheld_imu=lidar_pose_to_imu(withheld_lidar,ext)
        cv=np.asarray(report.position_imu_m)+np.asarray(report.velocity_imu_m_s)*elapsed
        relative=rotation.T@r_truth
        rows.append({'horizon_s':elapsed,'status':pred.state.status.value,'truth_position_m':truth.tolist(),
            'imu_position_error_m':float(np.linalg.norm(estimated-truth)),'constant_velocity_error_m':float(np.linalg.norm(cv-truth)),
            'imu_orientation_error_rad':float(math.acos(np.clip((np.trace(relative)-1)/2,-1,1))),
            'withheld_synthetic_lidar_position_m':withheld_imu[:3,3].tolist(),
            'constant_orientation_error_rad':float(np.linalg.norm(omega)*elapsed),'position_uncertainty_m':pred.state.position_uncertainty,
            'orientation_uncertainty_rad':pred.state.orientation_uncertainty})
    return {'description':'Synthetic stationary initializer followed by known constant acceleration and rotation; known accelerometer bias is supplied as a prior.',
            'initialization':asdict(report),'known_gyro_bias_rad_s':gyro_bias.tolist(),'known_accelerometer_bias_m_s2':accel_bias.tolist(),
            'outage_predictions':rows,'processing_ms':{'median':statistics.median(durations),'max':max(durations)}}


def main():
    ext=load_extrinsic(ROOT/'data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
    recorded_result=recorded(ext); synthetic_result=synthetic(ext)
    # Evaluation-only inspection after all recorded inference has finished.
    trajectory=json.loads((ROOT/'docs/LIDAR_ODOMETRY_RESULTS.json').read_text(encoding='utf-8'))['scenarios']['clean']['trajectory']
    lidar_times={row['timestamp_ns'] for row in trajectory}
    reference_times=set()
    with (ROOT/'data/trajectories/newer_college/reference/registered_poses.csv').open(newline='',encoding='utf-8-sig') as stream:
        for row in csv.DictReader(stream):
            stamp=int(row['#sec'])*1_000_000_000+int(row['nsec'])
            if stamp in lidar_times: reference_times.add(stamp)
    with (ROOT/'data/trajectories/newer_college/time_offsets/time_offsets.csv').open(newline='',encoding='utf-8-sig') as stream:
        offset=next(csv.DictReader(stream)); first_offset=int(offset['#sec'])*1_000_000_000+int(offset['nsec'])
    result={'calibration':{'status':'reference_to_lidar_unverified','camera_offset_rule':'camera_corrected=camera-time_offset',
        'note':'Measured camera–Ouster IMU calibration recovered; reference export frames and timing and scan coordinate conventions remain subject to verification.',
        'reference_timestamps_exactly_matching_lidar':len(reference_times),'lidar_timestamp_count':len(lidar_times),
        'first_camera_offset_row_relative_to_first_lidar_ns':first_offset-min(lidar_times),
        'reference_aligned_errors':None},
        'recorded':recorded_result,'synthetic':synthetic_result}
    out=ROOT/'docs/IMU_INITIALIZATION_CORRECTED_RESULTS.json'; out.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print('wrote',out,'recorded', {k:v for k,v in result['recorded'].items() if k!='windows'},'synthetic',result['synthetic']['outage_predictions'],flush=True)


if __name__=='__main__': main()
