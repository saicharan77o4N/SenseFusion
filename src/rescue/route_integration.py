"""Bridge independently measured rescue hazard extents to route validation."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from enum import Enum
import json
import math

from src.navigation.route_validator import HazardZone, RouteValidator

from .models import InformationKind, SpatialReference, _finite, _label, _timestamp
from .prioritization import prioritize_incidents
from .tracking import TrackState, _HAZARDS


class ExtentMethod(str, Enum):
    SURVEYED_BOUNDARY = "surveyed_boundary"
    MEASURED_BOUNDARY = "measured_boundary"
    SYNTHETIC_TRUTH = "synthetic_truth"


@dataclass(frozen=True)
class HazardExtent:
    """An independently supported bounding sphere for a specific hazard observation."""

    track_id: int
    reference: SpatialReference
    extent_id: str
    target_evidence_id: str
    timestamp_ns: int
    center_m: tuple
    radius_m: float
    uncertainty_m: float
    method: ExtentMethod
    provenance: str
    severity: str | None = None


_HAZARD_KINDS = frozenset(kind.value for kind in _HAZARDS)
_ZONE_LEVELS = ("low", "medium", "high", "critical")


def _severity(level):
    if level == "warning":
        return "medium"
    return level if level in _ZONE_LEVELS else None


def _age_ok(stamp, now, limit):
    return _timestamp(stamp) and 0 <= now - stamp <= limit


class RescueRouteEvaluator:
    def __init__(self, *, validator=None, priority_config=None, max_evidence_age_ns=2_000_000_000,
                 max_sync_offset_ns=0):
        if not _timestamp(max_evidence_age_ns) or max_evidence_age_ns == 0 or not _timestamp(max_sync_offset_ns):
            raise ValueError("Hazard age must be positive and synchronization offset must be nonnegative")
        self.validator = validator if validator is not None else RouteValidator()
        self.priority_config = priority_config
        self.max_evidence_age_ns = min(max_evidence_age_ns, self.validator.config["max_hazard_age_ns"])
        self.max_sync_offset_ns = max_sync_offset_ns

    def evaluate(self, snapshot, route, decision, route_reference: SpatialReference | None, *,
                 hazard_extents=(), lidar_observations=(), coverage=(), unknown_events=()) -> dict:
        """Validate a return candidate and report segment impacts plus unmapped warnings."""
        now = decision.state.timestamp_ns
        report = prioritize_incidents(snapshot, now, config=self.priority_config, unknown_events=unknown_events)
        reference_reason = self._reference_reason(snapshot, decision, route_reference, now)
        extents_by_track = defaultdict(list)
        extent_ids = Counter()
        for extent in hazard_extents:
            if not isinstance(extent, HazardExtent):
                raise TypeError("Expected HazardExtent records")
            if not _timestamp(extent.track_id) or not extent.track_id:
                raise ValueError("Hazard extent requires a positive tracker ID")
            extents_by_track[extent.track_id].append(extent)
            if _label(extent.extent_id):
                extent_ids[extent.extent_id] += 1

        zones, warnings = [], []
        withhold_hazard_coverage = reference_reason is not None
        for incident in report["incidents"]:
            if incident["kind"] not in _HAZARD_KINDS or incident["state"] == TrackState.RESOLVED.value:
                continue
            track_id = incident["track_id"]
            zone, reason = self._project(
                incident, extents_by_track.get(track_id, ()), extent_ids, route_reference, reference_reason, now,
            )
            if zone is not None:
                zones.append(zone)
                continue
            warnings.append({
                "incident_id": incident["incident_id"], "track_id": track_id, "kind": incident["kind"],
                "severity": incident["severity"], "evidence_status": incident["evidence_status"],
                "reason": reason, "segment_indices": [],
            })
            if incident["information_kind"] != InformationKind.UNKNOWN.value:
                withhold_hazard_coverage = True

        # Only the caller can supply independent coverage. An unresolved
        # spatial warning prevents claims of clearance anywhere on this route.
        coverage = tuple(c for c in coverage if not withhold_hazard_coverage or c.kind != "hazard")
        validation = self.validator.validate(
            route, decision, now, lidar_observations=lidar_observations, hazard_zones=zones, coverage=coverage,
        )
        report["route_impact"] = {
            "reference_issue": reference_reason,
            "status": validation.status.value,
            "segment_counts": dict(Counter(segment.status.value for segment in validation.segments)),
            "blocked_segments": list(validation.blocked_segments),
            "hazard_matches": [
                {"segment_index": segment.index, "zone_ids": list(segment.hazard_zone_ids)}
                for segment in validation.segments if segment.hazard_zone_ids
            ],
            "hazard_coverage_withheld": withhold_hazard_coverage,
            "accepted_zones": [{**asdict(zone), "center_m": list(zone.center_m)} for zone in zones],
            "warnings": warnings,
            "validation": json.loads(validation.to_json()),
        }
        return report

    @staticmethod
    def _reference_reason(snapshot, decision, reference, now):
        if reference is None or not isinstance(reference, SpatialReference):
            return "route_reference_missing"
        if asdict(reference.mission) != snapshot["mission"]:
            return "route_mission_or_clock_mismatch"
        if SpatialReference.from_navigation(reference.mission, decision) != reference:
            return "route_reference_disagrees_with_navigation"
        if snapshot["timestamp_ns"] != now:
            return "rescue_snapshot_not_current"
        return None

    def _project(self, incident, extents, extent_ids, reference, reference_reason, now):
        if incident["information_kind"] != InformationKind.OBSERVED.value:
            return None, "hazard_condition_unknown" if incident["track_id"] is None else "hazard_inferred"
        if incident["state"] != TrackState.ACTIVE.value:
            return None, "hazard_track_stale"
        event = incident["latest_event"]
        location = event["location"]
        if location is None:
            return None, "hazard_unlocalized"
        if reference_reason is not None:
            return None, reference_reason
        if event["mission"] != asdict(reference.mission):
            return None, "hazard_mission_or_clock_mismatch"
        if location["reference"] != asdict(reference):
            return None, "hazard_frame_origin_or_segment_mismatch"
        if not extents:
            return None, "hazard_extent_missing"
        if len(extents) != 1:
            return None, "hazard_extent_ambiguous"
        extent = extents[0]
        if _label(extent.extent_id) and extent_ids[extent.extent_id] != 1:
            return None, "hazard_extent_ambiguous"
        if extent.reference != reference:
            return None, "extent_reference_mismatch"
        target = location["target_evidence_id"]
        if extent.target_evidence_id != target or extent.extent_id in (target, location["measurement_id"]):
            return None, "extent_not_independent_or_target_mismatch"
        if (not _label(extent.extent_id) or not _label(extent.provenance)
                or not isinstance(extent.method, ExtentMethod)
                or (extent.method is ExtentMethod.SYNTHETIC_TRUTH and not reference.mission.synthetic)
                or not isinstance(extent.center_m, (tuple, list)) or len(extent.center_m) != 3
                or not all(_finite(v) for v in extent.center_m)
                or not _finite(extent.radius_m) or extent.radius_m <= 0
                or not _finite(extent.uncertainty_m) or extent.uncertainty_m < 0):
            return None, "extent_geometry_or_provenance_invalid"
        stamps = (incident["last_seen_ns"], location["target_timestamp_ns"], location["timestamp_ns"], extent.timestamp_ns)
        if not all(_age_ok(stamp, now, self.max_evidence_age_ns) for stamp in stamps):
            return None, "hazard_evidence_stale_or_future"
        if max(abs(extent.timestamp_ns - location["timestamp_ns"]),
               abs(extent.timestamp_ns - location["target_timestamp_ns"])) > self.max_sync_offset_ns:
            return None, "extent_unsynchronized"
        uncertainty = extent.uncertainty_m + location["uncertainty_m"]
        if math.dist(extent.center_m, location["position_m"]) > extent.radius_m + uncertainty:
            return None, "extent_disagrees_with_localized_point"
        levels = [level for level in (_severity(incident["severity"]), _severity(extent.severity)) if level]
        if not levels:
            return None, "hazard_severity_unknown"
        return HazardZone(
            f"rescue:{extent.track_id}", min(stamps), reference.coordinate_frame,
            reference.position_origin, reference.segment, tuple(float(v) for v in extent.center_m),
            float(extent.radius_m), float(uncertainty), max(levels, key=_ZONE_LEVELS.index),
            f"{extent.method.value} {extent.extent_id} · {extent.provenance}", True,
        ), None
