"""Preflight mission datasets and construct the existing acquisition pipelines."""

import hashlib
from pathlib import Path

from .audio_sensor import AudioSensor
from .environment_pipeline import EnvironmentPipeline
from .gps_sensor import GpsSensor
from .imu_sensor import ImuSensor
from .lidar_sensor import LidarSensor
from .mission_config import load_config
from .mission_pipeline import MissionPipeline
from .navigation_pipeline import NavigationPipeline
from .numeric_sensor import NumericSensor
from .pipeline import AcquisitionPipeline
from .video_sensor import VideoSensor


def _validate_csv(sensor):
    # Constructors validate the first record; subsequent records are streamed.
    count = 1
    while sensor._read_row() is not None:
        count += 1
    return count


def preflight(config, *, deep=False):
    """Validate dataset metadata and chronological CSV rows; deep checks payloads."""
    paths, root, result = config["resolved_paths"], config["resolved_root"], {}
    try:
        if config["mission_type"] == "fire":
            for name in ("rgb", "thermal"):
                with VideoSensor(paths[name], name) as sensor:
                    if sensor.width <= 0 or sensor.height <= 0 or sensor.frame_count <= 0 or sensor.read() is None:
                        raise ValueError(f"{name}: unreadable video or invalid metadata")
                    frames = 1
                    if deep:
                        while sensor.read() is not None:
                            frames += 1
                        if frames != sensor.frame_count:
                            raise ValueError(f"{name}: decoded {frames} frames; metadata reports {sensor.frame_count}")
                    result[name] = {"fps": sensor.fps, "resolution": sensor.resolution, "frame_count": sensor.frame_count}
            for name, cols in (("gas", ("co_ppm", "h2s_ppm", "oxygen_percent")), ("temperature", ("temperature_c",))):
                with NumericSensor(paths[name], name, cols) as sensor:
                    result[name] = {"rows": _validate_csv(sensor)}
            audio = config["audio"]
            with AudioSensor(paths["audio"], window_duration=audio["window_seconds"], hop_duration=audio["hop_seconds"]) as sensor:
                if sensor._total < sensor._window_size:
                    raise ValueError("audio: recording is shorter than one configured window")
                result["audio"] = {"sample_rate": sensor.sample_rate, "channels": sensor.channels, "frames": sensor._total}
                if deep:
                    while sensor._wav.tell() < sensor._total:
                        sensor._read_samples(min(65536, sensor._total - sensor._wav.tell()))
        else:
            with LidarSensor(paths["lidar_manifest"], project_root=root) as lidar:
                import json
                manifest = json.loads(paths["lidar_manifest"].read_text(encoding="utf-8"))
                if manifest.get("first_timestamp_ns") != lidar.timestamps[0] or manifest.get("last_timestamp_ns") != lidar.timestamps[-1]:
                    raise ValueError("LiDAR manifest interval does not match scan timestamps")
                for entry in lidar.entries:
                    path = Path(entry["path"])
                    if path.is_absolute():
                        raise ValueError(f"LiDAR manifest scan path must be project-relative: {path}")
                    path = (root / path).resolve()
                    if not path.is_relative_to(root) or not path.is_file():
                        raise ValueError(f"Missing or out-of-root LiDAR scan: {path}")
                    if "bytes" in entry and path.stat().st_size != entry["bytes"]:
                        raise ValueError(f"LiDAR scan size mismatch: {path}")
                    if deep:
                        digest = hashlib.sha256()
                        with path.open("rb") as source:
                            for block in iter(lambda: source.read(1024 * 1024), b""):
                                digest.update(block)
                        if not entry.get("sha256") or digest.hexdigest() != entry["sha256"]:
                            raise ValueError(f"LiDAR hash mismatch or missing hash: {path}")
                        lidar.read()
                result["lidar"] = {"scans": len(lidar.entries), "origin_ns": lidar.origin_ns}
                with ImuSensor(paths["imu"], lidar.origin_ns) as imu:
                    result["imu"] = {"rows": _validate_csv(imu)}
                if "gps" in paths:
                    with GpsSensor(paths["gps"], lidar.origin_ns) as gps:
                        if gps._frame != config["coordinate_frames"]["gps"]:
                            raise ValueError("GPS coordinate frame does not match configuration")
                        result["gps"] = {"rows": _validate_csv(gps)}
    except (OSError, ValueError, KeyError, TypeError, EOFError) as exc:
        raise ValueError(f"Dataset preflight failed: {exc}") from exc
    return result


def build_pipeline(config_path, *, deep=False):
    """Load, validate and construct a pipeline; caller owns the returned object."""
    config = load_config(config_path)
    preflight(config, deep=deep)
    paths, playback = config["resolved_paths"], config["playback"]
    if config["mission_type"] == "navigation":
        return NavigationPipeline(paths["lidar_manifest"], paths["imu"], project_root=config["resolved_root"],
                                  gps_path=paths.get("gps"), gps_max_age_ns=config["freshness"].get("gps_ns"),
                                  playback_speed=playback["speed"], real_time=playback["real_time"])
    sync, audio, fresh = config["synchronization"], config["audio"], config["freshness"]
    video = AcquisitionPipeline(paths["rgb"], paths["thermal"], synchronization_mode=sync["mode"],
                                manual_offset=sync["manual_offset"], tolerance=sync["tolerance"],
                                playback_speed=playback["speed"], real_time=playback["real_time"],
                                synchronization_settings=sync.get("estimation"),
                                cache_dir=config["resolved_root"] / "outputs/synchronization")
    try:
        environment = EnvironmentPipeline(video, paths["gas"], paths["temperature"],
                                          gas_max_age=fresh["gas_seconds"], temperature_max_age=fresh["temperature_seconds"])
        return MissionPipeline(environment, paths["audio"], window_duration=audio["window_seconds"],
                               hop_duration=audio["hop_seconds"], timeline_offset=audio["offset_seconds"],
                               provenance=audio["provenance"], max_age=fresh["audio_seconds"])
    except BaseException:
        video.close()
        raise
