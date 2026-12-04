"""Controlled identity-vs-gyro ICP evaluation; reference is scoring-only."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
from collections import Counter
from dataclasses import replace
import json
import math
from pathlib import Path
import sys
import time
from types import SimpleNamespace as N

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.acquisition.imu_sensor import ImuReading
from src.acquisition.mission_loader import build_pipeline
from src.navigation import NavigationHealthPipeline, NavigationFailureInjector, NavigationFailureInterval, NavigationFailureMode
from src.navigation.imu_motion import ImuMotionEstimator, LidarImuExtrinsic, load_extrinsic, so3_exp
from src.navigation.imu_icp import gyro_icp_initial_transform
from src.navigation.lidar_odometry import LidarOdometry
from src.sensor_health import Eligibility, HealthState
from scripts.provisional_reference_evaluation import load_reference, trajectory_metrics
from scripts.evaluate_measured_reference import measured_chain
from scripts.verify_recovered_calibration import verify


def stats(xs):
    return None if not xs else {'n':len(xs),'median':float(np.median(xs)),'p95':float(np.percentile(xs,95))}


def load_items(mission,intervals=()):
    injector=NavigationFailureInjector(intervals) if intervals else None
    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions'/mission),injector=injector) as pipeline:
        return list(iter(pipeline.read,None))


def run(items,ext,voxel,assisted):
    lidar=LidarOdometry(overrides={'voxel_size_m':voxel}); imu=ImuMotionEstimator(); rows=[]; durations=[]
    for item in items:
        obs=item.observation; begin=time.perf_counter_ns()
        prior=gyro_icp_initial_transform(item,ext,imu.gyro_bias,imu.config['max_sample_gap_ns']) if assisted else None
        result=lidar.process(item,initial_transform=prior,initial_target_timestamp_ns=obs.previous_scan_timestamp_ns,
                             initial_guess_source='imu_rotation') if assisted else lidar.process(item)
        elapsed=(time.perf_counter_ns()-begin)/1e6; durations.append(elapsed); reg=result.registration
        rows.append({'timestamp_ns':obs.timestamp_ns,'relative_ns':obs.relative_timestamp_ns,
            'status':result.status.value,'reason':result.reason,'segment':result.segment,
            'pose':None if result.local_pose is None else result.local_pose.tolist(),
            'prior_generated':prior is not None,'initial_guess':None if reg is None else reg.initial_guess_source,
            'fitness':None if reg is None else reg.fitness,'rmse_m':None if reg is None else reg.inlier_rmse_m,
            'imu_availability':obs.imu_availability,'imu_sample_count':len(obs.imu_readings),'processing_ms':elapsed})
    accepted=[r for r in rows if r['status']=='accepted']
    return {'voxel_size_m':voxel,'imu_assisted':assisted,'config':lidar.config,'statuses':dict(Counter(r['status'] for r in rows)),
            'accepted_registrations':len(accepted),'imu_prior_accepted':sum(r['initial_guess']=='imu_rotation' for r in accepted),
            'identity_accepted':sum(r['initial_guess']=='identity' for r in accepted),
            'fitness':stats([r['fitness'] for r in accepted if r['fitness'] is not None]),
            'inlier_rmse_m':stats([r['rmse_m'] for r in accepted if r['rmse_m'] is not None]),
            'processing_ms':stats(durations),'trajectory':rows}


def score(run_result,reference,reference_from_lidar):
    rows=[r for r in run_result['trajectory'] if r['segment']==0 and r['pose'] is not None and r['timestamp_ns'] in reference]
    if len(rows)<2: return {'matched':len(rows),'metrics':None}
    refs=[reference[r['timestamp_ns']]@reference_from_lidar for r in rows]
    return {'matched':len(rows),'metrics':trajectory_metrics(refs,[np.asarray(r['pose']) for r in rows]),
            'note':'First-pose alignment only; conditional world-from-cam0 reference hypothesis; exact timestamps, unresolved frames and synchronization.'}


def failure_summary(result,start,end,clean_counts):
    rows=[r for r in result['trajectory'] if start<=r['relative_ns']<end]
    registrations=[r for r in rows if r['initial_guess'] is not None]
    affected=[r for r in result['trajectory'] if r['imu_sample_count']<clean_counts[r['timestamp_ns']]]
    affected_registrations=[r for r in affected if r['initial_guess'] is not None]
    return {'injected_interval_ns':[start,end],'observations':len(rows),'registrations':len(registrations),
            'initial_guesses':dict(Counter(r['initial_guess'] for r in registrations)),
            'generated_priors':sum(r['prior_generated'] for r in rows),
            'available_sample_counts':[r['imu_sample_count'] for r in rows],
            'affected_observations':len(affected),'affected_registrations':len(affected_registrations),
            'affected_initial_guesses':dict(Counter(r['initial_guess'] for r in affected_registrations)),
            'identity_fallback_all_affected_registrations':bool(affected_registrations) and all(r['initial_guess']=='identity' for r in affected_registrations),
            'recovery_imu_prior_accepted':sum(r['initial_guess']=='imu_rotation' and r['status']=='accepted' for r in result['trajectory'] if r['relative_ns']>=end),
            'trajectory':result['trajectory']}


def synthetic_items(noise_std,bias):
    rng=np.random.default_rng(3242); world=rng.uniform(-6,6,(1400,3)); origin=1_600_000_000_000_000_000
    poses=[np.eye(4)]; samples_by_index=[()]; bias=np.array(bias)
    for i in range(1,31):
        omega=np.array((.35*math.sin(i*.2),.35*math.cos(i*.17),2.3))
        step=np.eye(4); step[:3,:3]=so3_exp(omega*.1); step[:3,3]=(.04,.01,.005)
        poses.append(poses[-1]@step)
        samples=[]
        for j in range(1,11):
            relative=(i-1)*100_000_000+j*10_000_000
            measurement=omega+bias+rng.normal(0,noise_std,3)
            samples.append(ImuReading(origin+relative,relative,tuple(measurement),(0.,0.,9.81)))
        samples_by_index.append(tuple(samples))
    items=[]
    for i,pose in enumerate(poses):
        rel=i*100_000_000; stamp=origin+rel; xyz=(world-pose[:3,3])@pose[:3,:3]
        scan=N(sensor_id='lidar',scan_id=str(i),timestamp_ns=stamp,coordinate_frame='os1_lidar',xyz=xyz,provenance={'source':'synthetic'})
        imu_rel=N(eligibility=Eligibility.ELIGIBLE,effective_score=1.)
        sensors=(N(modality='lidar',decision_timestamp_ns=stamp,measurement_timestamp_ns=stamp,sensor_id='lidar',reliability=imu_rel,temporal_stability=HealthState.HEALTHY),
                 N(modality='imu',decision_timestamp_ns=stamp,measurement_timestamp_ns=stamp if i else None,sensor_id='ouster_imu',reliability=imu_rel))
        obs=N(timestamp_ns=stamp,relative_timestamp_ns=rel,previous_scan_timestamp_ns=stamp-100_000_000 if i else None,
              lidar=scan,imu_readings=samples_by_index[i],imu_availability='available' if i else 'initializing')
        items.append(N(observation=obs,health=N(timestamp_ns=stamp,sensors=sensors)))
    return items,{origin+i*100_000_000:p for i,p in enumerate(poses)}


def synthetic(ext):
    results={}
    for name,noise,bias in [('low_noise',.02,(.01,-.015,.02)),('biased',.02,(.4,-.3,.8))]:
        items,truth=synthetic_items(noise,bias)
        arms={}
        for assisted in (False,True):
            output=run(items,ext,.3,assisted); output['truth_metrics']=score(output,truth,np.eye(4))
            arms['assisted' if assisted else 'identity']=output
        results[name]={'gyro_noise_std_rad_s':noise,'gyro_bias_rad_s':list(bias),'arms':arms}
    return results


def plot(results):
    os.environ.setdefault('MPLCONFIGDIR',str(ROOT/'outputs/matplotlib'))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,2,figsize=(12,9))
    for row,(mission,data) in enumerate(results['recorded'].items()):
        for col,voxel in enumerate(('0.30','0.15')):
            ax=axes[row,col]
            for arm in ('identity','assisted'):
                metric=data[voxel][arm]['conditional_reference']['metrics']
                if metric:
                    pos=np.asarray(metric['aligned_positions']); ax.plot(pos[:,0],pos[:,1],label=arm)
            metric=data[voxel]['identity']['conditional_reference']['metrics']
            if metric:
                pos=np.asarray(metric['reference_positions']); ax.plot(pos[:,0],pos[:,1],label='conditional reference',linestyle='--')
            ax.set(title=mission+'; voxel '+voxel+' m',xlabel='x (m)',ylabel='y (m)'); ax.axis('equal'); ax.legend(fontsize=8)
    fig.suptitle('Conditional reference hypothesis; not independent ground truth'); fig.tight_layout()
    out=ROOT/'outputs/imu_icp_recorded_trajectories.png'; fig.savefig(out,dpi=150); plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(11,5))
    for ax,(name,data) in zip(axes,results['synthetic'].items()):
        for arm in ('identity','assisted'):
            metric=data['arms'][arm]['truth_metrics']['metrics']
            if metric:
                pos=np.asarray(metric['aligned_positions']); ax.plot(pos[:,0],pos[:,1],label=arm)
        metric=data['arms']['assisted']['truth_metrics']['metrics']
        if metric:
            pos=np.asarray(metric['reference_positions']); ax.plot(pos[:,0],pos[:,1],linestyle='--',label='synthetic truth')
        ax.set(title=name,xlabel='x (m)',ylabel='y (m)'); ax.axis('equal'); ax.legend()
    fig.tight_layout(); fig.savefig(ROOT/'outputs/imu_icp_synthetic_trajectories.png',dpi=150); plt.close(fig)


def main():
    ext=load_extrinsic(ROOT/'data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
    recorded={}
    for name in ('newer_college_01','newer_college_extended_12_23'):
        items=load_items(name+'.json'); recorded[name]={}
        for voxel in (.30,.15):
            recorded[name][f'{voxel:.2f}']={arm:run(items,ext,voxel,assisted) for arm,assisted in (('identity',False),('assisted',True))}
            print('completed',name,voxel,flush=True)
    failures={}; clean_items=load_items('newer_college_01.json')
    clean_counts={item.observation.timestamp_ns:len(item.observation.imu_readings) for item in clean_items}
    for mode,start,end in ((NavigationFailureMode.UNAVAILABLE,2_000_000_000,3_000_000_000),
                           (NavigationFailureMode.MISSING_SAMPLES,4_000_000_000,5_000_000_000)):
        items=load_items('newer_college_01.json',(NavigationFailureInterval('imu',mode,start,end),))
        failures[mode.value]=failure_summary(run(items,ext,.3,True),start,end,clean_counts)
    synthetic_ext=LidarImuExtrinsic(np.eye(4),np.eye(4),'synthetic colocated'); synthetic_results=synthetic(synthetic_ext)
    # Load reference only after all inference, including failure and synthetic replays.
    reference=load_reference(ROOT/'data/trajectories/newer_college/reference/registered_poses.csv')
    chain=measured_chain(verify()['T_cam0_imu'],ext.imu_from_lidar)
    for data in recorded.values():
        for arms in data.values():
            for result in arms.values(): result['conditional_reference']=score(result,reference,chain)
    results={'recorded':recorded,'failure_injection':failures,'synthetic':synthetic_results,
        'limitations':['Reference uses an unverified camera pose/frame and timestamp hypothesis and is LiDAR-map-derived, not independent ground truth.',
        'Synthetic biased gyro case is deliberately large stress case, not a measured sensor calibration.',
        'Processing timings cover IMU prior and LiDAR odometry only; health and acquisition are excluded.']}
    path=ROOT/'docs/IMU_ICP_COMPARISON_RESULTS.json'; path.write_text(json.dumps(results,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    plot(results)
    print('wrote',path,flush=True)


if __name__=='__main__': main()
