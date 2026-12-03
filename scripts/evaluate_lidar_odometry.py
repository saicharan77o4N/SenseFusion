"""Replay scan-only ICP experiments; reference poses are never inference inputs."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
import argparse
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import statistics
import sys
import time
import numpy as np

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.acquisition.mission_loader import build_pipeline
from src.navigation import NavigationHealthPipeline, NavigationHealthMonitor, NavigationFailureInjector, NavigationFailureInterval, NavigationFailureMode
from src.navigation.health import MonitoredNavigationObservation
from src.navigation.lidar_odometry import LidarOdometry
from scripts.evaluate_acoustic_perception import process_memory


def stats(values):
    return None if not values else {'n':len(values),'median':float(np.median(values)),'p95':float(np.percentile(values,95))}


def read_scans():
    items=[]; times=[]; start=time.perf_counter()
    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions/newer_college_01.json')) as pipeline:
        while True:
            t=time.perf_counter_ns(); item=pipeline.read()
            if item is None: break
            times.append((time.perf_counter_ns()-t)/1e6); items.append(item)
    return items,{'wall_seconds':time.perf_counter()-start,'observation_ms':stats(times)}


def run(items,overrides=None,injector=None,*,with_trajectory=False,reciprocal=False):
    engine=LidarOdometry(overrides=overrides); health=NavigationHealthMonitor() if injector else None
    counts=Counter(); pre=[]; reg=[]; fitness=[]; rmse=[]; inverse_errors=[]; rows=[]; elapsed=[]
    for item in items:
        start=time.perf_counter_ns()
        if injector:
            observation,_=injector.apply(item.observation)
            item=MonitoredNavigationObservation(observation,health.assess(observation))
        previous=engine._previous
        result=engine.process(item); counts[result.status.value]+=1
        if result.reason: counts['reason:'+result.reason]+=1
        if result.preprocessing: pre.append(result.preprocessing.latency_ms)
        if result.registration:
            r=result.registration; reg.append(r.latency_ms)
            if r.status=='accepted':
                fitness.append(r.fitness); rmse.append(r.inlier_rmse_m)
                if reciprocal and len(inverse_errors)<5:
                    back=engine.register(previous,result.preprocessing)
                    if back.status=='accepted':
                        cycle=r.source_to_target@back.source_to_target
                        inverse_errors.append({'translation_m':float(np.linalg.norm(cycle[:3,3])),
                            'rotation_rad':float(np.arccos(np.clip((np.trace(cycle[:3,:3])-1)/2,-1,1)))})
        elapsed.append((time.perf_counter_ns()-start)/1e6)
        if with_trajectory:
            r=result.registration
            rows.append({'timestamp_ns':result.timestamp_ns,'sensor_id':result.sensor_id,'scan_id':result.scan_id,
                'frame':result.frame,'status':result.status.value,'reason':result.reason,'segment':result.segment,
                'continuous_from_previous':result.continuity,'sensor_reliability':result.sensor_reliability,
                'pose_local_from_scan':None if result.local_pose is None else result.local_pose.tolist(),
                'preprocess':None if result.preprocessing is None else {'input_points':result.preprocessing.input_points,'finite_nonzero_points':result.preprocessing.finite_nonzero_points,'downsampled_points':result.preprocessing.downsampled_points,'geometry_eigenvalues':result.preprocessing.geometry_eigenvalues,'latency_ms':result.preprocessing.latency_ms},
                'registration':None if r is None else {'source_timestamp_ns':r.source_timestamp_ns,'target_timestamp_ns':r.target_timestamp_ns,
                    'source_sensor_id':r.source_sensor_id,'target_sensor_id':r.target_sensor_id,'source_scan_id':r.source_scan_id,'target_scan_id':r.target_scan_id,
                    'source_provenance':r.source_provenance,'target_provenance':r.target_provenance,
                    'source_to_target':None if r.source_to_target is None else r.source_to_target.tolist(),'fitness':r.fitness,'inlier_rmse_m':r.inlier_rmse_m,
                    'correspondences':r.correspondences,'translation_m':r.translation_m,'rotation_rad':r.rotation_rad,'latency_ms':r.latency_ms,'status':r.status,'reason':r.reason},
                'provenance':result.provenance})
    return {'configuration':engine.config,'observations':len(items),'statuses':dict(counts),'preprocessing_ms':stats(pre),'registration_ms':stats(reg),'processing_ms':stats(elapsed),'fitness':stats(fitness),'rmse_m':stats(rmse),'inverse_consistency':inverse_errors,'trajectory':rows}


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--tune-only',action='store_true'); args=parser.parse_args()
    items,acquisition=read_scans(); print('loaded',len(items),flush=True)
    tuning=[]
    for method in ('point_to_point','point_to_plane'):
        for voxel in (.3,.5):
            for distance in (.8,1.5):
                output=run(items[:20],{'method':method,'voxel_size_m':voxel,'max_correspondence_m':distance},reciprocal=True)
                tuning.append(output); print('tuning',method,voxel,distance,output['statuses'],output['registration_ms'],flush=True)
    out={'dataset':'Newer College 2020 Ouster OS1-64 short experiment, 100 scans','acquisition_and_health':acquisition,
         'reference':'Stereo RS_C1 to LiDAR transform and conventions unverified; reference trajectory is not read and drift is not measured.',
         'tuning':tuning}
    if not args.tune_only:
        unavailable=NavigationFailureInterval('lidar',NavigationFailureMode.UNAVAILABLE,2_000_000_000,4_000_000_000)
        density=NavigationFailureInterval('lidar',NavigationFailureMode.REDUCED_DENSITY,2_000_000_000,4_000_000_000)
        out['scenarios']={'clean':run(items,with_trajectory=True),'disconnected':run(items,injector=NavigationFailureInjector((unavailable,)),with_trajectory=True),
                          'reduced_density':run(items,injector=NavigationFailureInjector((density,)),with_trajectory=True)}
        # Separately time acquisition+health+odometry with no cached observations.
        elapsed=[]; start=time.perf_counter(); engine=LidarOdometry()
        with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions/newer_college_01.json')) as pipeline:
            while True:
                t=time.perf_counter_ns(); item=pipeline.read()
                if item is None: break
                engine.process(item); elapsed.append((time.perf_counter_ns()-t)/1e6)
        wall=time.perf_counter()-start
        out['full_pipeline']={'observations':len(elapsed),'wall_seconds_including_initialization':wall,'observations_per_second':len(elapsed)/wall,'observation_ms':stats(elapsed),'process_memory':process_memory()}
    path=ROOT/('docs/LIDAR_TUNING.json' if args.tune_only else 'docs/LIDAR_ODOMETRY_RESULTS.json')
    path.write_text(json.dumps(out,indent=2,allow_nan=False),encoding='utf-8'); print('wrote',path,flush=True)


if __name__=='__main__': main()
