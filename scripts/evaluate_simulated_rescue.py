"""Step 37C.4: one complete integrated synthetic mission, no truth input to decisions."""
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from src.rescue import MissionIdentity, InformationKind
from src.simulation import SimulatedSensors
from src.simulation.sensors import NS
from src.simulation.rescue_integration import SimulatedRescueIntegration


def evaluate():
    settings = json.loads((ROOT/'config/simulation/sensors_37b.json').read_text(encoding='utf-8'))
    settings['failures'] = [dict(modality=m,mode='unavailable',start_ns=a*NS,end_ns=b*NS)
        for m,a,b in [('rgb',3,5),('gps',34,38),('gps',42,44),('lidar',42,44),('imu',42,44)]]
    counts, local, modes, route, alternatives, phases = (Counter() for _ in range(6))
    elapsed, assessments = [], []
    start = time.perf_counter()
    with TemporaryDirectory() as tmp:
        config = Path(tmp)/'sensor.json'; config.write_text(json.dumps(settings),encoding='utf-8')
        sampler = SimulatedSensors(config_path=config)
        mission = MissionIdentity('industrial_fire_37a','step37c4_evaluation',True)
        bridge = SimulatedRescueIntegration(mission)
        while (t := sampler.next_sample_ns()) is not None:
            poll = sampler.poll(t); counts['polls'] += 1
            clock = time.perf_counter_ns()
            tick = bridge.process(poll,manual_return=t==30*NS)
            if tick is None: continue
            elapsed.append((time.perf_counter_ns()-clock)/1e6)
            counts['navigation_ticks'] += 1
            counts['perception_ticks'] += int(tick.perception is not None)
            modes[tick.navigation.decision.mode.value] += 1
            for event in tick.events:
                counts[event.information_kind.value] += 1
                if event.location is not None:
                    local[event.kind.value] += 1
                    if event.information_kind is not InformationKind.OBSERVED:
                        counts['unsupported_localizations'] += 1
            if 42*NS <= t < 44*NS:
                phases['total_outage_ticks'] += 1
                state = tick.navigation.decision.state
                phases['total_outage_abstained'] += int(state.position_m is None and state.orientation is None)
            if t % NS == 0:
                clock = time.perf_counter_ns(); report = bridge.assess(tick)
                assessments.append((time.perf_counter_ns()-clock)/1e6)
                json.dumps(report,allow_nan=False)
                counts['assessments'] += 1
                counts['preferred_candidates'] += int(report['preferred_candidate'] is not None)
                if report['original_impact'] is not None:
                    route[report['original_impact']['status']] += 1
                    counts['unsupported_clearance'] += int(report['original_impact']['status']=='provisionally_clear')
                if report['alternative'] is not None:
                    alternatives[report['alternative']['status']] += 1
                if report['alternative_impact'] is not None:
                    counts['unsupported_clearance'] += int(report['alternative_impact']['status']=='provisionally_clear')
                if report['ray_space'] is not None:
                    counts['ray_space_reports'] += int(report['ray_space']['available'])
    checks = dict(all_ticks=counts['navigation_ticks']==counts['perception_ticks']==501,
        every_poll=counts['polls']==5001, observed_only_localization=counts['unsupported_localizations']==0,
        person_proxy_localized=local['person']>0, all_total_outage_ticks_abstained=phases['total_outage_ticks']==phases['total_outage_abstained']==20,
        no_unsupported_preferred_route=counts['preferred_candidates']==counts['unsupported_clearance']==0)
    def stats(values):
        return dict(median_ms=float(np.median(values)),p95_ms=float(np.percentile(values,95))) if values else None
    return dict(checks=checks,counts=dict(counts),localized_event_occurrences=dict(local),modes=dict(modes),
                original_impacts=dict(route),alternatives=dict(alternatives),outage=dict(phases),
                wall_seconds=time.perf_counter()-start,decision_poll_latency=stats(elapsed),assessment_latency=stats(assessments),
                notes=['Actual shared algorithms with simulated observations; counts are occurrences, not distinct people.',
                       'No world truth, hazard volumes or independent coverage supplied to decisions.',
                       'Timing is unpaced, includes generation and sampled assessment; not dashboard throughput.'])


if __name__=='__main__':
    result=evaluate(); print(json.dumps(result,indent=2,allow_nan=False))
    path=ROOT/'outputs/simulated_rescue_37c4.json'; path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    print('Wrote',path)
    if not all(result['checks'].values()): raise SystemExit('Integrated simulation check failed')
