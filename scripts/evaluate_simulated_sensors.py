"""Measure Step 37B sensor generation over the complete default mission."""

from collections import Counter
import json
from pathlib import Path
import sys
from time import perf_counter_ns

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.simulation import SimulatedSensors


def main():
    sensors = SimulatedSensors()
    timings = []
    counts = Counter()
    peak_points = 0
    started = perf_counter_ns()
    while (stamp := sensors.next_sample_ns()) is not None:
        before = perf_counter_ns()
        result = sensors.poll(stamp)
        timings.append((perf_counter_ns() - before) / 1e6)
        for update in result.updates:
            counts[update.modality] += 1
            assert update.decision_timestamp_ns == stamp
            assert update.measurement.timestamp_ns == stamp
            if update.modality == "lidar":
                peak_points = max(peak_points, update.measurement.payload.point_count)
    elapsed = (perf_counter_ns() - started) / 1e9
    print(json.dumps(dict(
        duration_ns=sensors.duration_ns, calls=len(timings), counts=counts, lidar_peak_points=peak_points,
        wall_seconds=elapsed, generation_median_ms=float(np.median(timings)),
        generation_p95_ms=float(np.percentile(timings, 95)), generation_max_ms=max(timings),
    ), indent=2))


if __name__ == "__main__":
    main()
