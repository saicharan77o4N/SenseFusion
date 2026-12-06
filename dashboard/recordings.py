"""Allowlisted, streaming byte-range delivery for the recorded fire videos."""

from contextlib import contextmanager
import os
import re


RECORDING_URL = re.compile(r'/api/recording/fire/(rgb|thermal)')
IGNITE_RGB_URL = '/api/recording/ignite/rgb'
BYTE_RANGE = re.compile(r'bytes=([0-9]{0,19})-([0-9]{0,19})')


def byte_range(header, size):
    """Return inclusive bounds, or raise for unsupported or unsatisfiable ranges."""
    if header is None:
        return 0, size - 1
    match = BYTE_RANGE.fullmatch(header)
    if match is None or size <= 0:
        raise ValueError("Unsupported byte range")
    first, last = match.groups()
    if first:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
        if start > end:
            raise ValueError("Unsatisfiable byte range")
        return start, end
    if not last or int(last) == 0:
        raise ValueError("Invalid suffix range")
    return max(0, size - int(last)), size - 1


@contextmanager
def open_recording(root, config_path, camera):
    from src.acquisition.mission_config import load_config

    config = load_config(config_path)
    if config["mission_type"] != "fire" or camera not in ("rgb", "thermal"):
        raise FileNotFoundError("Recording not configured")
    data_root = (root / "data").resolve()
    path = config["resolved_paths"][camera].resolve()
    if not path.is_relative_to(data_root) or path.suffix.lower() != ".mp4" or not path.is_file():
        raise FileNotFoundError("Recording not available")
    with path.open("rb") as file:
        yield file, os.fstat(file.fileno()).st_size


@contextmanager
def open_ignite_rgb():
    from pathlib import Path

    root = Path(os.environ.get('SENSEFUSION_IGNITE_ROOT', Path.home() / 'IGNITE')).resolve()
    path = (root / 'clip_0001' / 'rgb.mp4').resolve()
    if not path.is_relative_to(root) or path.suffix.lower() != '.mp4':
        raise FileNotFoundError('IGNITE recording unavailable')
    with path.open('rb') as file:
        yield file, os.fstat(file.fileno()).st_size
