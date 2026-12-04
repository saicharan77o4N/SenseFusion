"""Step 37C.5: complete synthetic runtime and playback, unpaced."""
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from src.runtime import create_simulated_runtime, PlaybackController, browser_payload
from src.simulation.sensors import NS


def evaluate():
    settings = json.loads((ROOT/'config/simulation/sensors_37b.json').read_text(encoding='utf-8'))
    settings['failures'] = [dict(modality=m,mode='unavailable',start_ns=a*NS,end_ns=b*NS)
        for m,a,b in [('rgb',3,5),('gps',34,38),('gps',42,44),('lidar',42,44),('imu',42,44)]]
    counts=Counter(); modes=Counter(); impacts=Counter(); poll_ms=[]; assess_ms=[]
    tick_bytes=[]; report_bytes=[]; prev=None; first_clock=None
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/'sensors.json'; path.write_text(json.dumps(settings),encoding='utf-8')
        runtime=create_simulated_runtime(sensor_config_path=path)
        player=PlaybackController(runtime,speed=None)
        started=time.perf_counter(); player.start(paused=True)
        try:
            while True:
                start=time.perf_counter_ns()
                status=player.step() if prev is None else player.poll()
                poll_ms.append((time.perf_counter_ns()-start)/1e6)
                snap=status['runtime']; current=snap['current']
                if current is None:
                    if snap['state']!='completed': raise RuntimeError(str(snap['errors']))
                    break
                t=snap['last_timestamp_ns']; counts['ticks']+=1
                if t != (counts['ticks']-1)*NS//10: raise ValueError('Missing or out-of-order decision')
                counts['sensor_polls']=current['processed_sensor_polls']
                if first_clock is None: first_clock=snap['mission']['clock_id']
                if snap['mission']['clock_id']!=first_clock: raise ValueError('Clock changed during run')
                tick_bytes.append(len(json.dumps(browser_payload(status),allow_nan=False,separators=(',',':')).encode()))
                nav=current['navigation']; modes[nav['mode']]+=1
                if 42*NS<=t<44*NS:
                    counts['total_outage_ticks']+=1
                    counts['outage_abstained']+=int(nav['state']['position_m'] is None and nav['state']['orientation'] is None)
                for e in current['rescue_events']:
                    if e['location'] is not None:
                        counts['localized_events']+=1
                        counts['unsupported_localizations']+=int(e['information_kind']!='observed')
                if status['assessment_due']:
                    start=time.perf_counter_ns(); report=player.assess()
                    assess_ms.append((time.perf_counter_ns()-start)/1e6)
                    if report is None: raise RuntimeError('Expected current assessment')
                    if report['timestamp_ns']!=t or report['mission']!=snap['mission']: raise ValueError('Stale assessment')
                    data=report['data']; counts['assessments']+=1
                    counts['preferred']+=int(data['preferred_candidate'] is not None)
                    for key in ('original_impact','alternative_impact'):
                        if data[key] is not None: impacts[data[key]['status']]+=1
                    report_bytes.append(len(json.dumps(browser_payload(report),allow_nan=False,separators=(',',':')).encode()))
                if prev is None: player.resume()
                if t==30*NS: player.request_return()
                if t==46*NS: player.cancel_return()
                prev=t
            wall=time.perf_counter()-started
            checks=dict(all_decisions=counts['ticks']==501,all_polls=counts['sensor_polls']==5001,
                        final_eof_cleared=snap['current'] is None and snap['state']=='completed',
                        no_unsupported_localization=counts['unsupported_localizations']==0,
                        outage_abstention=counts['total_outage_ticks']==counts['outage_abstained']==20,
                        no_unsupported_clearance=counts['preferred']==impacts['provisionally_clear']==0,
                        assessment_cadence=counts['assessments']>=50)
            player.restart(paused=True); fresh=player.step()['runtime']
            checks['restart_new_clock']=fresh['mission']['clock_id']!=first_clock and fresh['last_timestamp_ns']==0 and fresh['processed_ticks']==1
            checks['browser_ns_exact']=browser_payload(fresh)['last_timestamp_ns']=='0'
        finally: player.stop()
    def stats(x): return dict(median_ms=float(np.median(x)),p95_ms=float(np.percentile(x,95)))
    return dict(checks=checks,counts=dict(counts),modes=dict(modes),route_impacts=dict(impacts),
        wall_seconds=wall,unpaced_speed=50/wall,poll_latency=stats(poll_ms),assessment_latency=stats(assess_ms),
        max_browser_tick_bytes=max(tick_bytes),max_browser_assessment_bytes=max(report_bytes),
        notes=['Unpaced synthetic sensor evidence with shared production algorithms; no field accuracy or real-time UI guarantee.',
               'No ground truth geometry or independent coverage supplied to route decisions.'])


if __name__=='__main__':
    result=evaluate(); print(json.dumps(result,indent=2,allow_nan=False))
    path=ROOT/'outputs/simulated_runtime_37c5.json'; path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print('Wrote',path)
    if not all(result['checks'].values()): raise SystemExit('Synthetic runtime evaluation failed')
