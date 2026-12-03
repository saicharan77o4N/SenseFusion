"""Reference poses are read only here, never by navigation inference."""
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import numpy as np

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from scripts.provisional_reference_evaluation import xacro_chain, optical_to_base, load_reference, trajectory_metrics
from src.navigation.imu_motion import load_extrinsic


def plan_interval(origin):
    """Screen local full-length IMU/reference metadata; do not fetch scans."""
    bins={}
    path=ROOT/'data/trajectories/newer_college/imu/ouster_imu.csv'
    keys=('wx [rad s^-1]','wy [rad s^-1]','wz [rad s^-1]','ax [m s^-2]','ay [m s^-2]','az [m s^-2]')
    with path.open(newline='',encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            t=int(row['sec'])*1_000_000_000+int(row['nsec']); second=(t-origin)//1_000_000_000
            if second>=0: bins.setdefault(second,[]).append([float(row[k]) for k in keys])
    candidates=[]
    for i in sorted(bins):
        if i<10 or i+21 not in bins or len(bins[i])<90: continue
        initial=np.asarray(bins[i]); following=np.asarray([x for j in range(i+1,i+21) for x in bins.get(j,[])])
        if len(following)<1800: continue
        mean_gyro=float(np.linalg.norm(initial[:,:3].mean(axis=0)))
        follow_gyro=float(np.percentile(np.linalg.norm(following[:,:3],axis=1),95))
        gyro_std=float(np.linalg.norm(initial[:,:3].std(axis=0)))
        accel_norm=float(np.linalg.norm(initial[:,3:].mean(axis=0)))
        accel_std=float(np.linalg.norm(initial[:,3:].std(axis=0)))
        passes=(mean_gyro<=.02 and gyro_std<=.01 and abs(accel_norm-9.80665)<=.3 and accel_std<=.15)
        candidates.append({'start_relative_seconds':int(i),'end_relative_seconds':int(i+21),
            'start_timestamp_ns':origin+int(i)*1_000_000_000,'end_timestamp_ns':origin+int(i+21)*1_000_000_000,
            'initial_gyro_mean_norm_rad_s':mean_gyro,'initial_gyro_std_norm_rad_s':gyro_std,
            'initial_accel_mean_norm_m_s2':accel_norm,'initial_accel_std_norm_m_s2':accel_std,
            'passes_provisional_imu_screen':passes,
            'screen_violation_ratio':max(mean_gyro/.02,gyro_std/.01,abs(accel_norm-9.80665)/.3,accel_std/.15),
            'following_gyro_p95_rad_s':follow_gyro})
    if not candidates: return {'candidate':None,'reason':'insufficient local IMU coverage'}
    eligible=[x for x in candidates if x['following_gyro_p95_rad_s']>=.1] or candidates
    best=min(eligible,key=lambda x:x['screen_violation_ratio'])
    # Estimate extracted PCD bytes using the already observed 65,536-point PCD size at 10 Hz.
    n_scans=210; per_scan=1_904_640
    # Conservative planning estimate, not measured compressed transfer: assume
    # no compression, all ten existing 2 MiB index tails, and 1 KiB/member margin.
    planning=n_scans*per_scan+10*2_097_152+n_scans*1024
    best.update({'estimated_scans':n_scans,'estimated_extracted_pcd_bytes':n_scans*per_scan,
                 'estimated_download_planning_bytes':planning,'compressed_transfer_bytes':None,'additional_imu_reference_download_bytes':0,
                 'limitations':'Screening candidate only; no LiDAR scans or stationary ground truth checked; transfer assumes no compression and all ten index tails, excludes retries and unknown ZIP overhead.'})
    return {'candidate':best,'screened_1s_windows':len(candidates),'passing_imu_screen_count':sum(x['passes_provisional_imu_screen'] for x in candidates)}


def main():
    cfg=json.loads((ROOT/'config/provisional_reference_calibration.json').read_text(encoding='utf-8'))
    if (cfg.get('schema_version')!=1 or cfg.get('scope')!='evaluation_only' or cfg.get('timestamp_tolerance_ns')!=0 or
            cfg.get('reference_pose_direction_assumption')!='world_from_reference_frame' or
            cfg.get('reference_hypotheses')!=['rs_c1_optical','robotic_base']): raise ValueError('Invalid provisional reference configuration')
    revisions={}
    for repo,key in (('frontier_description','frontier_revision'),('ouster_example','ouster_revision')):
        path=ROOT/'outputs'/repo
        revision=subprocess.run(['git','-C',str(path),'rev-parse','HEAD'],capture_output=True,text=True,check=True).stdout.strip()
        dirty=subprocess.run(['git','-C',str(path),'status','--porcelain'],capture_output=True,text=True,check=True).stdout.strip()
        if revision!=cfg[key] or dirty: raise ValueError('Unexpected or modified Xacro repository: '+repo)
        revisions[repo]=revision
    chain=xacro_chain(); actual=chain['base_from_lidar']; expected=np.array(cfg['expected_base_from_lidar_translation_m'])
    yaw=math.degrees(math.atan2(actual[1,0],actual[0,0]))
    if not np.allclose(actual[:3,3],expected,atol=1e-9) or not math.isclose(yaw,cfg['expected_base_from_lidar_yaw_degrees'],abs_tol=1e-8): raise ValueError('Nominal Xacro chain differs from expected transform')
    yaml=load_extrinsic(ROOT/'data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
    # Corrected loader uses Xacro-compatible child-pose interpretation.
    agreement={'xacro_imu_from_lidar_vs_loader':float(np.max(np.abs(chain['imu_from_lidar']-yaml.imu_from_lidar))),
               'xacro_lidar_from_imu_vs_loader':float(np.max(np.abs(chain['lidar_from_imu']-yaml.lidar_from_imu))),
               'xacro_inverse_error':float(np.max(np.abs(chain['imu_from_lidar']@chain['lidar_from_imu']-np.eye(4))))}
    reference_path=ROOT/'data/trajectories/newer_college/reference/registered_poses.csv'
    manifest=json.loads((ROOT/'data/trajectories/newer_college/manifest.json').read_text(encoding='utf-8'))
    if manifest['revision']!=cfg['dataset_revision']: raise ValueError('Unexpected dataset revision')
    expected_ref=next(s for s in manifest['support_files'] if s['path'].endswith('reference/registered_poses.csv'))
    digest=hashlib.sha256(reference_path.read_bytes()).hexdigest()
    if digest!=expected_ref['sha256']: raise ValueError('Reference CSV checksum mismatch')
    reference=load_reference(reference_path)
    rows=json.loads((ROOT/'docs/LIDAR_ODOMETRY_RESULTS.json').read_text(encoding='utf-8'))['scenarios']['clean']['trajectory']
    rows=[r for r in rows if r['segment']==0 and r['pose_local_from_scan'] is not None]
    matched=[r for r in rows if r['timestamp_ns'] in reference]
    est=[np.asarray(r['pose_local_from_scan'],dtype=float) for r in matched]
    base_lidar=chain['base_from_lidar']; optical_lidar=np.linalg.inv(optical_to_base())@base_lidar
    hypotheses={}
    for name,ref_lidar in (('rs_c1_optical',optical_lidar),('robotic_base',base_lidar)):
        refs=[reference[r['timestamp_ns']]@ref_lidar for r in matched]
        hypotheses[name]=trajectory_metrics(refs,est)
    result={'status':'provisional_evaluation_only','config':cfg,'chain':{k:v.tolist() for k,v in chain.items()},
        'verified_local_revisions':revisions,'reference_csv_sha256':digest,'reference_csv_source':expected_ref['source_url'],
        'base_from_optical':optical_to_base().tolist(),'base_from_lidar_yaw_degrees':yaw,'yaml_xacro_comparison_max_abs':agreement,
        'timestamp_matching':{'estimated_poses':len(rows),'matched_exact':len(matched),'discrepancy_ns':{'min':0,'max':0} if matched else None},
        'hypotheses':hypotheses,'longer_interval_screening':plan_interval(manifest['first_timestamp_ns']),
        'limitations':['Reference pose direction is assumed world-from-frame; axis interpretation conflicts between platform page and repository README.',
            'Mounting Xacro is nominal and internal Ouster joints are explicitly simulation-only.',
            'No extrinsics were fitted; reference and LiDAR are not independent because reference poses use LiDAR-to-map registration.',
            'Point-cloud coordinate-frame identity and reference export conventions remain unverified.']}
    output=ROOT/'docs/PROVISIONAL_REFERENCE_CORRECTED_RESULTS.json';output.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print('wrote',output,'matching',result['timestamp_matching'],'yaml',agreement,'candidate',result['longer_interval_screening'])
    for name,m in hypotheses.items(): print(name,{k:v for k,v in m.items() if not k.endswith('_positions')})


if __name__=='__main__': main()
