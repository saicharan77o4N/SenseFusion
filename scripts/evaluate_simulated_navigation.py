"""Step 37C.3: short actual Open3D navigation replay, no truth-fed poses."""
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from src.simulation import SimulatedSensors
from src.simulation.navigation import SimulatedNavigation
from src.simulation.sensors import NS
from src.navigation.adaptive_navigation import NavigationMode


def evaluate():
    config = json.loads((ROOT/'config/simulation/sensors_37b.json').read_text())
    # A bounded 5-second smoke test. Full mission scenarios belong to 37D.
    intervals = [('gps',1.,1.6), ('lidar',2.,2.6),
                 *((m,3.,3.6) for m in ('gps','lidar','imu'))]
    config['failures'] = [dict(modality=m,mode='unavailable',start_ns=round(a*NS),end_ns=round(b*NS)) for m,a,b in intervals]
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/'sensor_config.json'; path.write_text(json.dumps(config),encoding='utf-8')
        source=SimulatedSensors(config_path=path); nav=SimulatedNavigation()
        modes=Counter(); counts=Counter(); segments=set(); times=[]; phases={}
        start=time.perf_counter(); last=None
        while (stamp:=source.next_sample_ns()) is not None and stamp<=5*NS:
            poll=source.poll(stamp); counts['polls']+=1
            before=time.perf_counter_ns(); result=nav.process(poll)
            if result is None: continue
            times.append((time.perf_counter_ns()-before)/1e6)
            counts['navigation_ticks']+=1
            d=result.decision; state=d.state
            modes[d.mode.value]+=1
            counts['lidar_source_ticks']+=int('lidar' in d.active_sources)
            counts['imu_source_ticks']+=int('imu' in d.active_sources)
            counts['position_ticks']+=int(state.position_m is not None)
            counts['orientation_ticks']+=int(state.orientation is not None)
            counts['continuous_ticks']+=int(state.continuity)
            if state.segment is not None: segments.add(state.segment)
            phase=('gps_outage' if NS<=stamp<1_600_000_000 else 'lidar_outage' if 2*NS<=stamp<2_600_000_000 else
                   'total_outage' if 3*NS<=stamp<3_600_000_000 else 'clean_or_recovery')
            pc=phases.setdefault(phase,Counter()); pc['ticks']+=1;pc[d.mode.value]+=1
            if phase=='total_outage':
                pc['abstained']+=int(d.mode==NavigationMode.UNAVAILABLE and state.position_m is None and state.orientation is None)
            if last is not None and stamp<=last: raise RuntimeError('Nonadvancing decision')
            last=stamp
        checks={'exact_tick_count':counts['navigation_ticks']==51,
                'total_outage_abstention':phases.get('total_outage',{}).get('abstained')==6,
                'actual_lidar_used':counts['lidar_source_ticks']>0,
                'actual_lidar_continuity':counts['continuous_ticks']>0}
        report=dict(checks=checks,counts=dict(counts),modes=dict(modes),segments=sorted(segments),
                    phases={k:dict(v) for k,v in phases.items()},wall_seconds=time.perf_counter()-start,
                    navigation_median_ms=float(np.median(times)),navigation_p95_ms=float(np.percentile(times,95)),
                    notes=['Synthetic measurements, actual navigation algorithms; no accuracy claim.',
                           'GPS alignment disabled; IMU translation not initialized from truth.'])
        print(json.dumps(report,indent=2,allow_nan=False))
        if not all(checks.values()): raise SystemExit('Smoke checks failed; inspect results before integration.')


if __name__=='__main__': evaluate()
