"""Bounded 3-D alternative return candidates; no flight authorization."""
from dataclasses import dataclass, replace
import heapq
import itertools
import json
import math

import numpy as np

from .return_planner import ReturnPoint, ReturnStatus
from .route_validator import RouteValidator, SegmentStatus, _age, _id, _number, _vector
from .spatial_coverage import RaySpaceEstimator, RaySpaceConfig


@dataclass(frozen=True)
class AlternativeConfig:
    max_expansions: int = 4096
    max_segments: int = 64
    max_hit_checks: int = 2_000_000

    def __post_init__(self):
        for name, limit in (('max_expansions', 20000), ('max_segments', 128),
                            ('max_hit_checks', 5_000_000)):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= limit:
                raise ValueError(f'Invalid alternative search budget: {name}')


@dataclass(frozen=True)
class AlternativeResult:
    status: str
    reasons: tuple
    original_validation: object
    candidate: object = None
    candidate_validation: object = None
    expanded_cells: int = 0
    ray_space: object = None

    def to_dict(self):
        return dict(schema_version=1, status=self.status, reasons=self.reasons,
                    original_validation=self.original_validation.to_dict(),
                    candidate=None if self.candidate is None else self.candidate.to_dict(),
                    candidate_validation=None if self.candidate_validation is None else self.candidate_validation.to_dict(),
                    expanded_cells=self.expanded_cells,
                    ray_space=None if self.ray_space is None else self.ray_space.to_dict(),
                    provenance=('same_return_anchor', 'ray_supported_search_only',
                                'independent_validation_required', 'no_flight_command'))

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False)


class _BudgetExceeded(Exception):
    pass


class AlternativeReturnPlanner:
    """Search fresh ray support with six face-neighbors; validate every candidate.

    Caller supplies the existing historical ReturnRoute and independently
    established hazard zones/coverage in that route's mission and clock.
    Never convert ray support to SpatialCoverage. Rescue consumers must use
    the Step 34C wrapper as well, including its coverage-withholding policy.
    """
    def __init__(self, config=None, *, ray_config=None, validator=None):
        self.config = AlternativeConfig() if config is None else config
        if not isinstance(self.config, AlternativeConfig):
            raise TypeError('Expected AlternativeConfig')
        self.validator = RouteValidator() if validator is None else validator
        self.estimator = RaySpaceEstimator(ray_config, validator=self.validator)

    def plan(self, route, decision, evidence, *, additional_lidar_observations=(),
             hazard_zones=(), coverage=()):
        now = decision.state.timestamp_ns
        scans = (evidence,) + tuple(additional_lidar_observations)
        zones, coverage = tuple(hazard_zones), tuple(coverage)
        original = self.validator.validate(route, decision, now, lidar_observations=scans,
                                           hazard_zones=zones, coverage=coverage)
        def result(status, reason, *, candidate=None, validation=None, expanded=0, space=None):
            return AlternativeResult(status, (reason,), original, candidate, validation, expanded, space)
        if original.status == SegmentStatus.CLEAR:
            return result('original_provisionally_clear', 'no_detour_needed')
        if original.status not in (SegmentStatus.BLOCKED, SegmentStatus.HAZARDOUS):
            return result('original_unknown', 'no_confirmed_blockage_or_hazard_to_avoid')
        if route.status not in (ReturnStatus.COMPLETE, ReturnStatus.PARTIAL) or len(route.waypoints)<2:
            return result('no_supported_alternative', 'original_route_not_admitted')
        space = self.estimator.estimate(evidence, decision)
        if not space.matches(decision, evidence):
            return result('no_supported_alternative', 'current_ray_space_unavailable', space=space)
        if not space.ray_supported_cells:
            return result('no_supported_alternative', 'no_ray_supported_cells', space=space)
        identity = (space.coordinate_frame, space.position_origin, space.segment)
        start, goal = route.waypoints[0], route.waypoints[-1]
        voxel = space.voxel_size_m
        origin = np.asarray(space.grid_origin_m)
        if len(zones)>128 or len(scans)>8 or len(coverage)>256:
            return result('no_supported_alternative', 'search_evidence_budget_exceeded', space=space)
        # Current scan is admitted a second time to recover per-return bounds.
        admitted, reason = self.validator._lidar(evidence, now, identity, {now: decision})
        if reason or admitted is None:
            return result('no_supported_alternative', 'current_scan_no_longer_admitted', space=space)
        points, bounds = admitted
        if not np.isfinite(bounds).all():
            return result('no_supported_alternative', 'invalid_obstacle_uncertainty', space=space)
        margin = self.validator.config['clearance_margin_m'] + max(
            route.max_position_uncertainty_m, decision.state.position_uncertainty_m,
            *(p.uncertainty_m for p in route.waypoints))
        # Include all raw returns, including hits beyond the grid range that can
        # still intersect the clearance margin. Quantize in the current grid.
        # Reject extreme geometry rather than overflow integer conversion.
        relative = points - origin
        max_bound = float(np.max(bounds))
        radius = margin + max_bound + math.sqrt(3)*voxel
        if not math.isfinite(radius) or radius/voxel > 32:
            return result('no_supported_alternative', 'obstacle_inflation_exceeds_search_budget', space=space)
        near = np.all(np.abs(relative) <= space.max_range_m + radius + voxel, axis=1)
        hits = {tuple(int(x) for x in row) for row in np.floor(relative[near]/voxel+.5).astype(np.int64)}
        # A cell's whole voxel can touch the clearance-inflated hit voxel.
        # Deliberately conservative search heuristic; actual validation uses raw points.
        n = math.ceil(radius/voxel)
        if (2*n+1)**3 > self.config.max_hit_checks:
            return result('no_supported_alternative', 'hit_stencil_budget_exceeded', space=space)
        offsets = tuple((x,y,z) for x,y,z in itertools.product(range(-n,n+1),repeat=3)
                        if x*x+y*y+z*z <= (radius/voxel)**2)
        hazards = []
        for z in zones:
            c = _vector(z.center_m)
            if (z.spatially_localized is True and _id(z.zone_id) and _id(z.provenance) and c is not None and
                    (z.coordinate_frame,z.position_origin,z.segment)==identity and
                    _age(z.timestamp_ns,now,self.validator.config['max_hazard_age_ns']) and
                    _number(z.radius_m) and _number(z.uncertainty_m) and z.severity in ('low','medium','high','critical')):
                hazards.append((tuple(float(x) for x in c), margin+z.radius_m+z.uncertainty_m+math.sqrt(3)*voxel/2))
        cells = set(space.ray_supported_cells)
        delta = np.asarray(goal.position_m)-origin
        if not np.isfinite(delta).all() or np.any(np.abs(delta)>space.max_range_m+voxel):
            return result('no_supported_alternative', 'return_anchor_outside_current_map', space=space)
        target = tuple(int(x) for x in np.floor(delta/voxel+.5))
        zero = (0,0,0)
        if target == zero or target not in cells or zero not in cells:
            return result('no_supported_alternative', 'start_or_anchor_not_ray_supported', space=space)
        memo = {}; checks=0; expanded=0
        def allowed(cell):
            nonlocal checks
            if cell in memo:
                return memo[cell]
            if cell not in cells:
                return False
            center = space.cell_center(cell)
            ok = not any(math.dist(center,c)<=r for c,r in hazards)
            if ok and hits:
                checks += len(offsets)
                if checks > self.config.max_hit_checks:
                    raise _BudgetExceeded
                a,b,c=cell
                ok = not any((a+x,b+y,c+z) in hits for x,y,z in offsets)
            memo[cell]=ok
            return ok
        def heuristic(cell): return sum(abs(a-b) for a,b in zip(cell,target))
        neighbors = ((1,0,0),(-1,0,0),(0,1,0),(0,-1,0),(0,0,1),(0,0,-1))
        try:
            if not allowed(zero) or not allowed(target):
                return result('no_supported_alternative', 'start_or_anchor_near_known_obstacle_or_hazard', space=space)
            queue=[(heuristic(zero),0,zero)]; cost={zero:0}; parent={}; found=False
            while queue:
                _,g,u=heapq.heappop(queue)
                if g!=cost[u]: continue
                if expanded>=self.config.max_expansions: raise _BudgetExceeded
                expanded+=1
                if u==target:
                    found=True; break
                for a,b,c in neighbors:
                    v=(u[0]+a,u[1]+b,u[2]+c)
                    if g+1>=cost.get(v,math.inf) or not allowed(v): continue
                    cost[v]=g+1; parent[v]=u
                    heapq.heappush(queue,(g+1+heuristic(v),g+1,v))
        except _BudgetExceeded:
            return result('no_supported_alternative', 'search_budget_exhausted', expanded=expanded, space=space)
        if not found:
            return result('no_supported_alternative', 'no_connected_supported_path', expanded=expanded, space=space)
        path=[target]
        while path[-1]!=zero: path.append(parent[path[-1]])
        path.reverse()
        # Collapse only collinear runs, never diagonal shortcuts through unknown cells.
        corners=[path[0]]
        for a,b,c in zip(path,path[1:],path[2:]):
            if tuple(y-x for x,y in zip(a,b)) != tuple(y-x for x,y in zip(b,c)):
                corners.append(b)
        corners.append(path[-1])
        locations=[space.cell_center(cell) for cell in corners[1:]]
        # The final cell center and the exact original anchor are in the same
        # supported voxel. Keep that connector, rather than shortcut a corner.
        if math.dist(locations[-1],goal.position_m)<=1e-9:
            locations.pop()
        if len(locations)+1>self.config.max_segments:
            return result('no_supported_alternative', 'candidate_segment_budget_exceeded', expanded=expanded, space=space)
        middle=tuple(ReturnPoint(p,*identity,now,'planned_candidate',margin-self.validator.config['clearance_margin_m'],
                                 ('ray_supported_search',),None) for p in locations)
        waypoints=(start,)+middle+(goal,)
        candidate=replace(route, waypoints=waypoints,
                          distance_m=sum(math.dist(a.position_m,b.position_m) for a,b in zip(waypoints,waypoints[1:])),
                          reasons=route.reasons+('alternative_ray_supported_candidate',),
                          provenance=route.provenance+('planned_not_observed_waypoints','same_return_anchor'))
        validation=self.validator.validate(candidate,decision,now,lidar_observations=scans,
                                           hazard_zones=zones,coverage=coverage)
        if validation.status in (SegmentStatus.BLOCKED,SegmentStatus.HAZARDOUS):
            return result('no_supported_alternative', 'candidate_rejected_by_current_validation',
                          validation=validation, expanded=expanded,space=space)
        if validation.status==SegmentStatus.CLEAR:
            return result('provisionally_clear_alternative','independent_coverage_and_validation_passed',
                          candidate=candidate,validation=validation,expanded=expanded,space=space)
        return result('unverified_candidate','independent_clearance_not_established',
                      candidate=candidate,validation=validation,expanded=expanded,space=space)
