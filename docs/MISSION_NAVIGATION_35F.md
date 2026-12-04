# Step 35F: mission navigation and rescue orchestration

`src.rescue.mission_navigation.MissionNavigation` integrates published adaptive
navigation decisions, the turn-aware trajectory cache, rescue tracking and
prioritization, historical return planning, ray-space estimation, bounded
alternative planning and rescue-aware route validation. The controller neither
loads sensors nor issues flight commands. It does not change adaptive navigation
defaults or enable experimental alignment/IMU initialization.

## Consumer contract

Create a new controller for each mission and clock (including each replay run).
Call `advance(mission, decision, health=..., events=..., manual_return=...,
cancel_return=...)` once per strictly increasing navigation decision. Events must
have that mission identity and exact decision timestamp; source evidence may be
older but must be causal. On a gap, submit a published unavailable/partial
navigation decision rather than inventing coordinates. The tracker ages with
empty updates. The adapter and any clock synchronization belong to upstream
producers. The fire and navigation recordings must remain separate missions.

A current eligible GPS entry with healthy availability, freshness and validity
establishes healthy operation. Explicit loss after that operation triggers a
return request once. GPS unavailable before any healthy operation is labeled
separately and does not trigger automatic return. Missing or wrong-time health
is unknown. Degraded/recovering GPS does not rearm the loss trigger. A manual or
automatic return intent remains active until cancelled, even if GPS recovers.
Cancelling during an outage does not immediately retrigger it. A later eligible
healthy GPS observation rearms detection of a subsequent loss. These are
operator-interface semantics, not a flight policy.

`status()` is cheap and never contains a previous clearance result. Call
`assess(mission, decision, primary_lidar=..., additional_lidar_observations=...,
hazard_extents=..., coverage=..., include_ray_space=False)` on the exact latest
live decision at a bounded display/report cadence. Supply current evidence on
every assessment; no geometry or route assessment is automatically retained.
`assess_json` serializes the resulting snapshot. The dashboard must invalidate
previous results on any new tick, evidence change, resolution or elapsed expiry;
wall-clock expiration, scheduling, threading and UI wiring are not implemented
here. The caller must serialize access to the controller. Use
`resolve_incident(mission, decision, track_id, provenance=...)` only for explicit
independently supported closure, never because a sensor stopped detecting it.

## Route evidence and candidate selection

The existing return planner preserves localization continuity and a reachable
anchor. The rescue evaluator projects only eligible independently supported
hazard extents; unresolved unmapped observed or inferred hazards withhold hazard
coverage. If the tracker has evicted any history, the controller conservatively
withholds hazard coverage for the rest of that controller's lifetime. This
additional policy is intentionally conservative, even if an evicted track was
not a hazard. Guard reasons are explicit in the report.

When the original route is blocked or hazardous and a primary LiDAR scan is
available, the alternative planner receives only rescue-approved zones and the
filtered coverage. It searches the current ray-supported space and retains the
original reachable anchor and complete/partial route classification. The rescue
evaluator validates the actual proposed detour again. Disagreement between the
two validation paths suppresses selection. A route is `preferred_candidate` only
when its current validation is `provisionally_clear`; partial routes still end
at a local anchor and are not complete returns. Unknown proposals may be shown
as unverified but cannot be preferred. Ray evidence is never promoted to fully
observed obstacle or hazard coverage. Coverage and bare LiDAR records rely on the
caller's independent mission/clock and calibration attestation as well as the
existing validator's frame, time, pose and provenance checks. Synthetic fixes,
extents and coverage are controlled fixtures, not inferred real-world geometry.

The report includes mission and decision time, navigation state, trajectory,
rescue snapshot and ranked incidents, original and alternative assessments,
coverage guard reasons and optional ray space. All outputs are proposals for
operator review, not collision-free paths, vehicle commands or safety clearance.

## Verification

`python -m unittest discover -s tests -p test_mission_navigation.py -v`

24 controlled regression tests use actual cache, tracker, planner, estimator and
validator logic with published decision fixtures. They cover GPS startup/loss,
recovery eligibility, cancellation, detours, hazard extent admission, unmapped
and inferred hazards, missing independent coverage, stale evidence, decision
identity and clock mismatch, total localization loss, partial returns, bounded
history eviction, explicit resolution and current-only reporting. The 24 new
and 51 previous Step 35 tests passed in an isolated reconstructed environment;
full repository verification is pending. The tests do not execute recorded
adaptive navigation or validate sensor calibration, coverage or flight dynamics.
