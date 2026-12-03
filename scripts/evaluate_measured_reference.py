"""Evaluation only: measured camera–IMU chain; no reference enters inference."""
import json
import hashlib
import math
from pathlib import Path
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.provisional_reference_evaluation import xacro_chain, optical_to_base, load_reference, trajectory_metrics
from scripts.verify_recovered_calibration import verify
from src.navigation.imu_motion import load_extrinsic


def measured_chain(camera_from_imu, imu_from_lidar):
    """T_camera_lidar = T_camera_imu T_imu_lidar, point-map notation."""
    return np.asarray(camera_from_imu) @ np.asarray(imu_from_lidar)


def main():
    verified = verify()
    chain = xacro_chain()
    ext = load_extrinsic(ROOT/'data/trajectories/newer_college/calibration/ouster_imu_lidar_transforms.yaml')
    if not np.allclose(chain['imu_from_lidar'], ext.imu_from_lidar, atol=1e-9):
        raise ValueError('Ouster sensor-frame derivation disagrees with dataset calibration')
    camera_lidar = measured_chain(verified['T_cam0_imu'], ext.imu_from_lidar)
    nominal = np.linalg.inv(optical_to_base()) @ chain['base_from_lidar']
    difference = np.linalg.inv(nominal) @ camera_lidar
    delta_rotation = math.acos(float(np.clip((np.trace(difference[:3,:3])-1)/2,-1,1)))
    reference_path=ROOT/'data/trajectories/newer_college/reference/registered_poses.csv'
    manifest=json.loads((ROOT/'data/trajectories/newer_college/manifest.json').read_text(encoding='utf-8'))
    ref_metadata=next(s for s in manifest['support_files'] if s['path'].endswith('reference/registered_poses.csv'))
    digest=hashlib.sha256(reference_path.read_bytes()).hexdigest()
    if manifest['revision']!='c9e5403ac30a1ae35f66e3eff0bcb73ea7427cc3' or digest!=ref_metadata['sha256']:
        raise ValueError('Unexpected reference provenance')
    reference = load_reference(reference_path)
    historical = json.loads((ROOT/'docs/PROVISIONAL_REFERENCE_RESULTS.json').read_text(encoding='utf-8'))
    rows = json.loads((ROOT/'docs/LIDAR_ODOMETRY_RESULTS.json').read_text(encoding='utf-8'))['scenarios']['clean']['trajectory']
    rows = [r for r in rows if r['segment']==0 and r['pose_local_from_scan'] is not None]
    matched = [r for r in rows if r['timestamp_ns'] in reference]
    est = [np.asarray(r['pose_local_from_scan']) for r in matched]
    # No timestamp shift: reference exports' relationship to raw camera clock is unverified.
    refs = [reference[r['timestamp_ns']] @ camera_lidar for r in matched]
    result = {'status':'provisional_evaluation_only', 'reference_pose_hypothesis':'world_from_cam0_optical',
              'reference_timestamps':'exact matches; calibration-session shift not applied',
              'dataset_revision':manifest['revision'],'reference_csv_sha256':digest,'reference_csv_source':ref_metadata['source_url'],
              'timestamp_matching':{'estimated_poses':len(rows),'matched_exact':len(matched),'max_difference_ns':0 if matched else None},
              'camera_from_imu':verified['T_cam0_imu'],'imu_from_lidar':ext.imu_from_lidar.tolist(),
              'camera_from_lidar':camera_lidar.tolist(),'nominal_camera_from_lidar':nominal.tolist(),
              'measured_vs_nominal':{'translation_difference_m':float(np.linalg.norm(difference[:3,3])), 'rotation_difference_rad':delta_rotation},
              'metrics':trajectory_metrics(refs,est),
              'historical_nominal_hypotheses':historical['hypotheses'],
              'limitations':['Reference CSV sensor-frame and pose-direction provenance remains unverified.',
                  'Point cloud frame identity must be verified independently; Xacro internal frames are nominal.',
                  'Exact timestamp equality does not establish synchronized exposure timing.',
                  'Reference LiDAR map registration is not independent ground truth.']}
    out=ROOT/'docs/MEASURED_REFERENCE_RESULTS.json'
    out.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print('wrote',out,'matching',result['timestamp_matching'],'calibration difference',result['measured_vs_nominal'])
    print('measured', {k:v for k,v in result['metrics'].items() if not k.endswith('_positions')})


if __name__ == '__main__': main()
