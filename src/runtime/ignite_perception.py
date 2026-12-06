"""Camera-only adapter to the shared health, recovery, fusion and rescue stack."""
from dataclasses import dataclass, replace
from types import SimpleNamespace

import cv2
import numpy as np

from src.acquisition.radiometric_sensor import RadiometricFrame
from src.acquisition.video_sensor import SensorFrame
from src.fusion.engine import FusionEngine
from src.fusion.missing import MissingSensorEngine, MissingSensorObservation
from src.fusion.models import Evidence, EvidencePolarity, FusedObservation
from src.perception.observation import ComponentResult, PerceptionObservation
from src.perception.detection import DetectionResult
from src.perception.detection import Detection
from src.perception.fire_detector import decode
from src.perception.radiometric_detector import RadiometricDetector
from src.perception.thermal_detector import ThermalEvidence
from src.sensor_health import Eligibility, HealthDomain, RecoveryMonitor
from src.sensor_health.monitor import SensorHealthMonitor, SensorHealthReport
from src.sensor_health.reliability import ReliabilityScorer


TIFF_METHOD = 'ignite_tlinear_tiff'
PROVENANCE = 'IGNITE Flight 0001 raw FLIR TIFF, normalized TLinear gain 0.04 K/DN'
LIMITATIONS = ('Alignment is estimated. IGNITE detections have no metric placement in the simulated map.',
               'Thresholded thermal regions are heat cues. Celsius uses the dataset conversion and has no independent calibration check.')


@dataclass(frozen=True)
class ScreenedDetections(DetectionResult):
    raw_candidates: tuple = ()


def circular_landing_marker(image, bounds):
    """Recognize the compact red/orange circular target within a candidate box."""
    height, width = image.shape[:2]
    left, top, right, bottom = map(round, bounds)
    if right <= left or bottom <= top:
        return False
    pad = round(max(right - left, bottom - top) * .28)
    crop = image[max(0, top-pad):min(height, bottom+pad), max(0, left-pad):min(width, right+pad)]
    if not crop.size:
        return False
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    red = cv2.inRange(hsv, (0, 65, 120), (18, 255, 255)) | cv2.inRange(hsv, (168, 65, 120), (179, 255, 255))
    red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    contours, _ = cv2.findContours(red, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        area = cv2.contourArea(contour)
        perimeter = cv2.arcLength(contour, True)
        x, y, w, h = cv2.boundingRect(contour)
        if (perimeter and .35 <= area / ((right-left) * (bottom-top)) <= 1.3
                and .8 <= w / h <= 1.25 and 4 * np.pi * area / perimeter**2 >= .76
                and x > 0 and y > 0 and x + w < crop.shape[1] and y + h < crop.shape[0]):
            return True
    return False


def screen_ignite_detections(result, image=None):
    """Apply IGNITE review thresholds after model inference, retaining raw candidates."""
    thresholds = {'person': .40, 'fire': .55, 'smoke': .50}
    def minimum(d):
        crop = d.model_provenance.get('ignite_inference_crop')
        if d.label == 'person' and crop == 'aircraft_excluded':
            return .12
        if d.label == 'fire' and crop == 'central_flame':
            return .15
        return thresholds.get(d.label, 1.)

    admitted = tuple(d for d in result.detections if d.confidence >= minimum(d)
                     and not (d.label == 'fire' and image is not None and circular_landing_marker(image, d.bbox_xyxy)))
    tagged = tuple(replace(d, model_provenance={**d.model_provenance, 'confirmation': 'unconfirmed_visual_candidate',
                   'ignite_minimum_confidence': minimum(d)}) for d in admitted if d.label in thresholds)
    return ScreenedDetections(result.status, tagged, result.latency_ms, result.gpu_allocated_bytes,
                             result.gpu_peak_allocated_bytes, result.error, result.detections)


class IgnitePersonDetector:
    """Use the reviewed central field of view for small aerial person candidates."""

    def __init__(self, detector):
        self.detector = detector
        self.detector.image_size = 960
        self.detector.confidence = .06

    def infer(self, frame):
        if frame.frame.shape[:2] != (1080, 1920):
            return DetectionResult('error', error='IGNITE person crop requires the verified 1920 × 1080 recording')
        left, top = 240, 115
        result = self.detector.infer(replace(frame, frame=frame.frame[top:990, left:1660]))
        return replace(result, detections=tuple(replace(d,
            bbox_xyxy=tuple(value + (top if i % 2 else left) for i, value in enumerate(d.bbox_xyxy)),
            model_provenance={**d.model_provenance, 'ignite_inference_crop': 'aircraft_excluded',
                              'image_size': 960}) for d in result.detections))


class IgniteFireDetector:
    """Keep the full-view pass and inspect smoky scenes at a larger scale."""

    def __init__(self, detector):
        self.detector = detector

    def infer(self, frame):
        import time

        result = self.detector.infer(frame)
        if (result.status != 'success' or frame.frame.shape[:2] != (1080, 1920)
                or not any(d.label == 'smoke' for d in result.detections)):
            return result
        started = time.perf_counter()
        left, top = 340, 170
        crop = frame.frame[top:980, left:1580]
        try:
            blob, transform = self.detector.prepare(crop)
            rows = decode(self.detector.forward(blob), crop.shape, transform,
                          self.detector.names, {'fire': .15, 'smoke': 1.}, self.detector.iou)
        except (ValueError, RuntimeError, cv2.error):
            return result
        extra = tuple(Detection(cls, 'fire', score,
            tuple(value + (top if i % 2 else left) for i, value in enumerate(box)),
            frame.sensor_id, frame.timestamp_seconds,
            {**self.detector.provenance, 'ignite_inference_crop': 'central_flame'})
            for cls, score, box in rows if self.detector.names[cls] == 'fire')
        return replace(result, detections=(*result.detections, *extra),
                       latency_ms=(result.latency_ms or 0.) + (time.perf_counter() - started) * 1000)


def thermal_frame(clip, sample, index):
    dn, calibrated = clip.read_thermal_with_metadata(sample)
    # Fixed display mapping for health and JPEGs. Inference uses the uint16 source.
    gray = np.clip((dn.astype(np.float32) - 7000) / 24, 0, 255).astype(np.uint8)
    frame = SensorFrame('ignite_thermal', index, sample.timestamp_ns / 1e9,
                        cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO))
    frame.provenance = {'dataset': 'IGNITE 0001', 'aligned_id': sample.measurement_id,
                        'source_timestamp': sample.source_timestamp, 'representation': 'TIFF display'}
    radiometric = None
    if calibrated:
        radiometric = RadiometricFrame(frame.sensor_id, sample.path.name,
                                       (dn.astype(np.float64) * .04 - 273.15).astype(np.float32),
                                       sample.source_timestamp, PROVENANCE)
    return frame, radiometric


class IgniteFusion(FusionEngine):
    thermal_methods = (*FusionEngine.thermal_methods, TIFF_METHOD)

    def __init__(self):
        super().__init__()
        self.config['expected_modalities']['fire'] = ['rgb']

    def _extract(self, observation):
        evidence = super()._extract(observation)
        component = observation.components['thermal']
        result = component.evidence
        if (component.status == 'success' and result.method == TIFF_METHOD and result.candidates
                and self._valid_input(observation, 'thermal', component)):
            frame = observation.mission.environment.video.frames['thermal']
            evidence.append(Evidence('thermal_hazard', frame.sensor_id, 'thermal', 'thermal',
                component.source_timestamp_seconds, None, EvidencePolarity.POSITIVE,
                component.measurement_id, component.content_revision, 'radiometric_hotspot',
                model_provenance={'method': TIFF_METHOD, 'threshold_c': 80.0},
                sensor_provenance=frame.provenance, reasons=('unscored_radiometric_candidate',)))
        return evidence


class IgniteMissingSensorEngine(MissingSensorEngine):
    thermal_methods = (*MissingSensorEngine.thermal_methods, TIFF_METHOD)


class IgnitePerception:
    def __init__(self, person, fire):
        self.models = {'person': person, 'fire': fire}
        self.thermal = RadiometricDetector(threshold_c=80.0)
        self.monitor = SensorHealthMonitor()
        self.scorer = ReliabilityScorer.from_file()
        self.recovery = RecoveryMonitor()
        # Manifest intervals slightly exceed one second. Preserve the distinct
        # sample count and healthy-time rule used by the shared recovery gate.
        self.recovery.requirements['thermal']['max_sample_gap_seconds'] = 1.5
        self.fusion = IgniteFusion()
        self.missing = IgniteMissingSensorEngine()
        self.last_thermal = None
        self.last_thermal_result = None

    def process(self, now, frames, radiometric):
        components = {}
        health = []
        for modality in ('rgb', 'thermal'):
            frame = frames.get(modality)
            health.extend(self.monitor.assess_frame(frame, modality, now,
                age_seconds=None if frame is None else now - frame.timestamp_seconds,
                provenance=None if frame is None else frame.provenance))
        physical = self.scorer.assess(SensorHealthReport(now, tuple(health)))
        env = SimpleNamespace(video=SimpleNamespace(frames=frames), gas=None, temperature=None)
        mission = SimpleNamespace(environment=env, audio=None)
        base = PerceptionObservation(now, mission, components, limitations=LIMITATIONS)
        for name, modality in (('person', 'rgb'), ('fire', 'rgb'), ('thermal', 'thermal')):
            frame = frames.get(modality)
            result = None
            status = 'unavailable'
            if frame is not None and any(row.modality == modality and row.domain == HealthDomain.PHYSICAL_SENSOR
                                        and row.eligibility == Eligibility.ELIGIBLE for row in physical.observations):
                if modality == 'rgb':
                    result = screen_ignite_detections(self.models[name].infer(frame), frame.frame)
                    status = result.status
                elif frame.frame_index == self.last_thermal:
                    status = 'repeated'
                    result = self.last_thermal_result
                elif radiometric is not None:
                    self.last_thermal = frame.frame_index
                    raw = self.thermal.process(radiometric)
                    status = raw.status
                    result = ThermalEvidence(status, frame.sensor_id, frame.timestamp_seconds,
                        raw.candidates[:64], raw.quality, TIFF_METHOD, PROVENANCE,
                        raw.limitations, raw.latency_ms, error=raw.error)
                    self.last_thermal_result = result if status == 'success' else None
            component = ComponentResult(status, None if frame is None else frame.timestamp_seconds,
                age_seconds=None if frame is None else now - frame.timestamp_seconds, evidence=result,
                error=getattr(result, 'error', None),
                measurement_id=None if frame is None else f'{frame.sensor_id}|{frame.frame_index}|{frame.timestamp_seconds}',
                content_revision=None if frame is None else frame.content_revision)
            components[name] = component
            health.append(self.monitor.assess_detector(name, component, now))
        report = SensorHealthReport(now, tuple(health))
        obs = replace(base, health=report, reliability=self.scorer.assess(report))
        reliability, recovery = self.recovery.assess(obs)
        reliability = replace(reliability, observations=tuple(
            replace(row, eligibility=Eligibility.INELIGIBLE)
            if row.domain == HealthDomain.PHYSICAL_SENSOR and row.score == 0 else row
            for row in reliability.observations))
        obs = replace(obs, reliability=reliability, recovery=recovery)
        fusion = FusedObservation(obs, self.fusion.assess(obs))
        return MissingSensorObservation(fusion, self.missing.assess(fusion))
