"""Bounded, single-scan LiDAR ray support for proposing routes, not clearing them."""
from dataclasses import dataclass, field, fields
import json
import math

import numpy as np

from .route_validator import RouteValidator, _published_lidar_pose


@dataclass(frozen=True)
class RaySpaceConfig:
    voxel_size_m: float = 0.5
    max_range_m: float = 15.0
    max_rays: int = 1024

    def __post_init__(self):
        for x in (self.voxel_size_m, self.max_range_m):
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x <= 0:
                raise ValueError('Expected positive finite ray-space dimensions')
        if not 0.05 <= self.voxel_size_m <= 5.0 or not 0.05 <= self.max_range_m <= 100.0:
            raise ValueError('Ray-space dimensions outside supported prototype limits')
        if type(self.max_rays) is not int or not 1 <= self.max_rays <= 8192:
            raise ValueError('Invalid ray budget')
        ratio = self.max_range_m / self.voxel_size_m
        if not math.isfinite(ratio) or not 1 <= ratio <= 256 or self.max_rays * math.ceil(2 * ratio) > 250_000:
            raise ValueError('Ray-space sampling budget exceeded')


@dataclass(frozen=True)
class RaySpaceSnapshot:
    timestamp_ns: int
    available: bool
    coordinate_frame: str | None
    position_origin: str | None
    segment: int | None
    grid_origin_m: tuple | None
    voxel_size_m: float
    max_range_m: float
    evidence_id: str | None
    valid_returns: int
    sampled_rays: int
    hit_cells: tuple
    ray_supported_cells: tuple
    reasons: tuple
    provenance: tuple = ('single_scan_sampled_ray_support', 'not_volumetric_clearance',
                         'not_hazard_coverage', 'not_flight_authorization')
    _decision: object = field(default=None, repr=False, compare=False)
    _evidence: object = field(default=None, repr=False, compare=False)

    def matches(self, decision, evidence):
        """Bind a live proposal to the actual qualifying decision and evidence objects."""
        return self.available and self._decision is decision and self._evidence is evidence

    def to_dict(self):
        data = {f.name: getattr(self, f.name) for f in fields(self) if not f.name.startswith('_')}
        data['schema_version'] = 1
        # No SpatialCoverage objects can be created from these sparse rays alone.
        data['confirmed_obstacle_coverage'] = []
        data['confirmed_hazard_coverage'] = []
        return data

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False)

    def cell_center(self, cell):
        if self.grid_origin_m is None:
            raise ValueError('Grid origin unavailable')
        if len(cell) != 3 or any(type(k) is not int for k in cell):
            raise ValueError('Expected three integer cell coordinates')
        return tuple(a + k * self.voxel_size_m for a, k in zip(self.grid_origin_m, cell))


class RaySpaceEstimator:
    """Use the existing route validator's exact scan admission and pose contract.

    A hit marks endpoint evidence in a voxel, not the whole voxel as occupied.
    Ray samples mark candidate space, not a completely observed free volume.
    Unlisted cells are unknown. No accumulation across scans, missions or frames.
    A consumer must bind the snapshot to the exact current decision and scan.
    """
    def __init__(self, config=None, *, validator=None):
        self.config = RaySpaceConfig() if config is None else config
        if not isinstance(self.config, RaySpaceConfig):
            raise TypeError('Expected RaySpaceConfig')
        self.validator = RouteValidator() if validator is None else validator

    def estimate(self, evidence, decision):
        s = decision.state
        now = s.timestamp_ns
        if type(now) is not int or now < 0:
            raise ValueError('Expected nonnegative integer decision time')
        c = self.config
        identity = (s.position_frame, s.position_origin, s.segment)

        def unavailable(reason):
            # Do not expose unverified coordinates or a stale grid as current.
            return RaySpaceSnapshot(now, False, None, None, None, None,
                                    float(c.voxel_size_m), float(c.max_range_m), None,
                                    0, 0, (), (), (reason,))

        if (not isinstance(identity[0], str) or not identity[0].strip() or
                identity[1] != 'lidar_origin' or type(identity[2]) is not int or identity[2] < 0):
            return unavailable('current_lidar_frame_or_segment_unavailable')
        # Single-scan estimator: require exact current scan time, not a held cloud.
        if getattr(getattr(evidence, 'scan', None), 'timestamp_ns', None) != now:
            return unavailable('scan_not_current')
        try:
            published = _published_lidar_pose(decision, now, identity)
            if published is None:
                return unavailable('current_lidar_pose_unavailable')
            admitted, reason = self.validator._lidar(evidence, now, identity, {now: decision})
            if reason is not None or admitted is None:
                return unavailable(reason or 'lidar_evidence_not_admitted')
        except (AttributeError, TypeError, ValueError, OverflowError, IndexError):
            return unavailable('lidar_evidence_invalid')

        points, uncertainty = admitted
        origin = published[:3, 3]
        with np.errstate(over='ignore', invalid='ignore', divide='ignore'):
            relative = points - origin
            ranges = np.linalg.norm(relative, axis=1)
        if (not np.isfinite(relative).all() or not np.isfinite(ranges).all() or
                not np.isfinite(uncertainty).all() or np.any(uncertainty < 0) or np.any(ranges <= 0)):
            return unavailable('nonfinite_or_degenerate_transformed_returns')

        voxel = float(c.voxel_size_m)
        maximum = float(c.max_range_m)
        # Grid is centered on the current published sensor position. Use a
        # bounded integer encoding to compare sample cells against all hit cells.
        half = math.ceil(maximum / voxel + 0.5)
        base = 2 * half + 1

        def cells(x):
            return np.floor(x / voxel + 0.5).astype(np.int64)

        def encode(k):
            q = k + half
            return (q[..., 0] * base + q[..., 1]) * base + q[..., 2]

        def decode(ids):
            return tuple((int(k // (base * base)) - half,
                          int((k // base) % base) - half,
                          int(k % base) - half) for k in ids)

        hits = np.unique(encode(cells(relative[ranges <= maximum])))
        step = voxel / 2.0
        # Stop well before the uncertain endpoint. This is a conservative
        # sampling heuristic, not a validated beam/occlusion volume model.
        usable = np.minimum(maximum, ranges - uncertainty - math.sqrt(3) * voxel / 2.0)
        candidates = np.flatnonzero(usable >= step)
        if len(candidates) > c.max_rays:
            candidates = candidates[np.linspace(0, len(candidates) - 1, c.max_rays, dtype=int)]
        support = np.empty(0, dtype=np.int64)
        if len(candidates):
            steps = np.arange(1, math.floor(maximum / step) + 1, dtype=float) * step
            directions = relative[candidates] / ranges[candidates, None]
            xyz = directions[:, None, :] * steps[None, :, None]
            ids = encode(cells(xyz))
            within = steps[None, :] <= usable[candidates, None]
            # A sampled nearer hit shadows all subsequent samples along that ray.
            # Other directions may still contribute candidate evidence.
            shadowed = np.logical_or.accumulate(np.isin(ids, hits) & within, axis=1)
            support = np.unique(ids[within & ~shadowed])
            support = np.setdiff1d(support, hits, assume_unique=True)

        reasons = ('sparse_rays_do_not_establish_complete_volume',)
        if not len(support):
            reasons += ('no_ray_supported_cells',)
        return RaySpaceSnapshot(now, True, *identity, tuple(float(x) for x in origin),
                                voxel, maximum, evidence.evidence_id, len(points), len(candidates),
                                decode(hits), decode(support), reasons, _decision=decision, _evidence=evidence)
