"""Causal, bounded-memory health checks for mission acquisition interfaces."""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, replace
import hashlib
import math
from typing import Mapping, Optional

import numpy as np

from .models import HealthAspect, HealthDomain, HealthState, SensorHealthObservation, SensorHealthReport


@dataclass(frozen=True)
class HealthThresholds:
    max_history: int = 16
    stale_after_seconds: float = 2.0
    rgb_brightness_min: float = 8.0
    rgb_brightness_max: float = 247.0
    rgb_contrast_min: float = 5.0
    rgb_blur_variance_min: float = 8.0
    thermal_contrast_min: float = 2.0
    audio_clip_fraction_max: float = 0.02
    audio_quiet_rms: float = 0.001
    frozen_repeats: int = 3
    gas_ranges: Mapping[str, tuple] = None
    temperature_range: tuple = (-273.15, 1000.0)

    def __post_init__(self):
        if (type(self.max_history) is not int or type(self.frozen_repeats) is not int or
                self.max_history < 2 or not 2 <= self.frozen_repeats <= self.max_history):
            raise ValueError("Health history, frozen repeats, and freshness threshold are invalid")
        if self.gas_ranges is None:
            object.__setattr__(self, "gas_ranges", {
                "co_ppm": (0.0, 1_000_000.0), "h2s_ppm": (0.0, 1_000_000.0),
                "oxygen_percent": (0.0, 100.0)})
        for name in ('stale_after_seconds', 'rgb_brightness_min', 'rgb_brightness_max', 'rgb_contrast_min',
                     'rgb_blur_variance_min', 'thermal_contrast_min', 'audio_clip_fraction_max', 'audio_quiet_rms'):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                raise ValueError('Invalid threshold: ' + name)
        if self.rgb_brightness_min > self.rgb_brightness_max or self.rgb_brightness_max > 255 or self.audio_clip_fraction_max > 1:
            raise ValueError('Invalid threshold bounds')
        if set(self.gas_ranges) != {'co_ppm', 'h2s_ppm', 'oxygen_percent'}:
            raise ValueError('Invalid gas ranges')
        for bounds in (*self.gas_ranges.values(), self.temperature_range):
            if len(bounds) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in bounds) or bounds[0] > bounds[1]:
                raise ValueError('Invalid measurement range')


class SensorHealthMonitor:
    """Assess evidence, not real-world hardware condition.

    Histories are append-only causal deques and are bounded per sensor/aspect.
    A repeated content fingerprint is only a *data-quality* warning; it never
    asserts a physical sensor failure.
    """
    def __init__(self, thresholds: Optional[HealthThresholds] = None):
        self.thresholds = thresholds or HealthThresholds()
        self._fingerprints = defaultdict(lambda: deque(maxlen=self.thresholds.max_history))
        self._previous = {}
        self._last_ids = {}
        self._identities = {}
        self._cache = {}
        self._last_stamps = {}
        self._active_measurement = None
        self._recovery_ids = {}
        self._freshness_settings = {}

    @classmethod
    def from_mapping(cls, values: Optional[Mapping] = None) -> "SensorHealthMonitor":
        values = dict(values or {})
        allowed = set(HealthThresholds.__dataclass_fields__)
        unknown = set(values) - allowed
        if unknown:
            raise ValueError("Unknown sensor-health settings: " + ", ".join(sorted(unknown)))
        if "gas_ranges" in values:
            values["gas_ranges"] = {k: tuple(v) for k, v in values["gas_ranges"].items()}
        return cls(HealthThresholds(**values))

    def _observation(self, sensor_id, modality, domain, aspect, state, now, age, provenance, *reasons, metrics=None):
        key = (sensor_id, modality, domain, aspect)
        previous = self._previous.get(key)
        if state is HealthState.HEALTHY and previous in (HealthState.DEGRADED, HealthState.STALE, HealthState.UNAVAILABLE, HealthState.INVALID, HealthState.FAILED):
            state = HealthState.RECOVERING
            self._recovery_ids[key] = self._active_measurement
            reasons = (*reasons, "condition_recovered")
        elif state is HealthState.HEALTHY and previous is HealthState.RECOVERING and self._recovery_ids.get(key) == self._active_measurement:
            state = HealthState.RECOVERING
            reasons = (*reasons, "condition_recovered")
        self._previous[key] = state
        measurement_timestamp = now - age if isinstance(age, (int, float)) and not isinstance(age, bool) and math.isfinite(age) else None
        return SensorHealthObservation(sensor_id, modality, domain, aspect, state, now, measurement_timestamp, age,
                                       dict(provenance or {}), tuple(reasons), dict(metrics or {}))

    def _timing_valid(self, modality, sensor_id, timestamp, now, age):
        def finite(x):
            return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
        if not all(finite(x) for x in (timestamp, now, age)) or age < 0 or not math.isclose(now - timestamp, age, rel_tol=0, abs_tol=1e-6):
            return False
        key = (modality, sensor_id)
        last = self._last_stamps.get(key)
        identity = self._active_measurement
        if last is not None and (now < last[0] or timestamp < last[1] or
                (identity != last[2] and timestamp <= last[1]) or
                (identity == last[2] and timestamp != last[1])):
            return False
        if (modality in ('rgb', 'thermal') and last is not None and identity != last[2] and
                isinstance(identity, tuple) and isinstance(last[2], tuple) and
                type(identity[1]) is int and type(last[2][1]) is int and identity[1] <= last[2][1]):
            return False
        self._last_stamps[key] = (now, timestamp, identity)
        return True

    def _base(self, sensor_id, modality, value, timestamp, now, age, provenance):
        upstream = self._freshness_settings.get(modality, (None, None))[1]
        available = value is not None and upstream not in ('unavailable', 'invalid', 'failed', 'error')
        upstream_state = {'invalid': HealthState.INVALID, 'failed': HealthState.FAILED, 'error': HealthState.FAILED}.get(upstream)
        yield self._observation(sensor_id, modality, HealthDomain.PHYSICAL_SENSOR, HealthAspect.AVAILABILITY,
                                upstream_state or (HealthState.HEALTHY if available else HealthState.UNAVAILABLE), now, age, provenance,
                                ('upstream_' + upstream) if upstream_state else ("sample_present" if available else "sample_missing"))
        if not available:
            yield self._observation(sensor_id, modality, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS,
                                    HealthState.UNKNOWN, now, age, provenance, "no_measurement_timestamp")
        elif not self._timing_valid(modality, sensor_id, timestamp, now, age):
            yield self._observation(sensor_id, modality, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS,
                                    HealthState.INVALID, now, age, provenance, "invalid_measurement_age")
        else:
            maximum, upstream = self._freshness_settings.get(modality, (None, None))
            limit = self.thresholds.stale_after_seconds if maximum is None else maximum
            state = HealthState.STALE if age > limit or upstream == 'stale' else HealthState.HEALTHY
            yield self._observation(sensor_id, modality, HealthDomain.PHYSICAL_SENSOR, HealthAspect.FRESHNESS,
                                    state, now, age, provenance, "measurement_stale" if state is HealthState.STALE else "measurement_fresh")

    def _frozen(self, key, data, measurement_id):
        digest = hashlib.sha256(np.ascontiguousarray(data).tobytes()).hexdigest()
        history = self._fingerprints[key]
        if measurement_id is not None and self._last_ids.get(key) == measurement_id and history:
            # A content revision replaces the same physical measurement in the
            # rolling history; it must not count as a new frame or window.
            history[-1] = digest
        else:
            history.append(digest)
        self._last_ids[key] = measurement_id
        repeats = 0
        for item in reversed(history):
            if item != digest: break
            repeats += 1
        return repeats >= self.thresholds.frozen_repeats, repeats

    def assess_frame(self, frame, modality: str, now: float, *, age_seconds=0.0, provenance=None, timestamp_offset=0.0):
        sensor_id = getattr(frame, "sensor_id", modality) if frame is not None else self._identities.get(modality, modality)
        if frame is not None: self._identities[modality] = sensor_id
        data = getattr(frame, "frame", None) if frame is not None else None
        provenance = provenance or {}
        stamp = getattr(frame, "timestamp_seconds", None)
        stamp = stamp + timestamp_offset if isinstance(stamp, (int, float)) else stamp
        measurement_id = (getattr(frame, 'timestamp_seconds', None), getattr(frame, 'frame_index', None)) if frame is not None else None
        self._active_measurement = measurement_id
        output = list(self._base(sensor_id, modality, data, stamp, now, age_seconds, provenance))
        timing_valid = output[-1].state not in (HealthState.INVALID, HealthState.UNKNOWN)
        valid = (isinstance(data, np.ndarray) and data.dtype == np.uint8 and data.size > 0 and
                 data.ndim == 3 and data.shape[2] == 3 and isinstance(sensor_id, str) and bool(sensor_id) and
                 type(getattr(frame, 'frame_index', None)) is int and frame.frame_index >= 0)
        output.append(self._observation(sensor_id, modality, HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY,
            HealthState.HEALTHY if valid and timing_valid else (HealthState.UNAVAILABLE if data is None else HealthState.INVALID), now, age_seconds, provenance,
            "frame_valid" if valid else "frame_missing_or_nonfinite"))
        if not valid or not timing_valid:
            for aspect in (HealthAspect.SIGNAL_QUALITY, HealthAspect.TEMPORAL_STABILITY):
                output.append(self._observation(sensor_id, modality, HealthDomain.DATA_QUALITY, aspect,
                    HealthState.UNKNOWN, now, age_seconds, provenance, "not_assessed_without_valid_frame"))
            return tuple(output)
        cache_key = (sensor_id, modality)
        cached = self._cache.get(cache_key)
        cache_identity = (measurement_id, getattr(frame, 'content_revision', ''))
        if cached is not None and cached[0] == cache_identity:
            bad, reasons, metrics, frozen, repeats = cached[1]
        else:
            bad, reasons, metrics, frozen, repeats = self._frame_statistics(data, modality, cache_key, measurement_id)
            self._cache[cache_key] = (cache_identity, (bad, reasons, metrics, frozen, repeats))
        output.append(self._observation(sensor_id, modality, HealthDomain.DATA_QUALITY, HealthAspect.SIGNAL_QUALITY,
            HealthState.DEGRADED if bad else HealthState.HEALTHY, now, age_seconds, provenance, *reasons, metrics=metrics))
        output.append(self._observation(sensor_id, modality, HealthDomain.DATA_QUALITY, HealthAspect.TEMPORAL_STABILITY,
            HealthState.DEGRADED if frozen else HealthState.HEALTHY, now, age_seconds, provenance,
            "possible_frozen_frames" if frozen else "no_repeated_frame_run", metrics={"consecutive_identical_samples": float(repeats)}))
        return tuple(output)

    def _frame_statistics(self, data, modality, cache_key, measurement_id):
        pixels = data[::max(1, math.ceil(data.shape[0] / 128)), ::max(1, math.ceil(data.shape[1] / 128))].astype(np.float32)
        gray = pixels.mean(axis=2) if pixels.ndim == 3 else pixels
        brightness, contrast = float(gray.mean()), float(gray.std())
        if modality == "rgb":
            # Variance of local finite differences is a dependency-light blur proxy.
            blur = float(np.var(np.diff(gray, axis=0))) if gray.shape[0] > 1 else 0.0
            bad = brightness < self.thresholds.rgb_brightness_min or brightness > self.thresholds.rgb_brightness_max or contrast < self.thresholds.rgb_contrast_min or blur < self.thresholds.rgb_blur_variance_min
            reasons = tuple(name for name, condition in (("brightness_outside_provisional_bounds", brightness < self.thresholds.rgb_brightness_min or brightness > self.thresholds.rgb_brightness_max), ("low_contrast", contrast < self.thresholds.rgb_contrast_min), ("low_blur_proxy", blur < self.thresholds.rgb_blur_variance_min)) if condition)
            metrics = {"brightness": brightness, "contrast": contrast, "blur_proxy_variance": blur}
        else:
            bad = contrast < self.thresholds.thermal_contrast_min
            reasons, metrics = (("low_thermal_contrast",) if bad else ()), {"contrast": contrast}
        frozen, repeats = self._frozen(cache_key, data, measurement_id)
        return bad, reasons, metrics, frozen, repeats

    def assess_audio(self, window, now, *, age_seconds=None, provenance=None):
        sensor_id = getattr(window, "sensor_id", "audio") if window is not None else self._identities.get('audio', 'audio')
        if window is not None: self._identities['audio'] = sensor_id
        samples = getattr(window, "samples", None) if window is not None else None
        provenance = provenance or getattr(window, "provenance", {}) or {}
        measurement_id = getattr(window, 'window_id', None)
        self._active_measurement = measurement_id
        output = list(self._base(sensor_id, "audio", samples, getattr(window, "mission_end_timestamp", None), now, age_seconds, provenance))
        timing_valid = output[-1].state not in (HealthState.INVALID, HealthState.UNKNOWN)
        valid = (isinstance(sensor_id, str) and bool(sensor_id) and isinstance(samples, np.ndarray) and samples.dtype == np.float32 and samples.ndim == 1 and samples.size > 0
                 and type(getattr(window, 'sample_rate', None)) is int and window.sample_rate > 0
                 and isinstance(measurement_id, str) and bool(measurement_id)
                 and isinstance(getattr(window, 'start_timestamp', None), (int, float))
                 and isinstance(getattr(window, 'end_timestamp', None), (int, float))
                 and isinstance(getattr(window, 'timeline_offset', None), (int, float))
                 and all(math.isfinite(x) for x in (window.start_timestamp, window.end_timestamp, window.timeline_offset))
                 and window.start_timestamp >= 0 and math.isclose(window.end_timestamp - window.start_timestamp, samples.size / window.sample_rate, rel_tol=0, abs_tol=1e-6)
                 and math.isclose(window.end_timestamp + window.timeline_offset, window.mission_end_timestamp, rel_tol=0, abs_tol=1e-6))
        cache_key = (sensor_id, 'audio')
        cached = self._cache.get(cache_key)
        cache_identity = (measurement_id, getattr(window, 'content_revision', ''))
        if valid and (cached is None or cached[0] != cache_identity):
            valid = bool(np.isfinite(samples).all() and np.all(np.abs(samples) <= 1))
        output.append(self._observation(sensor_id, "audio", HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY,
            HealthState.HEALTHY if valid and timing_valid else (HealthState.UNAVAILABLE if samples is None else HealthState.INVALID), now, age_seconds, provenance,
            "audio_valid" if valid else "missing_samples_or_invalid_values"))
        if not valid or not timing_valid:
            for aspect in (HealthAspect.SIGNAL_QUALITY, HealthAspect.TEMPORAL_STABILITY):
                output.append(self._observation(sensor_id, "audio", HealthDomain.DATA_QUALITY, aspect,
                    HealthState.UNKNOWN, now, age_seconds, provenance, "not_assessed_without_valid_audio"))
            return tuple(output)
        if cached is not None and cached[0] == cache_identity:
            rms, clipping, frozen, repeats = cached[1]
        else:
            clipping = float(np.mean(np.abs(samples) >= 0.999))
            rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
            frozen, repeats = self._frozen(cache_key, samples, measurement_id)
            self._cache[cache_key] = (cache_identity, (rms, clipping, frozen, repeats))
        bad = clipping > self.thresholds.audio_clip_fraction_max
        # Quiet is reported but deliberately remains healthy.
        output.append(self._observation(sensor_id, "audio", HealthDomain.DATA_QUALITY, HealthAspect.SIGNAL_QUALITY,
            HealthState.DEGRADED if bad else HealthState.HEALTHY, now, age_seconds, provenance,
            "excessive_clipping" if bad else ("quiet_audio_not_a_failure" if rms < self.thresholds.audio_quiet_rms else "signal_within_provisional_bounds"),
            metrics={"rms": rms, "clipping_fraction": clipping}))
        output.append(self._observation(sensor_id, "audio", HealthDomain.DATA_QUALITY, HealthAspect.TEMPORAL_STABILITY,
            HealthState.DEGRADED if frozen else HealthState.HEALTHY, now, age_seconds, provenance,
            "possible_repeated_audio_buffer" if frozen else "no_repeated_audio_run", metrics={"consecutive_identical_samples": float(repeats)}))
        return tuple(output)

    def assess_numeric(self, reading, modality, now, *, age_seconds=None, provenance=None):
        sensor_id = getattr(reading, "sensor_id", modality) if reading is not None else self._identities.get(modality, modality)
        if reading is not None: self._identities[modality] = sensor_id
        values = getattr(reading, "measurements", None) if reading is not None else None
        provenance = provenance or getattr(reading, "provenance", {}) or {}
        self._active_measurement = getattr(reading, 'timestamp_seconds', None)
        output = list(self._base(sensor_id, modality, values, getattr(reading, "timestamp_seconds", None), now, age_seconds, provenance))
        timing_valid = output[-1].state not in (HealthState.INVALID, HealthState.UNKNOWN)
        ranges = self.thresholds.gas_ranges if modality == "gas" else {"temperature_c": self.thresholds.temperature_range}
        reasons, metrics, valid = [], {}, isinstance(values, Mapping)
        for name, bounds in ranges.items():
            value = values.get(name) if isinstance(values, Mapping) else None
            metric_valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and bounds[0] <= value <= bounds[1]
            metrics[name + '_valid'] = float(metric_valid)
            if not metric_valid: reasons.append(name + "_invalid"); valid = False
            else: metrics[name] = float(value)
        output.append(self._observation(sensor_id, modality, HealthDomain.DATA_QUALITY, HealthAspect.VALIDITY,
            HealthState.HEALTHY if valid and timing_valid else (HealthState.UNAVAILABLE if values is None else HealthState.INVALID), now, age_seconds, provenance,
            *(reasons or ["finite_values_within_provisional_ranges"]), metrics=metrics))
        output.append(self._observation(sensor_id, modality, HealthDomain.DATA_QUALITY, HealthAspect.SIGNAL_QUALITY,
            HealthState.UNKNOWN, now, age_seconds, provenance, "numeric_signal_quality_not_configured"))
        output.append(self._observation(sensor_id, modality, HealthDomain.DATA_QUALITY, HealthAspect.TEMPORAL_STABILITY,
            HealthState.UNKNOWN, now, age_seconds, provenance, "numeric_stability_not_configured"))
        return tuple(output)

    def assess_detector(self, name, component, now):
        status = getattr(component, "status", "unknown") if component is not None else "unknown"
        mapping = {"success": HealthState.HEALTHY, "no_speech": HealthState.HEALTHY, "error": HealthState.FAILED, "stale": HealthState.STALE,
                   "invalid": HealthState.INVALID, "unavailable": HealthState.UNAVAILABLE,
                   "pending": HealthState.UNKNOWN, "skipped": HealthState.UNKNOWN, "repeated": HealthState.UNKNOWN,
                   "disabled": HealthState.UNKNOWN, "partial": HealthState.DEGRADED}
        modality = "audio" if name in ("yamnet", "ast", "speech", "acoustic") else ("rgb" if name in ("person", "fire") else name)
        provenance = {"consumer_of": "audio"} if modality == "audio" else {}
        return self._observation(name, modality, HealthDomain.AI_DETECTOR, HealthAspect.EXECUTION,
            mapping.get(status, HealthState.UNKNOWN), now, getattr(component, "age_seconds", None), provenance,
            "inference_" + status, metrics={})

    def assess_mission(self, mission, now: float, components: Optional[Mapping] = None, *, thermal_offset=0.0, max_ages=None) -> SensorHealthReport:
        env = getattr(mission, "environment", None)
        video = getattr(env, "video", None)
        output = []
        maximums = max_ages or {}
        self._freshness_settings = {name: (maximums.get(name), getattr(env, name + '_state', None)) for name in ('gas', 'temperature')}
        self._freshness_settings['audio'] = (maximums.get('audio'), getattr(mission, 'audio_state', None))
        def safe(modality, call):
            try: output.extend(call())
            except Exception as exc:
                output.append(self._observation(self._identities.get(modality, modality), modality, HealthDomain.DATA_QUALITY,
                    HealthAspect.VALIDITY, HealthState.UNKNOWN, now, None, {}, 'assessment_error: ' + str(exc)))
        def checked_age(source, field, stamp, actual, call):
            grouping = getattr(video, 'timestamp_seconds', None)
            if stamp is not None and grouping is not None and hasattr(source, field):
                declared = getattr(source, field)
                valid = (isinstance(grouping, (int, float)) and not isinstance(grouping, bool) and math.isfinite(grouping) and
                         isinstance(declared, (int, float)) and not isinstance(declared, bool) and math.isfinite(declared) and
                         declared >= 0 and math.isclose(grouping - stamp, declared, rel_tol=0, abs_tol=1e-6))
                if not valid:
                    items = call(float('nan'))
                    return tuple(replace(x, measurement_timestamp_seconds=stamp, measurement_age_seconds=actual,
                        reasons=(*x.reasons, 'acquisition_age_inconsistent')) for x in items)
            return call(actual)
        for modality in ("rgb", "thermal"):
            def frame_check():
                frame = getattr(video, "frames", {}).get(modality) if video is not None else None
                offset = thermal_offset if modality == 'thermal' else 0.0
                age = None if frame is None else now - frame.timestamp_seconds - offset
                return self.assess_frame(frame, modality, now, age_seconds=age, timestamp_offset=offset)
            safe(modality, frame_check)
        def audio_check():
            audio = getattr(mission, 'audio', None)
            stamp = getattr(audio, 'mission_end_timestamp', None)
            age = now-stamp if stamp is not None else None
            return checked_age(mission, 'audio_age_seconds', stamp, age, lambda a: self.assess_audio(audio, now, age_seconds=a))
        safe('audio', audio_check)
        for modality in ('gas', 'temperature'):
            def numeric_check():
                reading = getattr(env, modality, None)
                stamp = getattr(reading, 'timestamp_seconds', None)
                age = now-stamp if stamp is not None else None
                return checked_age(env, modality + '_age_seconds', stamp, age,
                                   lambda a: self.assess_numeric(reading, modality, now, age_seconds=a))
            safe(modality, numeric_check)
        for name, component in (components or {}).items():
            safe(name, lambda: (self.assess_detector(name, component, now),))
        self._freshness_settings = {}
        return SensorHealthReport(now, tuple(output))

