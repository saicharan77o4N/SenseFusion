"""Provisional navigation-stream quality and recovery using exact nanoseconds."""
from dataclasses import dataclass, replace
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from src.sensor_health import HealthState, Eligibility, RecoveryState


@dataclass(frozen=True)
class NavigationReliability:
    eligibility: Eligibility
    base_score: float | None
    recovery_state: RecoveryState
    recovery_factor: float
    effective_score: float | None
    distinct_samples: int
    healthy_ns: int


@dataclass(frozen=True)
class NavigationSensorHealth:
    sensor_id: str
    modality: str
    decision_timestamp_ns: int
    measurement_timestamp_ns: int | None
    age_ns: int | None
    availability: HealthState
    freshness: HealthState
    validity: HealthState
    signal_quality: HealthState
    temporal_stability: HealthState
    metrics: dict
    reasons: tuple
    provenance: dict
    reliability: NavigationReliability


@dataclass(frozen=True)
class NavigationHealthReport:
    timestamp_ns: int
    relative_timestamp_ns: int
    sensors: tuple


@dataclass(frozen=True)
class MonitoredNavigationObservation:
    observation: object
    health: NavigationHealthReport


class NavigationHealthMonitor:
    def __init__(self, config_path=None):
        path=Path(config_path) if config_path else Path(__file__).resolve().parents[2]/'config/navigation_health.json'
        self.config=json.loads(path.read_text(encoding='utf-8')); c=self.config
        modalities={'gps','lidar','imu'}
        if c.get('schema_version')!=1 or any(set(c[k])!=modalities for k in ('sensor_ids','max_age_ns','quality_penalty','stability_penalty','recovery')):
            raise ValueError('Invalid navigation health configuration')
        for m in modalities:
            req=c['recovery'][m]
            if (not isinstance(c['sensor_ids'][m],str) or not c['sensor_ids'][m] or type(c['max_age_ns'][m]) is not int or c['max_age_ns'][m]<0 or
                set(req)!={'samples','healthy_ns','max_gap_ns'} or type(req['samples']) is not int or req['samples']<2 or type(req['healthy_ns']) is not int or req['healthy_ns']<=0 or type(req['max_gap_ns']) is not int or req['max_gap_ns']<=0): raise ValueError('Invalid navigation recovery configuration')
            weights=[c['quality_penalty'][m],c['stability_penalty'][m]]
            if any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) or not 0<=x<=1 for x in weights) or sum(weights)>1: raise ValueError('Invalid navigation reliability weights')
        for k in ('gps_max_speed_m_s','lidar_min_extent_m','imu_max_acceleration_m_s2','imu_max_angular_velocity_rad_s'):
            if isinstance(c[k],bool) or not isinstance(c[k],(int,float)) or not math.isfinite(c[k]) or c[k]<=0: raise ValueError('Invalid navigation threshold')
        for k in ('lidar_min_points','imu_min_samples','imu_max_gap_ns'):
            if type(c[k]) is not int or c[k]<=0: raise ValueError('Invalid navigation threshold')
        if isinstance(c['lidar_min_valid_ratio'],bool) or not isinstance(c['lidar_min_valid_ratio'],(int,float)) or not 0<=c['lidar_min_valid_ratio']<=1: raise ValueError('Invalid valid ratio')
        self._last_time=None; self._history={}; self._recovery={}; self._identities=dict(c['sensor_ids'])

    def _score(self, modality, sensor, now, stamp, states, metrics, reasons, provenance):
        availability,freshness,validity,quality,stability=states
        if 'expected_initialization' in reasons:
            reliability=NavigationReliability(Eligibility.UNKNOWN,None,RecoveryState.NORMAL,0.,None,0,0)
            return NavigationSensorHealth(sensor,modality,now,None,None,*states,metrics,tuple(reasons),provenance,reliability)
        gates=states[:3]; bad=(HealthState.UNAVAILABLE,HealthState.STALE,HealthState.INVALID,HealthState.FAILED)
        eligibility=Eligibility.INELIGIBLE if any(s in bad for s in gates) else Eligibility.UNKNOWN if any(s not in (HealthState.HEALTHY,HealthState.RECOVERING) for s in gates) else Eligibility.ELIGIBLE
        base=0. if eligibility==Eligibility.INELIGIBLE else None if eligibility==Eligibility.UNKNOWN else max(0.,1.-(self.config['quality_penalty'][modality] if quality==HealthState.DEGRADED else 0.)-(self.config['stability_penalty'][modality] if stability==HealthState.DEGRADED else 0.))
        state=self._recovery.get(modality)
        if state is None: state={'sensor':sensor,'status':RecoveryState.NORMAL,'last':None,'watermark':None,'first':None,'count':0}; self._recovery[modality]=state
        if state['sensor']!=sensor:
            state={'sensor':sensor,'status':RecoveryState.UNAVAILABLE,'last':None,'watermark':None,'first':None,'count':0}; self._recovery[modality]=state
        if eligibility!=Eligibility.ELIGIBLE:
            state['status']=RecoveryState.UNAVAILABLE; state['count']=0; state['first']=None
            candidates=[v for v in (state['watermark'],state['last'],stamp if type(stamp) is int and stamp<=now else None) if v is not None]
            if candidates: state['watermark']=max(candidates)
            factor=0.
        else:
            if state['status']==RecoveryState.UNAVAILABLE: state['status']=RecoveryState.RECOVERING
            new=type(stamp) is int and (state['last'] is None or stamp>state['last']) and (state['watermark'] is None or stamp>state['watermark'])
            if state['status']==RecoveryState.RECOVERING:
                req=self.config['recovery'][modality]
                if new and state['first'] is not None and stamp-state['last']>req['max_gap_ns']:
                    state['count']=0; state['first']=None; reasons=(*reasons,'recovery_gap_reset')
                if quality==HealthState.DEGRADED:
                    state['count']=0; state['first']=None
                    if type(stamp) is int: state['watermark']=max(stamp,state['watermark'] if state['watermark'] is not None else stamp)
                    reasons=(*reasons,'recovery_quality_not_healthy')
                elif new:
                    state['last']=stamp; state['count']+=1
                    if state['first'] is None: state['first']=stamp
                duration=0 if state['first'] is None else state['last']-state['first']
                factor=min(1.,state['count']/req['samples'],duration/req['healthy_ns'])
                if factor==1.: state['status']=RecoveryState.RESTORED
            else:
                if new:
                    state['last']=stamp
                    if state['status']==RecoveryState.RESTORED: state['status']=RecoveryState.NORMAL
                factor=1.
        duration=0 if state['first'] is None else state['last']-state['first']
        effective=None if base is None else base*factor
        if eligibility==Eligibility.ELIGIBLE and state['status']==RecoveryState.RECOVERING and state['watermark'] is not None and stamp<=state['watermark']:
            eligibility=Eligibility.INELIGIBLE; effective=0.; reasons=(*reasons,'retained_before_interruption')
        reliability=NavigationReliability(eligibility,base,state['status'],factor,effective,state['count'],duration)
        return NavigationSensorHealth(sensor,modality,now,stamp,now-stamp if type(stamp) is int and stamp<=now else None,*states,metrics,tuple(reasons),provenance,reliability)

    def assess(self, obs):
        now=obs.timestamp_ns
        if type(now) is not int or type(obs.relative_timestamp_ns) is not int or obs.relative_timestamp_ns<0 or (self._last_time is not None and now<self._last_time): raise ValueError('Navigation decision time must be nondecreasing integer nanoseconds')
        self._last_time=now
        return NavigationHealthReport(now,obs.relative_timestamp_ns,tuple(self._assess_one(obs,m) for m in ('gps','lidar','imu')))

    def _assess_one(self,obs,modality):
        now=obs.timestamp_ns; c=self.config; unknown=HealthState.UNKNOWN; healthy=HealthState.HEALTHY
        sensor=self._identities[modality]; stamp=None; metrics={}; reasons=[]; provenance=dict(obs.provenance)
        availability=freshness=validity=quality=stability=unknown
        if modality=='gps':
            selection=obs.gps; value=None if selection is None else selection.reading
            if value is None: availability=HealthState.UNAVAILABLE; reasons.append('gps_missing')
            else:
                stamp=value.timestamp_ns; availability=healthy
                causal=type(stamp) is int and stamp<=now and type(value.relative_timestamp_ns) is int and value.relative_timestamp_ns==stamp-(now-obs.relative_timestamp_ns) and type(selection.age_ns) is int and selection.age_ns>=0 and selection.age_ns==now-stamp and selection.state in ('new','previous','stale')
                freshness=(HealthState.INVALID if not causal else HealthState.STALE if selection.state=='stale' or selection.age_ns>c['max_age_ns']['gps'] else healthy)
                valid=len(value.position_m)==3 and all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) for x in value.position_m) and bool(value.coordinate_frame)
                prev=self._history.get(modality)
                if prev and value.coordinate_frame!=prev[2]:
                    valid=False; reasons.append('gps_coordinate_frame_changed')
                if prev and stamp==prev[0] and (value.measurement_id!=prev[3] or value.position_m!=prev[1]):
                    valid=False; reasons.append('gps_measurement_identity_changed')
                validity=healthy if valid else HealthState.INVALID
                provenance={'source':value.provenance,'coordinate_frame':value.coordinate_frame}
                if causal and valid:
                    stability=healthy; quality=unknown
                    if prev and stamp==prev[0]:
                        quality=prev[4]; metrics.update(prev[5]); metrics['repeated_measurement']=1
                        if quality==HealthState.DEGRADED: reasons.append('unexpected_position_jump')
                    elif freshness==healthy and prev and stamp>prev[0]:
                        speed=math.dist(value.position_m,prev[1])/((stamp-prev[0])/1e9); metrics['speed_m_s']=speed
                        quality=healthy
                        if value.position_m==prev[1]: metrics['repeated_position']=1
                        if speed>c['gps_max_speed_m_s']: quality=HealthState.DEGRADED; reasons.append('unexpected_position_jump')
                    if freshness==healthy and (prev is None or stamp>prev[0]): self._history[modality]=(stamp,value.position_m,value.coordinate_frame,value.measurement_id,quality,dict(metrics))
        elif modality=='lidar':
            value=obs.lidar
            if value is None: availability=HealthState.UNAVAILABLE; reasons.append('lidar_missing')
            else:
                sensor=value.sensor_id
                if self._identities[modality]!=sensor: self._history.pop(modality,None)
                self._identities[modality]=sensor; stamp=value.timestamp_ns; availability=healthy
                freshness=HealthState.INVALID if type(stamp) is not int or stamp>now or type(value.relative_timestamp_ns) is not int or value.relative_timestamp_ns!=stamp-(now-obs.relative_timestamp_ns) else HealthState.STALE if now-stamp>c['max_age_ns'][modality] else healthy
                xyz=value.xyz
                if not isinstance(xyz,np.ndarray) or xyz.ndim!=2 or xyz.shape[1]!=3 or not (np.issubdtype(xyz.dtype,np.integer) or np.issubdtype(xyz.dtype,np.floating)) or len(xyz)!=value.point_count:
                    validity=HealthState.INVALID; reasons.append('invalid_scan_shape')
                else:
                    finite=np.isfinite(xyz).all(axis=1); nonzero=np.any(xyz!=0,axis=1)&finite; count=int(nonzero.sum()); ratio=count/len(xyz) if len(xyz) else 0.
                    valid_xyz=xyz[nonzero]; extent=np.ptp(valid_xyz,axis=0) if count else np.zeros(3)
                    metrics={'point_count':len(xyz),'nonfinite_points':int((~finite).sum()),'zero_xyz_points':int((finite&~nonzero).sum()),'reported_zero_range_returns':value.zero_range_returns,'valid_nonzero_points':count,'valid_ratio':ratio,'extent_m':tuple(float(x) for x in extent)}
                    validity=healthy if finite.all() and len(xyz)>0 and count>0 else HealthState.INVALID
                    if count==0: reasons.append('no_finite_nonzero_points')
                    quality=HealthState.DEGRADED if count<c['lidar_min_points'] or ratio<c['lidar_min_valid_ratio'] or max(extent)<c['lidar_min_extent_m'] else healthy
                    digest=hashlib.blake2b(np.ascontiguousarray(xyz).view(np.uint8),digest_size=16).digest()
                    prev=self._history.get(modality)
                    if prev and stamp==prev[0]:
                        metrics['repeated_measurement']=1
                        if digest!=prev[1] or value.scan_id!=prev[3]:
                            validity=HealthState.INVALID; reasons.append('lidar_measurement_identity_changed')
                            stability=unknown
                        else: stability=prev[2]
                    else: stability=HealthState.DEGRADED if prev and stamp!=prev[0] and digest==prev[1] else healthy
                    if freshness==healthy and validity==healthy and (prev is None or stamp>prev[0]): self._history[modality]=(stamp,digest,stability,value.scan_id)
                    if quality==HealthState.DEGRADED: reasons.append('low_density_or_spatial_extent')
                    if stability==HealthState.DEGRADED: reasons.append('possible_repeated_scan_content')
                provenance=dict(value.provenance)
        else:
            samples=obs.imu_readings; previous=obs.previous_scan_timestamp_ns
            if samples: sensor=samples[0].sensor_id; self._identities[modality]=sensor
            if obs.imu_availability=='initializing' and previous is None and not samples:
                reasons.append('expected_initialization')
            elif obs.imu_availability=='unavailable': availability=HealthState.UNAVAILABLE; reasons.append('imu_unavailable')
            else:
                availability=healthy if samples else HealthState.UNAVAILABLE
                if not samples: reasons.append('empty_imu_interval')
                else:
                    times=[s.timestamp_ns for s in samples]; stamp=times[-1]
                    ordered=(obs.imu_availability=='available' and type(previous) is int and previous<now and all(type(t) is int for t in times) and all(previous<t<=now for t in times) and all(a<b for a,b in zip(times,times[1:])) and all(s.sensor_id==sensor and type(s.relative_timestamp_ns) is int and s.relative_timestamp_ns==s.timestamp_ns-(now-obs.relative_timestamp_ns) for s in samples))
                    finite=all(len(s.acceleration_m_s2)==3 and len(s.angular_velocity_rad_s)==3 and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (*s.acceleration_m_s2,*s.angular_velocity_rad_s)) for s in samples)
                    validity=healthy if ordered and finite else HealthState.INVALID
                    freshness=HealthState.INVALID if not ordered else HealthState.STALE if now-stamp>c['max_age_ns']['imu'] else healthy
                    if ordered and finite:
                        gaps=[b-a for a,b in zip([previous]+times,times+[now])]; max_gap=max(gaps)
                        acc=max(math.sqrt(sum(v*v for v in s.acceleration_m_s2)) for s in samples); gyro=max(math.sqrt(sum(v*v for v in s.angular_velocity_rad_s)) for s in samples)
                        metrics={'sample_count':len(samples),'max_gap_ns':max_gap,'max_acceleration_m_s2':acc,'max_angular_velocity_rad_s':gyro}
                        quality=HealthState.DEGRADED if len(samples)<c['imu_min_samples'] or max_gap>c['imu_max_gap_ns'] or acc>c['imu_max_acceleration_m_s2'] or gyro>c['imu_max_angular_velocity_rad_s'] else healthy
                        stability=unknown
                        if quality==HealthState.DEGRADED: reasons.append('imu_gap_count_or_signal_warning')
        states=(availability,freshness,validity,quality,stability)
        reasons.extend(name+':'+state.value for name,state in zip(('availability','freshness','validity','signal_quality','temporal_stability'),states))
        return self._score(modality,sensor,now,stamp,states,metrics,reasons,provenance)


class NavigationHealthPipeline:
    def __init__(self, pipeline, monitor=None, injector=None):
        self.pipeline=pipeline
        try:
            self.monitor=monitor or NavigationHealthMonitor(); self.injector=injector; self.injection_state=None
        except BaseException:
            pipeline.close()
            raise
    def read(self, *, operator_overrides=None):
        item=self.pipeline.read()
        if item is None: return None
        if self.injector is not None:
            if operator_overrides is not None:
                self.injector.set_operator_overrides(operator_overrides, item.relative_timestamp_ns)
            item, self.injection_state = self.injector.apply(item)
        return MonitoredNavigationObservation(item,self.monitor.assess(item))
    def close(self): self.pipeline.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
