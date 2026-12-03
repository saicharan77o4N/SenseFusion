"""Measure health-monitor overhead on deterministic representative observations."""
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.sensor_health import SensorHealthMonitor


def main():
    monitor = SensorHealthMonitor()
    rgb = SimpleNamespace(sensor_id='rgb', timestamp_seconds=1.0, frame_index=0, frame=np.zeros((1080, 1920, 3), dtype=np.uint8))
    thermal = SimpleNamespace(sensor_id='thermal', timestamp_seconds=1.0, frame_index=0, frame=np.zeros((512, 640, 3), dtype=np.uint8))
    audio = SimpleNamespace(sensor_id='audio', samples=np.zeros(16000, dtype=np.float32), provenance={}, sample_rate=16000, window_id='0', start_timestamp=0., end_timestamp=1., timeline_offset=0., mission_end_timestamp=1.0)
    gas = SimpleNamespace(sensor_id='gas', timestamp_seconds=0.0, measurements={'co_ppm': 1.0, 'h2s_ppm': 1.0, 'oxygen_percent': 20.9}, provenance={})
    temperature = SimpleNamespace(sensor_id='temperature', timestamp_seconds=0.0, measurements={'temperature_c': 22.0}, provenance={})
    environment = SimpleNamespace(video=SimpleNamespace(frames={'rgb': rgb, 'thermal': thermal}), gas=gas,
        temperature=temperature, gas_age_seconds=0.0, temperature_age_seconds=0.0)
    mission = SimpleNamespace(environment=environment, audio=audio, audio_age_seconds=0.0)
    components = {'person': SimpleNamespace(status='success', age_seconds=0.0),
                  'yamnet': SimpleNamespace(status='skipped', age_seconds=0.0),
                  'ast': SimpleNamespace(status='success', age_seconds=0.0)}
    fresh_latencies, repeat_latencies = [], []
    for index in range(500):
        now = 1.0 + index * 0.1
        rgb.timestamp_seconds = thermal.timestamp_seconds = gas.timestamp_seconds = temperature.timestamp_seconds = now
        rgb.frame_index = thermal.frame_index = index
        audio.window_id = str(index)
        audio.start_timestamp, audio.end_timestamp, audio.mission_end_timestamp = now - 1, now, now
        start = time.perf_counter_ns()
        monitor.assess_mission(mission, now, components)
        fresh_latencies.append((time.perf_counter_ns() - start) / 1_000_000)
        start = time.perf_counter_ns()
        monitor.assess_mission(mission, now, components)
        repeat_latencies.append((time.perf_counter_ns() - start) / 1_000_000)
    for name, latencies in (('new', fresh_latencies), ('repeat', repeat_latencies)):
        latencies.sort()
        print('{} observations=500 median_ms={:.3f} p95_ms={:.3f} max_ms={:.3f}'.format(
            name, statistics.median(latencies), latencies[474], max(latencies)))


if __name__ == '__main__':
    main()
