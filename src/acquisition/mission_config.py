"""Load versioned mission configuration and resolve paths independently of cwd."""

import json
import math
from pathlib import Path


def load_config(path):
    """Return validated configuration with absolute project-root-relative paths."""
    config_path = Path(path).resolve(strict=True)
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("schema_version must be 1")
        kind = data.get("mission_type")
        if kind not in ("fire", "navigation"):
            raise ValueError("mission_type must be fire or navigation")
        if not isinstance(data.get("mission_id"), str) or not data["mission_id"].strip() or not isinstance(data.get("provenance"), str) or not data["provenance"].strip():
            raise ValueError("mission_id and provenance are required")
        if not isinstance(data.get("project_root"), str) or not data["project_root"] or Path(data["project_root"]).is_absolute():
            raise ValueError("project_root must be relative to the configuration file")
        root = (config_path.parent / data["project_root"]).resolve(strict=True)
        paths = data["paths"]
        required = {"rgb", "thermal", "gas", "temperature", "audio"} if kind == "fire" else {"lidar_manifest", "imu"}
        allowed = required if kind == "fire" else required | {"gps"}
        if not isinstance(paths, dict) or not required <= paths.keys() or not paths.keys() <= allowed:
            raise ValueError("paths has missing or unsupported sensor keys")
        resolved = {}
        for name, value in paths.items():
            if not isinstance(value, str) or not value or Path(value).is_absolute():
                raise ValueError(f"paths.{name} must be a project-root-relative path")
            candidate = (root / value).resolve()
            if not candidate.is_relative_to(root) or not candidate.is_file():
                raise ValueError(f"paths.{name} is missing or outside project_root: {candidate}")
            resolved[name] = candidate
        playback = data["playback"]
        def number(value, name, *, positive=False, nonnegative=False):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or (positive and value <= 0) or (nonnegative and value < 0):
                raise ValueError(f"Invalid {name}")
        number(playback["speed"], "playback.speed", positive=True)
        if not isinstance(playback["real_time"], bool):
            raise ValueError("playback.real_time must be boolean")
        freshness = data["freshness"]
        if kind == "fire":
            sync, audio = data["synchronization"], data["audio"]
            if sync["mode"] not in ("automatic", "manual", "disabled"):
                raise ValueError("Invalid synchronization.mode")
            number(sync["manual_offset"], "synchronization.manual_offset")
            number(sync["tolerance"], "synchronization.tolerance", nonnegative=True)
            if sync["mode"] != "manual" and sync["manual_offset"] != 0:
                raise ValueError("manual_offset requires manual synchronization")
            estimation = sync.get("estimation", {})
            if not isinstance(estimation, dict) or set(estimation) - {"sampling_rate", "analysis_duration", "window_duration", "max_offset", "min_overlap", "resize"}:
                raise ValueError("Invalid synchronization.estimation settings")
            for key, value in estimation.items():
                if key == "resize":
                    if not isinstance(value, list) or len(value) != 2 or any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in value):
                        raise ValueError("Invalid synchronization.estimation.resize")
                else:
                    number(value, f"synchronization.estimation.{key}", positive=key != "max_offset", nonnegative=key == "max_offset")
            for key in ("gas_seconds", "temperature_seconds", "audio_seconds"):
                number(freshness[key], f"freshness.{key}", nonnegative=True)
            for key in ("window_seconds", "hop_seconds"):
                number(audio[key], f"audio.{key}", positive=True)
            number(audio["offset_seconds"], "audio.offset_seconds")
            if not isinstance(audio["provenance"], dict) or not audio["provenance"]:
                raise ValueError("audio.provenance is required")
        else:
            frames = data["coordinate_frames"]
            if frames.get("lidar") != "os1_lidar":
                raise ValueError("coordinate_frames.lidar must match the recorded os1_lidar frame")
            if "gps" in paths:
                if not isinstance(frames.get("gps"), str) or not frames["gps"].strip():
                    raise ValueError("coordinate_frames.gps is required")
                age = freshness["gps_ns"]
                if isinstance(age, bool) or not isinstance(age, int) or age < 0:
                    raise ValueError("freshness.gps_ns must be a non-negative integer")
        data["resolved_root"] = root
        data["resolved_paths"] = resolved
        return data
    except (KeyError, TypeError, AttributeError, OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid mission configuration {config_path}: {exc}") from exc
