"""Read the prepared IGNITE clip without inventing thermal measurements.

The manifest times are estimated alignment times, not verified spatial registration.
This module does not integrate the clip into a mission runtime.
"""
from bisect import bisect_right
import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import cv2
import numpy as np

NS = 1_000_000_000
DURATION_NS = 75 * NS


@dataclass(frozen=True)
class ThermalSample:
    timestamp_ns: int
    source_timestamp: str
    measurement_id: str
    path: Path


class IgniteClip:
    """Validated references to one prepared clip and its independent TIFFs.

    ``root`` is the dataset root containing clip_0001 and 0001/raw/thermal.
    A held sample keeps its original identity and timestamp; callers must use
    that identity to prevent repeated inference or recovery advancement.
    """
    def __init__(self, root):
        root = Path(root)
        self.rgb_path = root / 'clip_0001' / 'rgb.mp4'
        self.thermal_video_path = root / 'clip_0001' / 'thermal.mp4'
        manifest = root / 'clip_0001' / 'synchronization.csv'
        thermal_dir = (root / '0001' / 'raw' / 'thermal').resolve()
        for path in (self.rgb_path, self.thermal_video_path, manifest):
            if not path.is_file():
                raise FileNotFoundError(path)
        samples = []
        with manifest.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            required = {'clip_time_s', 'tiff_name', 'tiff_time_iso', 'aligned_id'}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise ValueError('Missing IGNITE alignment columns')
            for row in reader:
                try:
                    seconds = Decimal(row['clip_time_s'])
                    if not seconds.is_finite():
                        raise ValueError('Non-finite alignment time')
                    stamp = int((seconds * NS).to_integral_value(rounding=ROUND_HALF_UP))
                except (InvalidOperation, TypeError, OverflowError) as exc:
                    raise ValueError('Invalid alignment time') from exc
                name = row['tiff_name']
                if not name or Path(name).name != name or Path(name).suffix.lower() not in ('.tif', '.tiff'):
                    raise ValueError('Invalid thermal filename')
                path = (thermal_dir / name).resolve()
                if path.parent != thermal_dir or not path.is_file():
                    raise FileNotFoundError(path)
                identity, source_time = row['aligned_id'], row['tiff_time_iso']
                if not identity or not source_time or not 0 <= stamp < DURATION_NS:
                    raise ValueError('Invalid thermal sample metadata')
                samples.append(ThermalSample(stamp, source_time, identity, path))
        if (len(samples) != 75 or len({s.measurement_id for s in samples}) != 75
                or len({s.path for s in samples}) != 75
                or any(a.timestamp_ns >= b.timestamp_ns for a, b in zip(samples, samples[1:]))):
            raise ValueError('Expected 75 unique, strictly ordered thermal measurements')
        self.samples = tuple(samples)
        self._times = tuple(s.timestamp_ns for s in samples)

    def thermal_at(self, timestamp_ns):
        """Return the latest arrived sample and its age, or None before arrival/end."""
        if type(timestamp_ns) is not int or timestamp_ns < 0:
            raise ValueError('Expected a non-negative integer mission timestamp')
        if timestamp_ns >= DURATION_NS:
            return None
        index = bisect_right(self._times, timestamp_ns) - 1
        if index < 0:
            return None
        sample = self.samples[index]
        return sample, timestamp_ns - sample.timestamp_ns

    @staticmethod
    def read_thermal(sample):
        """Load original uint16 digital numbers; no conversion is applied."""
        return IgniteClip.read_thermal_with_metadata(sample)[0]

    @staticmethod
    def read_thermal_with_metadata(sample):
        """Return pixels and whether the expected normalized TLinear tags exist."""
        if not isinstance(sample, ThermalSample):
            raise TypeError('Expected a thermal sample')
        data = sample.path.read_bytes()
        try:
            image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED) if data else None
        except cv2.error as exc:
            raise ValueError(f'Invalid thermal TIFF: {sample.path}') from exc
        if image is None or image.shape != (512, 640) or image.dtype != np.uint16:
            raise ValueError(f'Expected 512x640 uint16 thermal TIFF: {sample.path}')
        calibrated = all(tag in data for tag in (
            b'xmlns:Camera="http://pix4d.com/camera/1.0/"',
            b'<Camera:TlinearGain>0.04</Camera:TlinearGain>',
            b'<Camera:IsNormalized>1</Camera:IsNormalized>',
            b'<Camera:DetectorBitDepth>16</Camera:DetectorBitDepth>'))
        return image, calibrated
