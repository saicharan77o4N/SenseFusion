"""Generate simulated environmental time series, not video measurements.

Samples cover [0, duration) on a regular playback-time grid. The scenario is
illustrative and does not imply real conditions at the recorded video scene.
"""

import argparse
import csv
import math
from pathlib import Path
from typing import Mapping, Optional, Sequence, Tuple, Union

import numpy as np


# Control points use fractions of the mission duration, making the profile
# reusable for missions of different lengths. Values are illustrative only.
DEFAULT_PROFILE = {
    "co_ppm": (2.0, 3.0, 120.0, 180.0, 45.0, 5.0),
    "h2s_ppm": (0.1, 0.2, 8.0, 15.0, 3.0, 0.2),
    "oxygen_percent": (20.9, 20.9, 19.0, 17.5, 20.0, 20.8),
    "temperature_c": (23.0, 24.0, 55.0, 80.0, 38.0, 25.0),
}
DEFAULT_POINTS = (0.0, 0.2, 0.45, 0.6, 0.8, 1.0)
RANGES = {"co_ppm": (0.0, 10000.0), "h2s_ppm": (0.0, 1000.0),
          "oxygen_percent": (0.0, 100.0), "temperature_c": (-50.0, 300.0)}
NOISE = {"co_ppm": 1.0, "h2s_ppm": 0.08, "oxygen_percent": 0.03, "temperature_c": 0.25}
GAS_COLUMNS = ("timestamp_seconds", "co_ppm", "h2s_ppm", "oxygen_percent", "data_source", "scenario", "random_seed")
TEMPERATURE_COLUMNS = ("timestamp_seconds", "temperature_c", "data_source", "scenario", "random_seed")


def simulate_environment(duration: float = 186.0, sampling_rate: float = 1.0,
                         seed: int = 42, *, scenario: str = "fire_mission_simulated",
                         profile: Optional[Mapping[str, Sequence[float]]] = None,
                         points: Sequence[float] = DEFAULT_POINTS) -> Tuple[list, list]:
    """Return gas and temperature rows for an illustrative simulated mission.

    A custom profile supplies control values for all four channels at the
    supplied normalized time points. Noise is correlated between samples.
    """
    if not math.isfinite(duration) or not math.isfinite(sampling_rate) or duration <= 0 or sampling_rate <= 0:
        raise ValueError("Duration and sampling rate must be finite and positive")
    if not isinstance(seed, int) or seed < 0 or not scenario:
        raise ValueError("Seed must be a non-negative integer and scenario must be non-empty")
    profile = DEFAULT_PROFILE if profile is None else profile
    knots = np.asarray(points, dtype=float)
    if knots.ndim != 1 or len(knots) < 2 or not np.all(np.isfinite(knots)) or knots[0] != 0 or knots[-1] != 1 or np.any(np.diff(knots) <= 0):
        raise ValueError("Control points must increase strictly from 0 to 1")
    if set(profile) != set(RANGES):
        raise ValueError("Profile must define all four environmental channels")
    for name, values in profile.items():
        values = np.asarray(values, dtype=float)
        low, high = RANGES[name]
        if values.ndim != 1 or len(values) != len(knots) or not np.all(np.isfinite(values)) or np.any(values < low) or np.any(values > high):
            raise ValueError(f"Invalid control values for {name}")

    # Integer indices avoid accumulated floating-point timestamp drift.
    count = math.ceil(duration * sampling_rate)
    times = np.arange(count, dtype=float) / sampling_rate
    times = times[times < duration]
    rng = np.random.default_rng(seed)
    readings = {}
    for name in RANGES:
        baseline = np.interp(times / duration, knots, profile[name])
        noise = np.empty(len(times))
        previous = 0.0
        for i in range(len(times)):
            previous = 0.8 * previous + 0.2 * rng.normal(0, NOISE[name])
            noise[i] = previous
        readings[name] = np.clip(baseline + noise, *RANGES[name])

    gas, temperature = [], []
    for i, timestamp in enumerate(times):
        common = {"timestamp_seconds": round(float(timestamp), 9), "data_source": "simulated",
                  "scenario": scenario, "random_seed": seed}
        gas.append({**common, **{name: round(float(readings[name][i]), 4)
                                for name in ("co_ppm", "h2s_ppm", "oxygen_percent")}})
        temperature.append({**common, "temperature_c": round(float(readings["temperature_c"][i]), 4)})
    return gas, temperature


def write_csv(path: Union[str, Path], rows: list, columns: Sequence[str]) -> None:
    """Write generated rows with a stable CSV column order."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate illustrative simulated environmental readings")
    parser.add_argument("--duration", type=float, default=186.0, help="Mission duration in seconds")
    parser.add_argument("--sampling-rate", type=float, default=1.0, help="Samples per second")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scenario", default="fire_mission_simulated")
    parser.add_argument("--gas-output", default="data/gas/fire_scene_01.csv")
    parser.add_argument("--temperature-output", default="data/temperature/fire_scene_01.csv")
    args = parser.parse_args()
    if Path(args.gas_output).resolve() == Path(args.temperature_output).resolve():
        parser.error("Gas and temperature output paths must differ")
    gas, temperature = simulate_environment(args.duration, args.sampling_rate, args.seed, scenario=args.scenario)
    write_csv(args.gas_output, gas, GAS_COLUMNS)
    write_csv(args.temperature_output, temperature, TEMPERATURE_COLUMNS)
    print(f"Wrote {len(gas)} simulated gas rows to {args.gas_output}")
    print(f"Wrote {len(temperature)} simulated temperature rows to {args.temperature_output}")


if __name__ == "__main__":
    main()
