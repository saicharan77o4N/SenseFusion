"""Step 32F comparative replay; reference poses never enter inference."""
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

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from src.acquisition.imu_sensor import ImuReading
from src.acquisition.mission_loader import build_pipeline
from src.navigation import NavigationHealthPipeline, NavigationFailureInjector, NavigationFailureInterval, NavigationFailureMode
from src.navigation.adaptive_navigation import AdaptiveNavigationEngine
from src.navigation.health import MonitoredNavigationObservation
from src.navigation.imu_motion import ImuMotionEstimator, LidarImuExtrinsic, so3_exp
from src.navigation.lidar_odometry import OdometryStatus
from src.sensor_health import Eligibility


START=2_000_000_000; END=4_000_000_000
ARMS={'gps_only':{'gps'},'lidar_only':{'lidar'},'adaptive':{'gps','lidar','imu'}}


def masked(item,allowed):
    sensors=tuple(s if s.modality in allowed else replace(s,reliability=replace(s.reliability,eligibility=Eligibility.INELIGIBLE,effective_score=0.)) for s in item.health.sensors)
    return replace(item,health=replace(item.health,sensors=sensors))


def row(decision,relative_ns,elapsed,engine):
    state=decision.state
    horizon=None if engine.imu.anchor_time is None else (state.timestamp_ns-engine.imu.anchor_time)/1e9
    # A same-decision LiDAR reanchor can replace the prior prediction's anchor
    # after it was computed. Do not report that overwritten age as zero.
    if horizon is not None and horizon<=0: horizon=None
    return {'timestamp_ns':state.timestamp_ns,'relative_ns':relative_ns,'position_m':state.position_m,
        'position_frame':state.position_frame,'position_timestamp_ns':state.position_timestamp_ns,
        'orientation_available':state.orientation is not None,'orientation_frame':state.orientation_frame,'orientation_kind':state.orientation_kind,
        'position_kind':state.position_kind,'continuity':state.continuity,'position_uncertainty_m':state.position_uncertainty_m,
        'orientation_uncertainty_rad':state.orientation_uncertainty_rad,'segment':state.segment,'mode':decision.mode.value,
        'sources':decision.active_sources,'reliability':dict(decision.reliability),'reasons':decision.reasons,
        'provenance':decision.provenance,
        'prediction_horizon_s':None if state.position_kind!='predicted' and state.orientation_kind!='predicted' else horizon,
        'processing_ms':elapsed}


def summary(rows):
    def distribution(name):
        values=[r[name] for r in rows if r[name] is not None]
        return None if not values else {'n':len(values),'median':float(np.median(values)),'p95':float(np.percentile(values,95)),'max':float(max(values))}
    transitions=[]; previous=None
    for r in rows:
        key=(r['mode'],tuple(r['sources']),r['position_frame'])
        if key!=previous: transitions.append({'relative_ns':r['relative_ns'],'mode':r['mode'],'sources':r['sources'],'position_frame':r['position_frame']}); previous=key
    return {'decisions':len(rows),'position_available':sum(r['position_m'] is not None for r in rows),
        'orientation_available':sum(r['orientation_available'] for r in rows),
        'navigation_available':sum(r['position_m'] is not None or r['orientation_available'] for r in rows),
        'continuous_position':sum(r['continuity'] for r in rows),'prediction_positions':sum(r['position_kind']=='predicted' for r in rows),
        'prediction_orientations':sum(r['orientation_kind']=='predicted' for r in rows),
        'max_prediction_horizon_s':max([r['prediction_horizon_s'] for r in rows if r['prediction_horizon_s'] is not None],default=None),
        'uncertainty_limit_rejections':dict(Counter(reason for r in rows for reason in r['reasons'] if 'uncertainty_limit' in reason)),
        'position_uncertainty_m':distribution('position_uncertainty_m'),'orientation_uncertainty_rad':distribution('orientation_uncertainty_rad'),
        'processing_ms':distribution('processing_ms'),'modes':dict(Counter(r['mode'] for r in rows)),'transitions':transitions}


def recorded(mission,scenario):
    modalities={'clean':(), 'gps_failure':('gps',),'lidar_failure':('lidar',),'imu_failure':('imu',),'simultaneous_failure':('gps','lidar','imu')}[scenario]
    intervals=[NavigationFailureInterval(m,NavigationFailureMode.UNAVAILABLE,START,END) for m in modalities]
    injector=NavigationFailureInjector(intervals) if intervals else None
    engines={arm:AdaptiveNavigationEngine() for arm in ARMS}; results={arm:[] for arm in ARMS}
    with NavigationHealthPipeline(build_pipeline(ROOT/'config/missions'/f'{mission}.json'),injector=injector) as pipeline:
        while (item:=pipeline.read()) is not None:
            for arm,allowed in ARMS.items():
                selected=masked(item,allowed); begin=time.perf_counter_ns(); decision=engines[arm].process(selected)
                elapsed=(time.perf_counter_ns()-begin)/1e6
                results[arm].append(row(decision,item.observation.relative_timestamp_ns,elapsed,engines[arm]))
    out={}
    for arm,rows in results.items():
        phases={'all':rows,'before':[r for r in rows if r['relative_ns']<START],
                'failure':[r for r in rows if START<=r['relative_ns']<END],
                'restoration':[r for r in rows if r['relative_ns']>=END]}
        out[arm]={'phases':{k:summary(v) for k,v in phases.items()},'rows':rows}
    return out


def truth(t): return np.array((1.2*t,1.2*(1-math.cos(1.4*t)),.05*t))
def acceleration(t): return np.array((0.,2.352*math.cos(1.4*t),0.))


class SyntheticOdometry:
    def __init__(self): self.segment=-1; self.last_good=False; self.origin=None; self.origins={}
    def process(self,item):
        obs=item.observation; health=next(s for s in item.health.sensors if s.modality=='lidar')
        if health.reliability.effective_score<=0:
            self.last_good=False
            return N(status=OdometryStatus.REJECTED,timestamp_ns=obs.timestamp_ns,local_pose=None,segment=None,continuity=False)
        p=np.asarray(obs.lidar.position)
        if not self.last_good:
            self.segment+=1; self.origin=p.copy(); self.origins[self.segment]=p.copy(); status=OdometryStatus.INITIALIZED; continuous=False
        else: status=OdometryStatus.ACCEPTED; continuous=True
        self.last_good=True; pose=np.eye(4); pose[:3,3]=p-self.origin
        return N(status=status,timestamp_ns=obs.timestamp_ns,local_pose=pose,segment=self.segment,continuity=continuous,
                 frame='os1_lidar',registration=N(inlier_rmse_m=.01))


def sensor(name,now,stamp,score):
    return N(modality=name,decision_timestamp_ns=now,measurement_timestamp_ns=stamp,sensor_id='ouster_imu' if name=='imu' else name,
             reliability=N(eligibility=Eligibility.ELIGIBLE if score>0 else Eligibility.INELIGIBLE,effective_score=score))


def recovery(t,failures):
    for start,end in failures:
        if start<=t<end: return 0.
    restored=[end for start,end in failures if end<=t]
    return min(1.,max(0.,(t-max(restored))/.4)) if restored else 1.


def synthetic():
    origin=1_500_000_000_000_000_000; ext=LidarImuExtrinsic(np.eye(4),np.eye(4),'synthetic_colocated')
    rotation=so3_exp((.1,-.2,.4)); translation=np.array((4.,-3.,2.)); rng=np.random.default_rng(3206)
    engines={}; odometers={}; results={arm:[] for arm in ARMS}; reading=None
    for arm in ARMS:
        odometers[arm]=SyntheticOdometry(); imu=ImuMotionEstimator()
        if arm=='adaptive': imu.initialize(origin,rotation_world_from_imu=np.eye(3),position_m=truth(0),velocity_m_s=(1.2,0.,.05),gravity_world_m_s2=(0.,0.,-9.80665),coordinate_frame='lidar_segment_0')
        engines[arm]=AdaptiveNavigationEngine(odometry=odometers[arm],imu=imu,extrinsic=ext,gps_lidar_origins_compatible=True)
    failures={'gps':[(2.,2.6),(3.7,3.8),(5.4,5.8)],'lidar':[(3.,3.8),(5.4,5.8)],'imu':[(4.6,5.1),(5.4,5.8)]}
    for i in range(81):
        t=i/10; stamp=origin+i*100_000_000; gps_score=recovery(t,failures['gps']); lidar_score=recovery(t,failures['lidar']); imu_score=recovery(t,failures['imu'])
        gps_failed=any(a<=t<b for a,b in failures['gps'])
        if i%2==0 and not gps_failed:
            p=rotation@truth(t)+translation+rng.normal(0,.01,3)
            reading=N(measurement_id='gps_'+str(i),timestamp_ns=stamp,position_m=tuple(p),coordinate_frame='synthetic_gps',horizontal_std_m=.1,vertical_std_m=.1)
        selection=None if gps_failed or reading is None else N(reading=reading,age_ns=stamp-reading.timestamp_ns,state='new' if reading.timestamp_ns==stamp else 'previous')
        samples=tuple(ImuReading(origin+i*100_000_000-(10-j)*10_000_000,i*100_000_000-(10-j)*10_000_000,(0.,0.,0.),tuple(acceleration(t-.1+j*.01)+np.array((0,0,9.80665)))) for j in range(1,11)) if i and imu_score>0 else ()
        obs=N(timestamp_ns=stamp,relative_timestamp_ns=i*100_000_000,previous_scan_timestamp_ns=stamp-100_000_000 if i else None,
              imu_availability='available' if samples else 'initializing' if i==0 else 'unavailable',imu_readings=samples,
              lidar=N(position=truth(t)),gps=selection)
        for arm,allowed in ARMS.items():
            gs=gps_score if 'gps' in allowed and selection is not None else 0.; ls=lidar_score if 'lidar' in allowed else 0.; ims=imu_score if 'imu' in allowed and i else 0.
            sensors=(sensor('gps',stamp,None if selection is None else reading.timestamp_ns,gs),sensor('lidar',stamp,stamp,ls),sensor('imu',stamp,stamp if samples else None,ims))
            item=N(observation=obs,health=N(timestamp_ns=stamp,sensors=sensors)); begin=time.perf_counter_ns(); decision=engines[arm].process(item)
            elapsed=(time.perf_counter_ns()-begin)/1e6; r=row(decision,i*100_000_000,elapsed,engines[arm]); r['injected_scores']={'gps':gs,'lidar':ls,'imu':ims}
            r['gps_alignment_available']=engines[arm].aligner.alignment is not None
            r['correction_m']=engines[arm].position_correction.tolist()
            r['truth_world_position_m']=truth(t).tolist(); r['world_position_m']=None
            if r['position_kind']=='predicted':
                raw=engines[arm].imu.predict(stamp).state.position_m
                r['uncorrected_imu_position_m']=raw
            r['error_m']=None
            if r['position_m'] is not None:
                if r['position_frame']=='synthetic_gps':
                    expected=rotation@truth((r['position_timestamp_ns']-origin)/1e9)+translation
                    r['world_position_m']=(rotation.T@(np.asarray(r['position_m'])-translation)).tolist()
                elif r['segment'] in odometers[arm].origins:
                    expected=truth(t)-odometers[arm].origins[r['segment']]
                    r['world_position_m']=(np.asarray(r['position_m'])+odometers[arm].origins[r['segment']]).tolist()
                else: expected=None
                if expected is not None: r['error_m']=float(np.linalg.norm(np.asarray(r['position_m'])-expected))
            results[arm].append(r)
    def errors_by_frame(rows):
        return {frame:{'count':len(values),'rmse_m':float(np.sqrt(np.mean(np.square(values))))}
                for frame in sorted({r['position_frame'] for r in rows if r['error_m'] is not None})
                if (values:=[r['error_m'] for r in rows if r['error_m'] is not None and r['position_frame']==frame])}
    return {'description':'Controlled exact LiDAR poses in independent local segments, explicitly co-located GPS/IMU/LiDAR, simulated GPS noise and preinitialized true IMU translation. Scores use a prescribed 0.4-second recovery ramp.',
        'failures_s':failures,'arms':{arm:{'summary':summary(rows),'position_error_by_frame':errors_by_frame(rows),
            'compared_at_own_position_timestamps':True,'rows':rows} for arm,rows in results.items()}}


def plot(data):
    os.environ.setdefault('MPLCONFIGDIR',str(ROOT/'outputs/matplotlib'))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,2,figsize=(12,9))
    for line,(mission,scenarios) in enumerate(data['recorded'].items()):
        for col,(title,arms) in enumerate((('LiDAR segment 0',('lidar_only','adaptive')),('GPS observation frame',('gps_only',)))):
            ax=axes[line,col]; plotted=False
            for arm in arms:
                rows=scenarios['clean'][arm]['rows']
                p=np.asarray([r['position_m'] for r in rows if r['position_m'] is not None and (r['position_frame']=='lidar_segment_0' if col==0 else arm=='gps_only')])
                if len(p): ax.plot(p[:,0],p[:,1],label=arm); plotted=True
            ax.set(title=mission+': '+title,xlabel='x (m)',ylabel='y (m)')
            if plotted: ax.legend(fontsize=7)
            else: ax.text(.5,.5,'No position observations',ha='center',va='center',transform=ax.transAxes)
    fig.tight_layout(); fig.savefig(ROOT/'outputs/adaptive_navigation_recorded.png',dpi=150); plt.close(fig)
    fig,axes=plt.subplots(2,1,figsize=(11,7),sharex=True)
    for arm,entry in data['synthetic']['arms'].items():
        rows=entry['rows']; axes[0].plot([r['relative_ns']/1e9 for r in rows],[r['error_m'] if r['error_m'] is not None else np.nan for r in rows],label=arm)
        axes[1].step([r['relative_ns']/1e9 for r in rows],[int(r['position_m'] is not None) for r in rows],where='post',label=arm)
    axes[0].set(ylabel='Position error (m)',title='Synthetic: errors in each compatible native frame'); axes[1].set(xlabel='Time (s)',ylabel='Position available',ylim=(-.1,1.1))
    for ax in axes: ax.legend(); ax.grid(alpha=.3)
    fig.tight_layout(); fig.savefig(ROOT/'outputs/adaptive_navigation_synthetic.png',dpi=150); plt.close(fig)
    fig,ax=plt.subplots(figsize=(8,6)); rows=data['synthetic']['arms']['adaptive']['rows']
    truth_points=np.asarray([r['truth_world_position_m'] for r in rows]); ax.plot(truth_points[:,0],truth_points[:,1],label='synthetic truth',color='black',linestyle='--')
    for frame in sorted({r['position_frame'] for r in rows if r['world_position_m'] is not None}):
        selected=[r for r in rows if r['position_frame']==frame and r['world_position_m'] is not None]
        points=np.asarray([r['world_position_m'] for r in selected]); ax.scatter(points[:,0],points[:,1],s=12,label=frame)
    ax.set(title='Synthetic trajectory in known truth frame',xlabel='x (m)',ylabel='y (m)'); ax.axis('equal'); ax.legend(); fig.tight_layout()
    fig.savefig(ROOT/'outputs/adaptive_navigation_synthetic_trajectory.png',dpi=150); plt.close(fig)


def main():
    data={'recorded':{},'synthetic':synthetic(),'limitations':['Recorded GPS and local LiDAR frames and physical origins are not aligned; no reference poses are loaded.',
        'Recorded IMU translation is not initialized. Synthetic uses controlled poses, explicit compatible origins and supplied true initial IMU state.',
        'Reliability and uncertainty are provisional; synthetic recovery uses prescribed scores.']}
    for mission in ('newer_college_01','newer_college_extended_12_23'):
        data['recorded'][mission]={}
        for scenario in ('clean','gps_failure','lidar_failure','imu_failure','simultaneous_failure'):
            data['recorded'][mission][scenario]=recorded(mission,scenario)
            print('completed',mission,scenario,flush=True)
    path=ROOT/'docs/ADAPTIVE_NAVIGATION_COMPARISON_RESULTS.json'; path.write_text(json.dumps(data,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    plot(data); print('wrote',path,flush=True)


if __name__=='__main__':main()
