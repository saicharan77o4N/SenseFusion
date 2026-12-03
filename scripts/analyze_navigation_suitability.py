"""Offline IMU screening and evaluation-only reference motion, never inference."""
import csv
import json
from pathlib import Path
import numpy as np
import sys

ROOT=Path(__file__).resolve().parents[1]
ORIGIN=1583836591182590976
DIR=ROOT/'data/trajectories/newer_college'
sys.path.insert(0,str(ROOT))
from scripts.provisional_reference_evaluation import load_reference


def main():
    timestamps=[]; values=[]
    with (DIR/'imu/ouster_imu.csv').open(newline='',encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            timestamps.append(int(row['sec'])*1_000_000_000+int(row['nsec']))
            values.append([float(row[k]) for k in ('wx [rad s^-1]','wy [rad s^-1]','wz [rad s^-1]','ax [m s^-2]','ay [m s^-2]','az [m s^-2]')])
    t=np.asarray(timestamps,dtype=np.int64); x=np.asarray(values)
    if not np.isfinite(x).all() or np.any(np.diff(t)<=0): raise ValueError('Invalid or unordered IMU')
    candidates=[]
    # One-second bins are anchored to the first local LiDAR scan; following ten seconds are disjoint.
    for second in range(0,int((t[-1]-ORIGIN)//1_000_000_000)-11):
        start=ORIGIN+second*1_000_000_000; end=start+1_000_000_000
        a,b,c=np.searchsorted(t,[start,end,end+10_000_000_000]); data=x[a:b]; future=x[b:c]
        if len(data)<80 or len(future)<800: continue
        gap=int(np.diff(t[a:b]).max()) if len(data)>1 else None
        gyro=float(np.linalg.norm(data[:,:3].mean(axis=0)))
        gyro_std=float(np.linalg.norm(data[:,:3].std(axis=0)))
        accel=float(np.linalg.norm(data[:,3:].mean(axis=0)))
        accel_std=float(np.linalg.norm(data[:,3:].std(axis=0)))
        movement=float(np.percentile(np.linalg.norm(future[:,:3],axis=1),95))
        violation=max(gyro/.02,gyro_std/.01,abs(accel-9.80665)/.3,accel_std/.15,gap/30_000_000)
        candidates.append({'start_s':second,'end_s':second+1,'start_ns':int(start),'end_ns':int(end),
             'samples':len(data),'max_gap_ns':gap,'gyro_mean_norm_rad_s':gyro,'gyro_std_norm_rad_s':gyro_std,
             'accel_mean_norm_m_s2':accel,'accel_std_norm_m_s2':accel_std,'violation_ratio':violation,
             'passes_imu_screen':violation<=1,'following_10s_gyro_p95_rad_s':movement})
    ranked=sorted((c for c in candidates if c['following_10s_gyro_p95_rad_s']>=.1),key=lambda c:c['violation_ratio'])
    picked=[]
    for c in ranked:
        if all(abs(c['start_s']-p['start_s'])>=12 for p in picked): picked.append(c)
        if len(picked)==5: break
    extended=[]
    for second in (0,12,386):
        start=ORIGIN+second*1_000_000_000
        a,b=np.searchsorted(t,[start,start+3_000_000_000]); d=x[a:b]
        extended.append({'start_s':second,'duration_s':3,'samples':len(d),'max_gap_ns':int(np.diff(t[a:b]).max()),
                         'gyro_mean_norm_rad_s':float(np.linalg.norm(d[:,:3].mean(axis=0))),
                         'gyro_std_norm_rad_s':float(np.linalg.norm(d[:,:3].std(axis=0))),
                         'accel_mean_norm_m_s2':float(np.linalg.norm(d[:,3:].mean(axis=0))),
                         'accel_std_norm_m_s2':float(np.linalg.norm(d[:,3:].std(axis=0)))})
    result={'origin_ns':ORIGIN,'imu_samples':len(t),'full_recording_start_ns':int(t[0]),'full_recording_end_ns':int(t[-1]),
            'window_count':len(candidates),'passing_count':sum(c['passes_imu_screen'] for c in candidates),
            'definition':'One-second disjoint initialization windows, current provisional IMU-only thresholds; following 10-second p95 gyro >= 0.1 rad/s for ranking. Bias can mimic motion and LiDAR/accel-bias gates remain untested.',
            'top_nonoverlapping':picked,'comparison_windows':[c for c in candidates if c['start_s'] in (0,12)],'three_second_windows':extended}
    index=ROOT/'docs/NAVIGATION_CANDIDATE_ARCHIVE_INDEX.json'
    if index.exists():
        # Evaluation-only after the IMU ranking, not an initializer input.
        entries=json.loads(index.read_text())['scans']; ref=load_reference(DIR/'reference/registered_poses.csv')
        poses=[ref[e['timestamp_ns']] for e in entries if e['timestamp_ns'] in ref]
        if len(poses)>=2:
            positions=np.asarray([p[:3,3] for p in poses])
            result['candidate_reference_evaluation_only']={'exact_matches':len(poses),'indexed_scans':len(entries),
                'endpoint_displacement_m':float(np.linalg.norm(positions[-1]-positions[0])),
                'path_length_m':float(np.linalg.norm(np.diff(positions,axis=0),axis=1).sum()),
                'warning':'Frame/timing uncertain; reference generated from LiDAR map registration, not independent truth.'}
    out=ROOT/'docs/NAVIGATION_SUITABILITY_RESULTS.json';out.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
