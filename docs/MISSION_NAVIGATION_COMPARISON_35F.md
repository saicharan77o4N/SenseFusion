# Step 35F — Integrated mission navigation evaluation

## Scope and method

December 4, 2026. Step 34 baseline: `9f0162f`. Steps 35B–35F add current-scan ray-space evidence, bounded 3D A* detours, turn-aware waypoint retention and the mission navigation controller. Existing adaptive navigation defaults remain unchanged. The synthetic-only run and complete evaluator run both passed all 23 controlled checks. The following recorded results are transcribed from the complete evaluator's console output. The recorded runs use two Newer College subsets, four scenarios each; the original subset has reference-derived simulated GPS, whereas the extended subset has no GPS. They do not share a mission clock or target geometry with the fire replay.

## Recorded results

| Mission | Scenario | Ticks | Reports | Partial candidate | Rejected | Original blocked | Original unknown | Ray-space available | Preferred | Wall time (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Original | clean | 100 | 11 | 10 | 0 | 6 | 4 | 7 | 0 | 7.16 |
| Original | gps failure | 100 | 11 | 9 | 0 | 5 | 4 | 7 | 0 | 6.32 |
| Original | lidar failure | 100 | 30 | 8 | 21 | 7 | 22 | 9 | 0 | 4.09 |
| Original | simultaneous failure | 100 | 12 | 8 | 3 | 7 | 4 | 9 | 0 | 4.06 |
| Extended 12–23 s | clean | 109 | 14 | 13 | 0 | 5 | 8 | 6 | 0 | 6.73 |
| Extended 12–23 s | gps failure | 109 | 14 | 0 | 0 | 0 | 0 | 6 | 0 | 4.74 |
| Extended 12–23 s | lidar failure | 109 | 16 | 11 | 4 | 5 | 10 | 7 | 0 | 4.72 |
| Extended 12–23 s | simultaneous failure | 109 | 15 | 11 | 3 | 5 | 9 | 7 | 0 | 4.60 |
| **Total** | | **836** | **123** | **70** | **31** | **40** | **61** | **58** | **0** | **42.42** |

Twenty-two reports had no return request. No recorded report contained a complete return candidate, preferred route, provisional clearance, or confirmed ray coverage. All 40 blocked original assessments reported `no_supported_alternative`; all other reports did not attempt a detour. Counts are sampled reports, not unique paths or independently labeled obstacles. Sparse ray support is not volumetric traversability evidence.

Navigation mode counts: 748 LiDAR-only, 16 GPS-only, 5 GPS-assisted partial, 4 LiDAR–IMU, 4 IMU-only and 59 unavailable. 777/836 (92.94%) ticks published a non-unavailable mode; this includes partial/orientation-only results and is not a positional accuracy or safety metric. GPS states: 360 healthy, 40 lost after healthy and 436 unavailable before healthy. GPS failure on the original subset triggered and latched return intent; GPS absent at startup in the extended subset did not trigger automatic return. Healthy GPS status does not imply GPS contribution to the LiDAR solution.

## Controlled synthetic checks

All 23 checks passed, including provisionally clear original routes with independent coverage, obstacle and hazard detours, independent geometry checks, exact anchor preservation, no promotion of ray evidence to full coverage, missing hazard extent, unlocalized and inferred hazard handling, missing independent coverage, total localization loss, no retained clearance and GPS startup absence. Synthetic fixtures supply geometry, target fixes, hazard extents and coverage; they do not validate real-world calibration, obstacle detection accuracy, or autonomous flight.

## Timing

| Component | Per-run median range (ms) | Per-run P95 range (ms) | Largest measured sample (ms) |
|---|---:|---:|---:|
| Adaptive navigation | 10.0040–15.9172 | 12.4871–22.8446 | 32.8200 |
| Controller advance | 0.0395–0.0492 | 0.0463–0.1255 | 0.2024 |
| Full assessment | 0.3942–26.0932 | 8.5185–87.6059 | 110.0860 |
| JSON serialization | 0.1177–0.7827 | 0.8963–1.8425 | 2.0163 |

Timing ranges summarize individual runs; no pooled median or P95 is claimed. Largest reported payload was 56,645 bytes. Summed run wall time was 42.42 s; this navigation-only experiment does not establish integrated fire/perception/dashboard throughput. Keep `advance` on navigation ticks and invoke expensive `assess` at a bounded display cadence, with immediate invalidation of older results and revalidation on current evidence. A new tick or evidence change must not preserve an earlier clearance.

## Engineering decisions and limitations

- TRAJ-02: mitigated within current-scan search-support scope. All eligible in-range obstacle hits are retained; bounded ray samples support candidate search only. Full 3D coverage, occlusion, calibration and uncertainty require independent evidence. Recorded clearance remains unknown or blocked.
- TRAJ-03: implemented and verified in controlled geometry; A* searches bounded current ray support, preserves the original reachable anchor and requires independent final validation. Real-world detour availability and new exit discovery remain open; do not promise alternate paths where support is insufficient.
- TRAJ-04: turn-aware cache retains actual measured corners with configurable 35-degree and 0.15 m defaults; continuity and evidence safeguards preserved. Noise, small turns and flight geometry remain unvalidated.
- TRAJ-05: controller distinguishes startup absence from in-mission loss, gates rearming on healthy eligible GPS, latches return intent until cancel. Product UI integration remains.
- TRAJ-06: controller does not carry forward a previous assessment. Wall-clock expiry, current-only UI display, scheduling and serialized controller access remain Day 5 requirements.
- GPS-03, NAV-FUSION-02, IMU-MOTION-01/07 and RESCUE-01: retain P1 status. Recorded frame/origin alignment, translation initialization and target geometry are not independently justified. Keep experimental navigation features opt-in; demonstrate integrated spatial rescue on labeled synthetic missions, not on an artificial merge of the unrelated recordings.
- EVAL-02: full multimodal runtime remains unverified; use navigation/perception scheduling and profile the complete Day 5 application.

The 75 new Step 35 unit tests passed in their respective local runs. The full 459-test checkpoint passed before adding the final 24 integration tests; full 483-test verification is pending at report creation. No new dependencies were introduced. This is a software prototype for operator review, not a collision-free flight planner or operational rescue safety system.

See [spatial coverage](SPATIAL_COVERAGE_35B.md), [alternative route](ALTERNATIVE_ROUTE_35C.md), [turn-aware trajectory](TURN_AWARE_TRAJECTORY_35D.md), and [mission navigation](MISSION_NAVIGATION_35F.md).
