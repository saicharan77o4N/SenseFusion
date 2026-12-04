"""Join current simulated perception and navigation without access to world truth.

Only visible RGB targets with an explicit range/bearing proxy are localized.
The existing mission controller retains authority over tracking and return routes.
"""
from dataclasses import dataclass
import math

import numpy as np

from src.navigation.route_validator import LidarEvidence, LocalizedSensorPose, _published_lidar_pose
from src.rescue import (MissionIdentity, EventKind, InformationKind, SpatialMethod,
                        SpatialObservation, SpatialReference, events_from_fusion)
from src.rescue.mission_navigation import MissionNavigation
from src.sensor_health import Eligibility
from .navigation import SimulatedNavigation, SimulatedNavigationResult
from .perception import SimulatedPerception, MODALITIES
from .sensors import OpticalRangeCue, SensorPoll, NS


def current_lidar(result):
    """Admit only the current published LiDAR pose; validator checks health and scan."""
    if not isinstance(result, SimulatedNavigationResult):
        raise TypeError('Expected simulated navigation result')
    state = result.decision.state
    scan = result.item.observation.lidar
    if scan is None or scan.timestamp_ns != state.timestamp_ns:
        return None
    health = result.item.health
    if health is None or health.timestamp_ns != state.timestamp_ns:
        return None
    rows = [row for row in health.sensors if row.modality == 'lidar' and row.sensor_id == scan.sensor_id
            and row.decision_timestamp_ns == state.timestamp_ns and row.measurement_timestamp_ns == scan.timestamp_ns]
    if (len(rows) != 1 or rows[0].reliability.eligibility != Eligibility.ELIGIBLE
            or not rows[0].reliability.effective_score):
        return None
    identity = state.position_frame, state.position_origin, state.segment
    transform = _published_lidar_pose(result.decision, state.timestamp_ns, identity)
    if transform is None:
        return None
    pose = LocalizedSensorPose(state.timestamp_ns, state.position_frame, state.segment,
        state.position_origin, transform, state.position_uncertainty_m,
        state.orientation_uncertainty_rad, True, 'published simulated adaptive LiDAR pose')
    return LidarEvidence(scan.scan_id, scan, result.item.health, pose)


def localize_events(events, mission, poll, navigation):
    """Join exact source/target identities; do not localize held or inferred evidence."""
    now = poll.timestamp_ns
    if not isinstance(mission, MissionIdentity) or not mission.synthetic:
        raise ValueError('Simulated mission identity required')
    if navigation.decision.state.timestamp_ns != now:
        raise ValueError('Spatial join requires a synchronized navigation decision')
    events = tuple(events)
    if any(e.mission != mission or e.decision_timestamp_ns != now or e.location is not None for e in events):
        raise ValueError('Foreign, stale or already localized rescue events')
    reference = SpatialReference.from_navigation(mission, navigation.decision)
    lidar = current_lidar(navigation)
    if reference is None or lidar is None:
        return events
    rgb = [d for d in poll.updates if d.modality == 'rgb']
    if len(rgb) != 1 or rgb[0].status != 'current' or not rgb[0].is_new:
        return events
    delivery = rgb[0]
    sample = delivery.measurement
    if (sample is None or sample.timestamp_ns != now or sample.content_revision != 'nominal'
            or sample.sensor_id != delivery.sensor_id or sample.modality != 'rgb'
            or sample.provenance != 'deterministic_simulated_measurement'):
        return events
    if not isinstance(sample.target_ranges, tuple) or len(sample.target_ranges) > 4096:
        raise ValueError('Invalid optical range cue budget')
    transform = lidar.pose.local_from_origin
    output = []
    for event in events:
        updated = event
        if (event.kind in (EventKind.PERSON, EventKind.FIRE) and
                event.information_kind is InformationKind.OBSERVED and len(event.evidence) == 1):
            e = event.evidence[0]
            if (e.modality == 'rgb' and e.detector in ('sim_rgb_person', 'sim_rgb_fire')
                    and e.sensor_id == sample.sensor_id and e.measurement_id == sample.measurement_id
                    and e.source_timestamp_ns == now and e.content_revision == 'nominal'
                    and not e.cached and e.origin == 'observed' and e.polarity == 'positive'
                    and e.reliability is not None and e.reliability > 0):
                matches = [c for c in sample.target_ranges if isinstance(c, OpticalRangeCue)
                    and c.detection_id == e.detection_id and c.semantic == e.semantic
                    and c.bbox_xyxy == e.bbox_xyxy]
                if len(matches) == 1:
                    c = matches[0]
                    if (c.timestamp_ns == now and c.measurement_id == f'{sample.measurement_id}:range:{e.detection_id}'
                            and c.provenance == 'simulated_optical_range_bearing_proxy'
                            and isinstance(c.body_vector_m, tuple) and len(c.body_vector_m) == 3
                            and all(type(x) in (float,int) and math.isfinite(x) for x in c.body_vector_m)
                            and c.body_vector_m[0] > 0 and math.hypot(*c.body_vector_m) <= 100.1
                            and type(c.uncertainty_m) in (float,int) and math.isfinite(c.uncertainty_m)
                            and c.uncertainty_m >= .05):
                        vector = np.asarray(c.body_vector_m)
                        point = transform[:3,:3] @ vector + transform[:3,3]
                        # Bound contribution of pose angular uncertainty on this vector.
                        state = navigation.decision.state
                        uncertainty = (c.uncertainty_m + state.position_uncertainty_m +
                            2*math.sin(min(math.pi, state.orientation_uncertainty_rad)/2)*float(np.linalg.norm(vector)))
                        updated = event.with_spatial_evidence(SpatialObservation(reference,
                            c.measurement_id, e.evidence_id, now, now, tuple(float(x) for x in point),
                            uncertainty, SpatialMethod.RANGE_BEARING,
                            'simulated optical range/bearing proxy; published LiDAR pose; heuristic pose uncertainty'), reference)
        output.append(updated)
    return tuple(output)


@dataclass(frozen=True)
class SimulatedMissionTick:
    mission: MissionIdentity
    timestamp_ns: int
    perception: object
    navigation: SimulatedNavigationResult
    events: tuple
    status: dict


class SimulatedRescueIntegration:
    """Process every poll, publish at LiDAR decisions with synchronized perception.

    The default scenario has all perception sample times on the LiDAR clock.
    Reject incompatible custom cadences instead of dropping distinct evidence.
    No ground truth, independently verified hazard extents or volumetric coverage
    are consumed. This controller can report obstacles but cannot certify a route.
    """
    def __init__(self, mission, *, perception=None, navigation=None, controller=None):
        if not isinstance(mission, MissionIdentity) or not mission.synthetic:
            raise ValueError('Synthetic mission identity required')
        self.mission = mission
        self.perception = SimulatedPerception() if perception is None else perception
        self.navigation = SimulatedNavigation() if navigation is None else navigation
        self.controller = MissionNavigation(mission, mission_start_confirmed=True) if controller is None else controller
        if self.controller.mission != mission:
            raise ValueError('Controller mission mismatch')
        self._last = -1
        self._current = None

    def process(self, poll, *, manual_return=False, cancel_return=False):
        if not isinstance(poll, SensorPoll) or type(poll.timestamp_ns) is not int or poll.timestamp_ns <= self._last:
            raise ValueError('Expected strictly advancing exact simulation poll')
        modalities = {d.modality for d in poll.updates}
        if (type(manual_return) is not bool or type(cancel_return) is not bool
                or (manual_return and cancel_return)):
            raise ValueError('Conflicting or invalid return controls')
        if 'lidar' not in modalities and (modalities.intersection(MODALITIES) or manual_return or cancel_return):
            raise ValueError('Perception and return controls must coincide with a LiDAR decision')
        # Invalidate the previous report before processing; a processing error
        # must not leave an earlier route eligible for a fresh assessment.
        self._current = None
        self._last = poll.timestamp_ns
        p = self.perception.process(poll)
        nav = self.navigation.process(poll)
        if nav is None:
            if p is not None:
                raise ValueError('Unpaired perception decision')
            return None
        now = poll.timestamp_ns
        if nav.decision.state.timestamp_ns != now:
            raise ValueError('Navigation timestamp mismatch')
        events = () if p is None else events_from_fusion(p.fused, self.mission, missing=p.missing)
        events = localize_events(events, self.mission, poll, nav)
        status = self.controller.advance(self.mission, nav.decision, health=nav.item.health,
            events=events, manual_return=manual_return, cancel_return=cancel_return)
        self._current = SimulatedMissionTick(self.mission, now, p, nav, events, status)
        return self._current

    def assess(self, tick, *, include_ray_space=True):
        if tick is None or tick is not self._current:
            raise ValueError('Assessment requires the exact current simulation tick')
        return self.controller.assess(self.mission, tick.navigation.decision,
            primary_lidar=current_lidar(tick.navigation), include_ray_space=include_ray_space)
