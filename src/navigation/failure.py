"""Optional navigation playback transforms; labels never enter health decisions."""
from dataclasses import dataclass, replace
from enum import Enum
import numpy as np
from src.acquisition.gps_sensor import GpsSelection


class NavigationFailureMode(str,Enum):
    UNAVAILABLE='unavailable'
    STALE='stale'
    REDUCED_DENSITY='reduced_density'
    MISSING_SAMPLES='missing_samples'


@dataclass(frozen=True)
class NavigationFailureInterval:
    modality: str
    mode: NavigationFailureMode
    start_ns: int
    end_ns: int
    def __post_init__(self):
        allowed={'gps':{NavigationFailureMode.UNAVAILABLE,NavigationFailureMode.STALE},
                 'lidar':{NavigationFailureMode.UNAVAILABLE,NavigationFailureMode.REDUCED_DENSITY},
                 'imu':{NavigationFailureMode.UNAVAILABLE,NavigationFailureMode.MISSING_SAMPLES}}
        if self.modality not in allowed or self.mode not in allowed[self.modality] or type(self.start_ns) is not int or type(self.end_ns) is not int or self.start_ns<0 or self.end_ns<=self.start_ns: raise ValueError('Invalid navigation failure interval')


@dataclass(frozen=True)
class NavigationInjectionState:
    relative_timestamp_ns: int
    active: tuple
    restored: tuple


class NavigationFailureInjector:
    def __init__(self, intervals=(), *, density_fraction=.05):
        self.intervals=tuple(intervals)
        if any(not isinstance(x,NavigationFailureInterval) for x in self.intervals) or isinstance(density_fraction,bool) or not isinstance(density_fraction,(float,int)) or not 0<=density_fraction<=1: raise ValueError('Invalid navigation injector configuration')
        self.density_fraction=float(density_fraction); self._manual={}; self._manual_history=[]; self._last_time=None; self._previous=set(); self._gps=None
        self._operator_disabled = frozenset()
        self._gps_restored_ns = None

    def set_operator_overrides(self, disabled, relative_ns):
        if 'gps' in self._operator_disabled - disabled:
            self._gps_restored_ns = relative_ns
        if 'gps' in disabled:
            self._gps = None
        self._operator_disabled = disabled

    def scheduled_failures(self, now):
        result = {}
        for interval in self.intervals:
            if interval.start_ns <= now < interval.end_ns:
                if result.get(interval.modality) != NavigationFailureMode.UNAVAILABLE.value:
                    result[interval.modality] = interval.mode.value
        return result
    def disable(self,modality,relative_ns):
        self._manual_time(modality,relative_ns); self._manual.setdefault(modality,relative_ns)
    def enable(self,modality,relative_ns):
        self._manual_time(modality,relative_ns); start=self._manual.pop(modality,None)
        if start is not None and relative_ns>start: self._manual_history.append((modality,start,relative_ns))
    def _manual_time(self,modality,now):
        if modality not in ('gps','lidar','imu') or type(now) is not int or now<0 or (self._last_time is not None and now<self._last_time): raise ValueError('Invalid manual navigation control time')
        self._last_time=now
    def apply(self,obs):
        now=obs.relative_timestamp_ns
        if type(now) is not int or now<0 or (self._last_time is not None and now<self._last_time): raise ValueError('Failure injection times must be nondecreasing')
        self._last_time=now
        active={(x.modality,x.mode) for x in self.intervals if x.start_ns<=now<x.end_ns}
        active.update((m,NavigationFailureMode.UNAVAILABLE) for m in set(self._manual) | self._operator_disabled)
        modes={m:(NavigationFailureMode.UNAVAILABLE if (m,NavigationFailureMode.UNAVAILABLE) in active else next((x for mod,x in active if mod==m),None)) for m in ('gps','lidar','imu')}
        gps=obs.gps; lidar=obs.lidar; samples=obs.imu_readings; imu_state=obs.imu_availability
        if (modes['gps'] == NavigationFailureMode.UNAVAILABLE or
            (self._gps_restored_ns is not None and gps is not None and gps.reading is not None
             and gps.reading.timestamp_ns - (obs.timestamp_ns - now) < self._gps_restored_ns)):
            gps = GpsSelection(None, None, 'unavailable', False)
        elif modes['gps']==NavigationFailureMode.STALE:
            gps=GpsSelection(self._gps,obs.timestamp_ns-self._gps.timestamp_ns,'stale',False) if self._gps is not None else GpsSelection(None,None,'unavailable',False)
        elif gps is not None and gps.reading is not None: self._gps=gps.reading
        if modes['lidar']==NavigationFailureMode.UNAVAILABLE: lidar=None
        elif modes['lidar']==NavigationFailureMode.REDUCED_DENSITY and lidar is not None:
            xyz=lidar.xyz.copy(); keep=int(len(xyz)*self.density_fraction); xyz[keep:]=0; xyz.flags.writeable=False
            lidar=replace(lidar,xyz=xyz,nonfinite_points=int((~np.isfinite(xyz).all(axis=1)).sum()),zero_range_returns=None,xyz_min=None,xyz_max=None)
        if modes['imu']==NavigationFailureMode.UNAVAILABLE: samples=(); imu_state='unavailable'
        else:
            origin=obs.timestamp_ns-obs.relative_timestamp_ns
            spans=[(x.start_ns,x.end_ns) for x in self.intervals if x.modality=='imu' and x.mode in (NavigationFailureMode.MISSING_SAMPLES,NavigationFailureMode.UNAVAILABLE)]
            spans.extend((a,b) for m,a,b in self._manual_history if m=='imu')
            if spans:
                filtered=tuple(s for s in samples if not any(a<=s.timestamp_ns-origin<b for a,b in spans))
                if imu_state=='available' and len(filtered)!=len(samples) and not filtered:
                    imu_state='empty_interval'
                samples=filtered
        current={m for m,mode in modes.items() if mode is not None}; restored=tuple(sorted(self._previous-current)); self._previous=current
        result=replace(obs,lidar=lidar,gps=gps,imu_readings=samples,imu_availability=imu_state)
        return result,NavigationInjectionState(now,tuple(sorted((m,mode.value) for m,mode in modes.items() if mode is not None)),restored)
