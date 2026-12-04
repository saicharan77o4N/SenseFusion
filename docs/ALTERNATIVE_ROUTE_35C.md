# Step 35C: bounded alternative return-route candidates

`AlternativeReturnPlanner.plan(route, decision, evidence, additional_lidar_observations=(), hazard_zones=(), coverage=())` consumes a live Step 33 return candidate, its exact qualifying navigation decision, and a current LiDAR evidence record. It first validates the original route using all supplied evidence. It searches only when that assessment is blocked or hazardous. Unknown original routes are not treated as confirmed blockage, and provisionally clear routes do not trigger a detour.

The planner builds a current Step 35B ray-space snapshot using the same validator instance. It searches only ray-supported cells using six face-neighbors and a Manhattan-distance A* heuristic. The current measured position and the original reachable return anchor must be supported. The search conservatively inflates hit voxels by the configured clearance margin, route/localization uncertainty, the maximum admitted scan point uncertainty and voxel geometry. It also excludes cells near current eligible localized hazard spheres. It collapses collinear runs only, retaining corners and the exact original anchor. Planned intermediate points are marked `planned_candidate`, with no historical waypoint IDs. The original route's complete/partial status, source frame, origin, segment, uncertainty and exact live validation context are retained.

Defaults limit search to 4,096 expansions, 2,000,000 hit-neighborhood checks and 64 candidate segments. Large uncertainty or unsupported geometry may cause abstention. These are search budgets, not hard real-time limits on the existing validator. The current map is bounded by the Step 35B range and sampling configuration. The search does not accumulate scans or bridge localization segments.

## Result states

- `original_provisionally_clear`: no detour needed under the supplied evidence.
- `original_unknown`: no confirmed blockage or localized hazard for the original candidate.
- `no_supported_alternative`: current geometry, search budget or final validation does not admit a candidate. A failed final validation is retained as diagnostics, but the rejected path is not exposed as a candidate.
- `unverified_candidate`: a ray-supported proposal was found, but final validation remains unknown; do not select as a cleared route.
- `provisionally_clear_alternative`: the existing validator found full independently supplied obstacle/hazard coverage and no intersecting eligible obstacle or hazard for this candidate. This is not flight clearance.

All candidates are revalidated against the original full set of supplied LiDAR observations, hazard zones and coverage. Additional scans can reject a proposal even if they were not part of the search grid. Ray-supported cells never generate `SpatialCoverage`. The method attempts one candidate only; failure does not prove no physical path exists.

## Integration boundary

The caller must supply compatible mission/clock evidence. For rescue-aware use, project hazards using the Step 34C `RescueRouteEvaluator`, honor its hazard-coverage withholding policy, and evaluate the proposed route through that wrapper again. This standalone navigation module does not replace rescue mission/clock validation or resolve unlocalized hazards. Step 35F must exercise the combined interface. Do not present standalone provisional clearance as a rescue-aware result before that integration.

A successful detour targets the same known reachable anchor. A partial candidate does not become a complete return. The implementation does not discover or certify new exits, build a persistent global occupancy map, or issue control commands. Current LiDAR rays cannot establish completely observed 3D volumes. Real navigation and hazard coverage remain unverified under TRAJ-02/03.

## Verification

`python -m unittest discover -s tests -p test_alternative_route.py -v`

The controlled fixtures exercise horizontal and vertical detours, independent synthetic coverage, missing obstacle/hazard coverage, partial status, blocked and occluded anchors, sparse rays, search budgets, replacement decisions, duplicate evidence, stale scans, deterministic output, exact off-center anchors, and final rejection using additional LiDAR evidence. Synthetic coverage is supplied as independent labeled fixture data, not measured volumetric coverage. Real recorded evaluation and repository-wide verification remain pending.
