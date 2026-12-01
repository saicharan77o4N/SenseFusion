"""Prepare 100 Newer College PCD scans using bounded HTTP range requests.

Independent recorded navigation experiment; not synchronized with FLAME 2.
Run from the repository root. Reference poses are kept apart from sensor data.
"""

import concurrent.futures
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
import zlib

import numpy as np
import open3d as o3d


REVISION = "c9e5403ac30a1ae35f66e3eff0bcb73ea7427cc3"
BASE = f"https://huggingface.co/datasets/ori-drs/newer_college_dataset/resolve/{REVISION}/"
SHORT = "2020-ouster-os1-64-realsense/01_short_experiment/"
CAL = "2020-ouster-os1-64-realsense/04_calibration/"
LIDAR_DIR = Path("data/lidar/newer_college")
NAV_DIR = Path("data/trajectories/newer_college")
LIMIT = 500_000_000
TAIL = 2_097_152
SIZES = (2146451157, 2146778834, 2146668735, 2145997721, 2146104083,
         2146413576, 2028743003, 1778139507, 1608024800, 621605476)
SUPPORT = [
    (SHORT + "ground_truth/registered_poses.csv", "reference/registered_poses.csv", 1330464, "git:cdfb7e41f0d35d2341b3644305bd94013c0f1083"),
    (SHORT + "raw_format/ouster_imu/data.csv", "imu/ouster_imu.csv", 22589784, "sha256:b733ce23544ed23a3ab7a627acfd61ea329f882b12ef0cbcb501b6b13e5828be"),
    (SHORT + "time_offsets/time_offsets.csv", "time_offsets/time_offsets.csv", 1488, "git:138d8c29494c682a4f95b6b315bc28e49e5eb19c"),
    (CAL + "beam_intrinsics.json", "calibration/beam_intrinsics.json", 1864, "git:a310ef61e0b26e68aff13df022c1b16a66273810"),
    (CAL + "ouster_imu.yaml", "calibration/ouster_imu.yaml", 239, "git:6bb3f114b398a66f15852c736c99784ad8c427ae"),
    (CAL + "kalibr_output/ouster_imu_lidar_transforms.yaml", "calibration/ouster_imu_lidar_transforms.yaml", 300, "git:8e9263566bb9c6d53388602af7a5ecc60abe3481"),
]


class Budget:
    """Conservatively reserve each request, including retries, before transfer."""
    def __init__(self):
        self.reserved = 0
        self.received = 0
        self.lock = threading.Lock()

    def reserve(self, count):
        with self.lock:
            if self.reserved + count > LIMIT:
                raise RuntimeError("500 MB transfer budget would be exceeded")
            self.reserved += count

    def received_bytes(self, count):
        with self.lock:
            self.received += count


def fetch(url, budget, length, start=None, total=None):
    """Fetch exactly the requested bytes; refuse non-range archive responses."""
    for attempt in range(3):
        budget.reserve(length)
        headers = {"User-Agent": "SenseFusion-navigation-preparation"}
        if start is not None:
            headers["Range"] = f"bytes={start}-{start + length - 1}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as response:
                if start is not None:
                    expected = f"bytes {start}-{start + length - 1}/{total}"
                    if response.status != 206 or response.headers.get("Content-Range") != expected:
                        raise RuntimeError(f"Range response mismatch for {url}: {response.status} {response.headers.get('Content-Range')}")
                elif response.status != 200:
                    raise RuntimeError(f"Unexpected response for {url}: {response.status}")
                data = response.read(length + 1)
                budget.received_bytes(len(data))
                if len(data) != length:
                    raise RuntimeError(f"Unexpected response length for {url}: {len(data)} != {length}")
                return data
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if attempt == 2:
                raise RuntimeError(f"Download failed: {url}: {exc}") from exc
            time.sleep(attempt + 1)


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".download-", delete=False) as target:
        temporary = Path(target.name)
        try:
            target.write(data)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def check_support(data, size, digest):
    kind, value = digest.split(":", 1)
    actual = (hashlib.sha256(data).hexdigest() if kind == "sha256" else
              hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest())
    return len(data) == size and actual == value


def archive_index(number, size, budget):
    remote = SHORT + f"raw_format/ouster_zip_files/ouster_scan-{number:03d}.zip"
    url = BASE + remote + "?download=true"
    tail = fetch(url, budget, TAIL, size - TAIL, size)
    with zipfile.ZipFile(io.BytesIO(tail)) as archive:
        entries = []
        for item in archive.infolist():
            match = re.fullmatch(r"ouster_scan/cloud_(\d+)_(\d+)\.pcd", item.filename)
            if match:
                seconds, nanos = map(int, match.groups())
                if nanos >= 1_000_000_000 or item.compress_type != 8:
                    raise ValueError(f"Unexpected PCD entry: {item.filename}")
                entries.append((seconds * 1_000_000_000 + nanos, seconds, nanos, number,
                                item.filename, item.compress_size, item.file_size, item.CRC,
                                item.header_offset + size - len(tail)))
        return entries


def get_scan(entry, budget):
    ns, seconds, nanos, number, filename, compressed_size, size, crc, offset = entry
    path = LIDAR_DIR / Path(filename).name
    if path.exists():
        data = path.read_bytes()
        if len(data) != size or zlib.crc32(data) != crc:
            raise ValueError(f"Existing scan fails archive validation: {path}")
        return path
    total = SIZES[number - 1]
    url = BASE + SHORT + f"raw_format/ouster_zip_files/ouster_scan-{number:03d}.zip?download=true"
    # Fetch header and payload together, allowing a bounded header margin.
    length = min(compressed_size + 1024, total - offset)
    block = fetch(url, budget, length, offset, total)
    signature, _, flags, method, _, _, _, _, _, name_length, extra_length = struct.unpack("<IHHHHHIIIHH", block[:30])
    if signature != 0x04034B50 or method != 8 or flags & 1:
        raise ValueError(f"Invalid local ZIP header for {filename}")
    if block[30:30 + name_length].decode("utf-8") != filename:
        raise ValueError(f"ZIP member name mismatch for {filename}")
    begin = 30 + name_length + extra_length
    if begin + compressed_size > len(block):
        raise ValueError(f"ZIP member header exceeds reserved margin: {filename}")
    compressed = block[begin:begin + compressed_size]
    # Limit decompression output to the advertised size and reject trailing data.
    decoder = zlib.decompressobj(-15)
    data = decoder.decompress(compressed, size + 1)
    if len(data) != size or not decoder.eof or decoder.unused_data or zlib.crc32(data) != crc:
        raise ValueError(f"ZIP checksum or decompressed size mismatch: {filename}")
    atomic_write(path, data)
    return path


def validate_scan(entry, path, first_ns):
    with path.open("rb") as stream:
        lines = []
        while True:
            line = stream.readline()
            if not line or len(lines) > 100:
                raise ValueError(f"Invalid PCD header: {path}")
            text = line.decode("ascii").strip()
            lines.append(text)
            if text.startswith("DATA "):
                break
    fields = next(line.split()[1:] for line in lines if line.startswith("FIELDS "))
    declared = int(next(line.split()[1] for line in lines if line.startswith("POINTS ")))
    cloud = o3d.io.read_point_cloud(str(path), remove_nan_points=False, remove_infinite_points=False)
    xyz = np.asarray(cloud.points)
    if len(xyz) != declared or len(xyz) == 0:
        raise ValueError(f"Open3D point count mismatch: {path} ({len(xyz)} vs {declared})")
    valid = np.isfinite(xyz).all(axis=1)
    finite = xyz[valid]
    return {"path": path.as_posix(), "source_archive": BASE + SHORT + f"raw_format/ouster_zip_files/ouster_scan-{entry[3]:03d}.zip",
            "seconds": entry[1], "nanoseconds": entry[2], "relative_seconds": (entry[0] - first_ns) / 1e9,
            "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "zip_crc32": f"{entry[7]:08x}", "point_count": len(xyz), "invalid_points": int((~valid).sum()),
            "coordinate_min": finite.min(axis=0).tolist() if len(finite) else None,
            "coordinate_max": finite.max(axis=0).tolist() if len(finite) else None, "pcd_fields": fields}


def coverage(path, first_ns, last_ns):
    """Inspect integer timestamp columns without converting epoch time to float."""
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        normalized = [name.strip().lstrip("#") for name in header]
        seconds_index = normalized.index("sec")
        nanos_index = normalized.index("nsec")
        minimum = maximum = None
        within = 0
        count = 0
        for row in reader:
            if not row:
                continue
            stamp = int(row[seconds_index].strip()) * 1_000_000_000 + int(row[nanos_index].strip())
            minimum = stamp if minimum is None else min(minimum, stamp)
            maximum = stamp if maximum is None else max(maximum, stamp)
            within += first_ns <= stamp <= last_ns
            count += 1
    return {"columns": header, "rows": count, "first_ns": minimum, "last_ns": maximum,
            "rows_within_scan_interval": within,
            "covers_scan_interval": minimum is not None and minimum <= first_ns and maximum >= last_ns}


def main():
    budget = Budget()
    print("Inspecting archive indexes...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        indexes = list(pool.map(lambda pair: archive_index(pair[0], pair[1], budget), enumerate(SIZES, 1)))
    entries = sorted(entry for group in indexes for entry in group)
    scans = entries[:100]
    if len(scans) != 100 or len({e[0] for e in scans}) != 100 or any(b[0] - a[0] > 150_000_000 for a, b in zip(scans, scans[1:])):
        raise ValueError("First 100 scans are missing, duplicated, or not consecutive at approximately 10 Hz")
    expected_bytes = sum(e[6] for e in scans) + sum(item[2] for item in SUPPORT)
    if expected_bytes > LIMIT:
        raise RuntimeError("500 MB extracted-data budget would be exceeded")
    # Existing and new planned target files must fit within the same budget.
    if budget.reserved + sum(e[5] + 1024 for e in scans) + sum(item[2] for item in SUPPORT) > LIMIT:
        raise RuntimeError("500 MB transfer budget would be exceeded")
    print(f"Selected 100 scans; planned extracted bytes: {expected_bytes}", flush=True)
    support_info = []
    for remote, local, size, digest in SUPPORT:
        path = NAV_DIR / local
        if path.exists():
            data = path.read_bytes()
            if not check_support(data, size, digest):
                raise ValueError(f"Existing support file fails validation: {path}")
        else:
            data = fetch(BASE + remote, budget, size)
            if not check_support(data, size, digest):
                raise ValueError(f"Support file checksum mismatch: {remote}")
            atomic_write(path, data)
        support_info.append({"path": path.as_posix(), "source_url": BASE + remote,
                             "bytes": size, "sha256": hashlib.sha256(data).hexdigest()})
        print(f"Verified {path}", flush=True)
    print("Extracting scan members...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        paths = list(pool.map(lambda entry: get_scan(entry, budget), scans))
    print("Validating scans with Open3D...", flush=True)
    validation = [validate_scan(entry, path, scans[0][0]) for entry, path in zip(scans, paths)]
    poses = coverage(NAV_DIR / "reference/registered_poses.csv", scans[0][0], scans[-1][0])
    imu = coverage(NAV_DIR / "imu/ouster_imu.csv", scans[0][0], scans[-1][0])
    manifest = {"dataset": "Newer College 2020 Ouster OS1-64 short experiment",
                "provenance": "Independent recorded navigation experiment; not synchronized with FLAME 2 fire mission.",
                "revision": REVISION, "repository": "https://huggingface.co/datasets/ori-drs/newer_college_dataset",
                "license": "CC BY-NC-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
                "attribution": "Ramezani et al., The Newer College Dataset: Handheld LiDAR, Inertial and Vision with Ground Truth, IROS 2020, https://arxiv.org/abs/2003.05691",
                "sensor": "Ouster OS1-64, nominal 10 Hz LiDAR and 100 Hz IMU",
                "coordinate_frame_notes": "Original PCD LiDAR sensor frame; PCD scans are not motion corrected. Official ground-truth page describes stereo-rig poses as RS_C1; verify pose-to-LiDAR frame transforms before use. IMU-LiDAR transform provided separately.",
                "timing_notes": "Epoch seconds and nanoseconds retained as integers; relative times are computed from integer differences. Time offsets concern camera correction; no alignment with the fire mission is claimed.",
                "reference_pose_usage": "Reference poses are evaluation data, not localization inference input.",
                "transfer_bytes_received": budget.received, "transfer_bytes_reserved_including_retries": budget.reserved,
                "extracted_data_bytes": expected_bytes, "first_timestamp_ns": scans[0][0], "last_timestamp_ns": scans[-1][0],
                "reference_pose_coverage": poses, "imu_coverage": imu, "support_files": support_info,
                "scans": validation}
    atomic_write(NAV_DIR / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode())
    print(json.dumps({"scans": len(scans), "received": budget.received, "reserved": budget.reserved,
                      "extracted": expected_bytes, "pose_coverage": poses, "imu_coverage": imu,
                      "invalid_points": sum(s["invalid_points"] for s in validation)}, indent=2))


if __name__ == "__main__":
    main()
