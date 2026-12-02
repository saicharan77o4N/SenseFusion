"""Evaluate the complete simulated sensor CSVs, independently of video replay."""
import csv
from dataclasses import asdict
import json
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.acquisition.environment_pipeline import EnvironmentalObservation
from src.acquisition.numeric_sensor import NumericSensor
from src.acquisition.replay_engine import MultimodalObservation
from src.perception.environment_detector import EnvironmentDetector


def main():
    gas_path = ROOT / 'data/gas/fire_scene_01.csv'
    temp_path = ROOT / 'data/temperature/fire_scene_01.csv'
    # Union timestamps ensure both independent streams are evaluated to their end.
    timestamps = set()
    for path in (gas_path, temp_path):
        with path.open(newline='', encoding='utf-8-sig') as stream:
            timestamps.update(float(row['timestamp_seconds']) for row in csv.DictReader(stream))
    detector = EnvironmentDetector()
    rows, latencies, transitions = [], [], []
    last = {}
    with NumericSensor(gas_path, 'gas', ('co_ppm', 'h2s_ppm', 'oxygen_percent'), max_age=2) as gas, \
         NumericSensor(temp_path, 'temperature', ('temperature_c',), max_age=2) as temperature:
        for timestamp in sorted(timestamps):
            g, t = gas.read_at(timestamp), temperature.read_at(timestamp)
            obs = EnvironmentalObservation(MultimodalObservation(timestamp, {}), g.reading, t.reading,
                                           g.age_seconds, t.age_seconds, g.state, t.state)
            start = time.perf_counter()
            evidence = detector.process(obs)
            latencies.append((time.perf_counter() - start) * 1000)
            metrics = {}
            for name, item in evidence.metrics.items():
                metrics[name] = {'state':item.state, 'value':item.measurement, 'severity':item.severity,
                                 'rules':[asdict(rule) for rule in item.triggered_rules], 'trend':item.trend, 'provenance':item.provenance}
                if last.get(name) != item.severity:
                    transitions.append({'timestamp_seconds':timestamp, 'metric':name, 'from':last.get(name),
                                        'to':item.severity, 'value':item.measurement})
                    last[name] = item.severity
            rows.append({'timestamp_seconds':timestamp, 'metrics':metrics})
    names = list(rows[0]['metrics'])
    summary = {}
    for name in names:
        observations = [(r['timestamp_seconds'], r['metrics'][name]) for r in rows]
        peak = min(observations, key=lambda x:x[1]['value']) if name == 'oxygen_percent' else max(observations, key=lambda x:x[1]['value'])
        summary[name] = {'extreme_type':'minimum' if name == 'oxygen_percent' else 'maximum',
                         'extreme_value':peak[1]['value'], 'timestamp_seconds':peak[0],
                         'trend_counts':{trend:sum(v['trend']==trend for _,v in observations) for trend in ('rising','falling','stable','insufficient_history')},
                         'transitions':[t for t in transitions if t['metric']==name]}
    output = ROOT / 'outputs/environment_perception'
    output.mkdir(parents=True, exist_ok=True)
    result = {'provenance':'Simulated CSV measurements; not gas or ambient measurements from the fire video.',
              'disclaimer':'Demonstration rules, not exposure limits or safety certification.',
              'observations':len(rows), 'first_timestamp':rows[0]['timestamp_seconds'], 'last_timestamp':rows[-1]['timestamp_seconds'],
              'median_processing_ms':statistics.median(latencies), 'max_processing_ms':max(latencies),
              'metrics':summary, 'rows':rows}
    (output / 'results.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k != 'rows'}, indent=2))


if __name__ == '__main__':
    main()
