"""Causal moving-initializer evaluation; references are scoring-only."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
from collections import Counter
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
import sys
import time
from types import SimpleNamespace as N
import numpy as np

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.acquisition.imu_sensor import ImuReading
from src.navigation.health import MonitoredNavigationObservation
from src.navigation.lidar_odometry import LidarOdometry, OdometryStatus
from src.navigation.imu_motion import ImuMotionEstimator, MotionStatus, lidar_pose_to_imu, load_extrinsic, so3_exp
from src.navigation.imu_icp import gyro_icp_initial_transform
from src.navigation.moving_imu_initialization import MovingImuInitializer
from scripts.evaluate_imu_icp import load_items
from scripts.evaluate_imu_initialization import synthetic_item
from scripts.provisional_reference_evaluation import load_reference
from scripts.verify_recovered_calibration import verify


def finite(value):
    if isinstance(value,dict): return {k:finite(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)): return [finite(v) for v in value]
    if isinstance(value,(float,np.floating)) and not math.isfinite(value): return None
    return value


def describe(values):
    values=[float(v) for v in values if v is not None and math.isfinite(v)]
    return None if not values else {'n':len(values),'min':min(values),'median':float(np.median(values)),'max':max(values)}


def prediction_step(active,item):
    # The estimator receives IMU and health only: no current LiDAR pose.
    obs=replace(item.observation,lidar=None) if hasattr(item.observation,'__dataclass_fields__') else N(**{**vars(item.observation),'lidar':None})
    withheld=MonitoredNavigationObservation(obs,item.health)
    pred=active['estimator'].consume(withheld); state=pred.state
    dt=(item.observation.timestamp_ns-active['anchor_timestamp_ns'])/1e9
    active['predictions'].append({'timestamp_ns':item.observation.timestamp_ns,'horizon_s':dt,'status':state.status.value,
        'position_m':state.position_m,'coordinate_frame':state.coordinate_frame,
        'constant_velocity_m':tuple(active['anchor_position']+active['anchor_velocity']*dt) if dt<=.5 else None})
    return state.status==MotionStatus.TRANSLATION and dt<.5


def recorded(items,ext,voxel,assisted):
    odom=LidarOdometry(overrides={'voxel_size_m':voxel}); initializer=MovingImuInitializer(ext); imu_config=ImuMotionEstimator()
    rows=[]; active=[]; evaluations=[]; durations=[]
    for item in items:
        obs=item.observation
        # Existing predictions run first; the current LiDAR registration is
        # deliberately withheld from each predictor after its own anchor.
        active=[candidate for candidate in active if prediction_step(candidate,item)]
        prior=gyro_icp_initial_transform(item,ext,imu_config.gyro_bias,imu_config.config['max_sample_gap_ns']) if assisted else None
        result=odom.process(item,initial_transform=prior,initial_target_timestamp_ns=obs.previous_scan_timestamp_ns,initial_guess_source='imu_rotation') if assisted else odom.process(item)
        begin=time.perf_counter_ns(); report=initializer.observe(item,result); elapsed=(time.perf_counter_ns()-begin)/1e6; durations.append(elapsed)
        pose=None if result.local_pose is None else lidar_pose_to_imu(result.local_pose,ext)
        rows.append({'timestamp_ns':obs.timestamp_ns,'relative_timestamp_ns':obs.relative_timestamp_ns,'status':result.status.value,
                     'segment':result.segment,'imu_pose':None if pose is None else pose.tolist(),'report':finite(asdict(report)),'initializer_ms':elapsed})
        if report.ready:
            estimator=ImuMotionEstimator(); initializer.initialize_estimator(estimator,report)
            anchor={'anchor_timestamp_ns':report.timestamp_ns,'segment':report.segment,'coordinate_frame':estimator.frame,
                'anchor_position':np.asarray(report.position_imu_m),'anchor_velocity':np.asarray(report.velocity_imu_m_s),
                'anchor_rotation':np.asarray(report.rotation_local_from_imu),'anchor_time_matches':estimator.time==obs.timestamp_ns,
                'anchor_origin_matches_lidar_extrinsic':bool(pose is not None and np.allclose(pose[:3,3],estimator.p)),
                'frame_matches_segment':estimator.frame=='lidar_segment_'+str(result.segment),'predictions':[],'estimator':estimator}
            active.append(anchor); evaluations.append(anchor)
    for anchor in evaluations:
        anchor.pop('estimator'); anchor['anchor_position']=anchor['anchor_position'].tolist()
        anchor['anchor_velocity']=anchor['anchor_velocity'].tolist(); anchor['anchor_rotation']=anchor['anchor_rotation'].tolist()
    reports=[r['report'] for r in rows]; candidates=[r for r in reports if 'insufficient_valid_history' not in r['reasons']]
    metrics=[r['metrics'] for r in candidates]
    return {'voxel_m':voxel,'imu_assisted_icp':assisted,'observations':len(rows),'candidate_windows':len(candidates),
        'accepted_windows':sum(r['ready'] for r in reports),'reason_counts':dict(Counter(reason for r in reports for reason in r['reasons'])),
        'ranks':dict(Counter(str(m['translation_rank']) for m in metrics if 'translation_rank' in m)),
        'metrics_summary':{key:describe([m.get(key) for m in metrics]) for key in ('total_rotation_rad','gyro_residual_rad_s','gyro_bias_norm_rad_s','translation_condition','position_residual_m','gravity_norm_m_s2','accel_bias_norm_m_s2')},
        'initializer_latency_ms':describe(durations),'windows':rows,'withheld_predictions':evaluations}


def score_recorded(result,reference,cam_from_imu):
    pose_by_time={r['timestamp_ns']:r for r in result['windows']}; scored=0
    for anchor in result['withheld_predictions']:
        a=anchor['anchor_timestamp_ns']; pose=np.eye(4); pose[:3,:3]=anchor['anchor_rotation']; pose[:3,3]=anchor['anchor_position']
        ref_anchor=None if a not in reference else reference[a]@cam_from_imu
        alignment=None if ref_anchor is None else ref_anchor@np.linalg.inv(pose)
        for row in anchor['predictions']:
            item=pose_by_time.get(row['timestamp_ns']); value=row['position_m']
            if value is None: continue
            if item and item['imu_pose'] is not None and item['segment']==anchor['segment']:
                lidar=np.asarray(item['imu_pose'])[:3,3]; row['withheld_lidar_error_m']=float(np.linalg.norm(np.asarray(value)-lidar))
                row['constant_velocity_lidar_error_m']=float(np.linalg.norm(np.asarray(row['constant_velocity_m'])-lidar))
            if alignment is not None and row['timestamp_ns'] in reference:
                ref=(reference[row['timestamp_ns']]@cam_from_imu)[:3,3]
                row['conditional_reference_error_m']=float(np.linalg.norm((alignment@np.r_[value,1.])[:3]-ref))
                row['constant_velocity_reference_error_m']=float(np.linalg.norm((alignment@np.r_[row['constant_velocity_m'],1.])[:3]-ref)); scored+=1
    result['conditional_reference_scored_predictions']=scored


def synthetic(ext,seed=3202):
    rng=np.random.default_rng(seed); init=MovingImuInitializer(ext); pose=np.eye(4); velocity=np.array((.4,-.2,.1))
    gravity=np.array((0.,0.,-9.80665)); gyro_bias=np.array((.012,-.018,.009)); accel_bias=np.array((.08,-.05,.04))
    estimator=None; anchor=None; reports=[]; anchor_checks=[]; anchor_index=41
    for i in range(1,48):
        start=(i-1)*100_000_000; now=i*100_000_000
        omega=np.array((1.1*math.sin(i*.13),1.0*math.cos(i*.11),.8*math.sin(i*.08)+.5))
        acceleration=np.array((.25*math.sin(i*.1),.2*math.cos(i*.12),.1*math.sin(i*.07)))
        samples=[]
        for j in range(1,11):
            rmid=pose[:3,:3]@so3_exp(omega*.005)
            force=rmid.T@(acceleration-gravity)+accel_bias+rng.normal(0,.03,3)
            gyro=omega+gyro_bias+rng.normal(0,.005,3); stamp=start+j*10_000_000
            samples.append(ImuReading(stamp,stamp,tuple(gyro),tuple(force)))
            pose[:3,3]+=velocity*.01+.5*acceleration*.01**2; velocity+=acceleration*.01
            pose[:3,:3]=pose[:3,:3]@so3_exp(omega*.01)
        # Independent LiDAR pose jitter, not injected into the truth motion.
        lidar=pose@ext.imu_from_lidar; lidar=lidar.copy()
        lidar[:3,3]+=rng.normal(0,.001,3); lidar[:3,:3]=lidar[:3,:3]@so3_exp(rng.normal(0,.0005,3))
        item,odom=synthetic_item(now,start,samples,lidar,ext); item.health.sensors[0].measurement_timestamp_ns=now
        if i<=anchor_index:
            report=init.observe(item,odom); reports.append(finite(asdict(report)))
            if report.ready:
                converted=lidar_pose_to_imu(lidar,ext)
                anchor_checks.append({'timestamp_ns':report.timestamp_ns,'timestamp_matches':report.timestamp_ns==now,
                    'segment_matches':report.segment==odom.segment,
                    'imu_position_matches_extrinsic':bool(np.allclose(report.position_imu_m,converted[:3,3])),
                    'imu_orientation_matches_extrinsic':bool(np.allclose(report.rotation_local_from_imu,converted[:3,:3]))})
            if i==anchor_index and report.ready:
                estimator=ImuMotionEstimator(); init.initialize_estimator(estimator,report)
                converted=lidar_pose_to_imu(lidar,ext)
                anchor={'report':finite(asdict(report)),'timestamp_matches':estimator.time==now,
                    'coordinate_frame':estimator.frame,'frame_matches':estimator.frame=='lidar_segment_0',
                    'imu_origin_matches_pose':bool(np.allclose(estimator.p,converted[:3,3])),
                    'lidar_and_imu_origins_distinct':bool(np.linalg.norm(converted[:3,3]-lidar[:3,3])>1e-4),
                    'gravity_error_m_s2':float(np.linalg.norm(np.asarray(report.gravity_local_m_s2)-gravity)),
                    'gyro_bias_error_rad_s':float(np.linalg.norm(np.asarray(report.gyro_bias_rad_s)-gyro_bias)),
                    'accel_bias_error_m_s2':float(np.linalg.norm(np.asarray(report.accel_bias_m_s2)-accel_bias)),
                    'velocity_error_m_s':float(np.linalg.norm(np.asarray(report.velocity_imu_m_s)-velocity)),
                    'position_anchor_error_m':float(np.linalg.norm(estimator.p-pose[:3,3])),
                    'anchor_position':estimator.p.copy(),'anchor_velocity':estimator.v.copy(),'predictions':[],'estimator':estimator,
                    'anchor_timestamp_ns':now}
        elif estimator is not None:
            prediction_step(anchor,item); row=anchor['predictions'][-1]
            if row['position_m'] is not None:
                row['truth_position_m']=pose[:3,3].tolist(); row['imu_error_m']=float(np.linalg.norm(np.asarray(row['position_m'])-pose[:3,3]))
                row['constant_velocity_error_m']=float(np.linalg.norm(np.asarray(row['constant_velocity_m'])-pose[:3,3]))
    if anchor is not None:
        anchor.pop('estimator'); anchor['anchor_position']=anchor['anchor_position'].tolist(); anchor['anchor_velocity']=anchor['anchor_velocity'].tolist()
    return {'seed':seed,'sample_rate_hz':100,'lidar_rate_hz':10,'gyro_noise_std_rad_s':.005,'accel_noise_std_m_s2':.03,
        'lidar_position_jitter_std_m':.001,'lidar_rotation_jitter_std_rad':.0005,
        'known_gyro_bias_rad_s':gyro_bias.tolist(),'known_accel_bias_m_s2':accel_bias.tolist(),
        'anchor_index':anchor_index,'candidate_windows':sum('insufficient_valid_history' not in r['reasons'] for r in reports),
        'accepted_windows':sum(r['ready'] for r in reports),'accepted_anchor_checks':anchor_checks,'anchor':anchor,'windows':reports}


def main():
    ext=load_extrinsic(ROOT/'data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
    output={'recorded':{},'synthetic':None}
    for mission in ('newer_college_01','newer_college_extended_12_23'):
        items=load_items(mission+'.json'); output['recorded'][mission]={}
        for name,voxel,assisted in (('default_icp',.3,False),('fine_icp',.15,False),('imu_assisted_icp',.3,True)):
            output['recorded'][mission][name]=recorded(items,ext,voxel,assisted)
            print('finished',mission,name,flush=True)
    output['synthetic']=synthetic(ext)
    # Open reference only after every initializer/predictor has completed.
    reference=load_reference(ROOT/'data/trajectories/newer_college/reference/registered_poses.csv')
    cam_from_imu=np.asarray(verify()['T_cam0_imu'])
    for modes in output['recorded'].values():
        for result in modes.values(): score_recorded(result,reference,cam_from_imu)
    output['limitations']=['Recorded reference is only post-hoc, conditional on unverified frame/timing; LiDAR-map-derived, not independent ground truth.',
        'IMU-assisted ICP creates correlation between gyro and LiDAR pose residuals.',
        'Synthetic one-trajectory results are not flight validation; gates and configured biases were not modified.']
    path=ROOT/'docs/MOVING_IMU_INITIALIZATION_RESULTS.json'; path.write_text(json.dumps(finite(output),indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print('wrote',path,flush=True)


if __name__=='__main__': main()
