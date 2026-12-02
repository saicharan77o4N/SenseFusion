"""Lazy access to timestamped Newer College LiDAR scans."""

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Optional

import numpy as np
import open3d as o3d


@dataclass(frozen=True)
class LidarScan:
    sensor_id: str
    scan_id: str
    timestamp_ns: int
    relative_timestamp_ns: int
    coordinate_frame: str
    xyz: np.ndarray
    point_count: int
    nonfinite_points: int
    zero_range_returns: Optional[int]
    xyz_min: Optional[tuple]
    xyz_max: Optional[tuple]
    provenance: dict


def _pcd_range(path: Path, expected_count: int) -> Optional[int]:
    """Count original zero range values for supported binary PCD layouts."""
    with path.open("rb") as file:
        header = {}
        for _ in range(100):
            line = file.readline()
            if not line:
                raise ValueError(f"Incomplete PCD header: {path}")
            parts = line.decode("ascii").strip().split()
            if not parts or parts[0].startswith("#"):
                continue
            header[parts[0].upper()] = parts[1:]
            if parts[0].upper() == "DATA":
                break
        else:
            raise ValueError(f"Invalid PCD header: {path}")
        if header.get("DATA") != ["binary"] or "range" not in header.get("FIELDS", []):
            return None
        fields = header["FIELDS"]
        sizes = [int(x) for x in header["SIZE"]]
        types = header["TYPE"]
        counts = [int(x) for x in header.get("COUNT", ["1"] * len(fields))]
        if not (len(fields) == len(sizes) == len(types) == len(counts)) or any(c <= 0 for c in counts):
            raise ValueError(f"Invalid PCD field layout: {path}")
        mapping = {("F", 4): "<f4", ("F", 8): "<f8", ("U", 1): "u1", ("U", 2): "<u2", ("U", 4): "<u4", ("I", 1): "i1", ("I", 2): "<i2", ("I", 4): "<i4"}
        try:
            dtype = np.dtype([(name, mapping[(kind, size)], (count,)) for name, kind, size, count in zip(fields, types, sizes, counts)])
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Unsupported PCD field layout: {path}") from exc
        if int(header.get("POINTS", ["-1"])[0]) != expected_count:
            raise ValueError(f"PCD point count mismatch: {path}")
        records = np.fromfile(file, dtype=dtype, count=expected_count)
        if len(records) != expected_count:
            raise ValueError(f"Truncated PCD: {path}")
        return int(np.count_nonzero(records["range"] == 0))


class LidarSensor:
    """Load one scan at a time from a prepared dataset manifest."""

    def __init__(self, manifest_path, *, sensor_id="lidar", coordinate_frame="os1_lidar", project_root=None):
        self.manifest_path = Path(manifest_path)
        self.project_root = Path(project_root) if project_root is not None else None
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.entries = manifest.get("scans", [])
        if not self.entries:
            raise ValueError("Manifest contains no LiDAR scans")
        self.sensor_id = sensor_id
        self.coordinate_frame = coordinate_frame
        self.provenance = {key: manifest.get(key) for key in ("dataset", "revision", "repository", "license", "provenance", "coordinate_frame_notes")}
        self.calibration = [item for item in manifest.get("support_files", []) if "/calibration/" in item.get("path", "").replace("\\", "/")]
        self.timestamps = []
        for entry in self.entries:
            sec, ns = entry["seconds"], entry["nanoseconds"]
            if isinstance(sec, bool) or not isinstance(sec, int) or isinstance(ns, bool) or not isinstance(ns, int) or sec < 0 or not 0 <= ns < 1_000_000_000:
                raise ValueError("Invalid LiDAR timestamp")
            stamp = sec * 1_000_000_000 + ns
            if self.timestamps and stamp <= self.timestamps[-1]:
                raise ValueError("LiDAR timestamps must increase strictly")
            self.timestamps.append(stamp)
        self.origin_ns = self.timestamps[0]
        self._index = 0
        self._closed = False

    def read(self) -> Optional[LidarScan]:
        """Return the next scan or None at end; missing scans raise an error."""
        if self._closed or self._index >= len(self.entries):
            return None
        entry = self.entries[self._index]
        path = Path(entry["path"])
        if self.project_root is not None and not path.is_absolute():
            path = self.project_root / path
        if not path.is_file():
            raise FileNotFoundError(f"Missing LiDAR scan: {path}")
        cloud = o3d.io.read_point_cloud(str(path), remove_nan_points=False, remove_infinite_points=False)
        xyz = np.asarray(cloud.points)
        if len(xyz) == 0 or ("point_count" in entry and len(xyz) != entry["point_count"]):
            raise ValueError(f"Unreadable or incomplete LiDAR scan: {path}")
        finite = np.isfinite(xyz).all(axis=1)
        valid = xyz[finite]
        zero = _pcd_range(path, len(xyz))
        xyz.flags.writeable = False
        stamp = self.timestamps[self._index]
        self._index += 1
        return LidarScan(self.sensor_id, path.name, stamp, stamp - self.origin_ns, self.coordinate_frame,
                         xyz, len(xyz), int((~finite).sum()), zero,
                         tuple(valid.min(axis=0)) if len(valid) else None,
                         tuple(valid.max(axis=0)) if len(valid) else None,
                         {**self.provenance, "path": str(path), "source_archive": entry.get("source_archive")})

    def close(self):
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
