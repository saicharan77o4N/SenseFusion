"""Generate reference-derived simulated local positions, not real GPS fixes."""

import argparse
import csv
import json
import math
from pathlib import Path

import numpy as np

FRAME = "Newer College reference coordinate frame (RS_C1 pose; transformation unverified)"
COLUMNS = ("timestamp_ns", "origin_ns", "x_m", "y_m", "z_m", "horizontal_std_m", "vertical_std_m", "sampling_hz", "seed", "coordinate_frame", "provenance")


def generate(reference_path, manifest_path, output_path, *, sampling_hz=5.0, horizontal_std=0.5, vertical_std=1.0, seed=42):
    """Interpolate reference positions within coverage and add seeded Gaussian noise."""
    if not all(math.isfinite(v) for v in (sampling_hz, horizontal_std, vertical_std)) or sampling_hz <= 0 or horizontal_std < 0 or vertical_std < 0 or not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ValueError("Invalid simulation settings")
    period = round(1e9 / sampling_hz)
    if period < 1 or not math.isclose(period * sampling_hz, 1e9, rel_tol=0, abs_tol=1e-3):
        raise ValueError("Sampling frequency must yield a whole-number nanosecond period")
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    origin, end = manifest["first_timestamp_ns"], manifest["last_timestamp_ns"]
    if not isinstance(origin, int) or isinstance(origin, bool) or not isinstance(end, int) or isinstance(end, bool) or origin < 0 or end < origin:
        raise ValueError("Invalid LiDAR interval")
    times, positions = [], []
    with Path(reference_path).open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not {"#sec", "nsec", "x", "y", "z"}.issubset(reader.fieldnames):
            raise ValueError("Missing reference trajectory fields")
        for row in reader:
            sec, ns = int(row["#sec"]), int(row["nsec"])
            pos = [float(row[k]) for k in ("x", "y", "z")]
            stamp = sec * 1_000_000_000 + ns
            if sec < 0 or not 0 <= ns < 1_000_000_000 or not all(math.isfinite(v) for v in pos) or (times and stamp <= times[-1]):
                raise ValueError("Invalid or non-increasing reference trajectory")
            times.append(stamp)
            positions.append(pos)
    if len(times) < 2:
        raise ValueError("Insufficient reference trajectory")
    # Work in integer nanoseconds until computing each local interpolation fraction.
    rng = np.random.default_rng(seed)
    rows = []
    index = 0
    for stamp in range(origin, end + 1, period):
        if stamp < times[0] or stamp > times[-1]:
            continue
        while index + 1 < len(times) and times[index + 1] < stamp:
            index += 1
        if index + 1 == len(times):
            value = np.asarray(positions[index], dtype=float)
        else:
            fraction = (stamp - times[index]) / (times[index + 1] - times[index])
            value = np.asarray(positions[index]) * (1 - fraction) + np.asarray(positions[index + 1]) * fraction
        value += rng.normal(0, (horizontal_std, horizontal_std, vertical_std))
        rows.append((stamp, origin, *value.tolist(), horizontal_std, vertical_std, sampling_hz, seed, FRAME, "reference-derived simulated GPS-like position; not a real GPS measurement"))
    if not rows:
        raise ValueError("No samples overlap reference coverage")
    output = Path(output_path)
    if output.resolve() in (Path(reference_path).resolve(), Path(manifest_path).resolve()):
        raise ValueError("Output must differ from source files")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", default="data/trajectories/newer_college/reference/registered_poses.csv")
    parser.add_argument("--manifest", default="data/trajectories/newer_college/manifest.json")
    parser.add_argument("--output", default="data/trajectories/newer_college/gps/simulated_gps.csv")
    parser.add_argument("--sampling-hz", type=float, default=5.0)
    parser.add_argument("--horizontal-std", type=float, default=0.5)
    parser.add_argument("--vertical-std", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    print(f"Generated {generate(args.reference, args.manifest, args.output, sampling_hz=args.sampling_hz, horizontal_std=args.horizontal_std, vertical_std=args.vertical_std, seed=args.seed)} simulated positions")


if __name__ == "__main__":
    main()
