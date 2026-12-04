# Step 35D — Turn-aware waypoint retention

The version-1 trajectory configuration adds `turn_angle_deg` (35 degrees) and `turn_min_leg_m` (0.15 m). Existing configurations that omit these fields use the same defaults. The original 1 m distance, 1 s interval and 1,000 waypoint budget remain unchanged.

## Causal retention

For a retained point A, an immediately preceding skipped fresh measured point B and the next fresh measured point C, compare the 3D displacement vectors A→B and B→C. If both lengths reach the minimum and the direction change reaches the angle threshold, retain B before evaluating whether C meets the usual distance or time sampling condition. B keeps its original timestamps, sources, provenance and position uncertainty. No interpolated corner is created. The calculation occurs only when C arrives; B is not advertised as a known corner at its own earlier time.

Only the latest skipped eligible point is buffered. The buffer is cleared on discontinuity, unavailable/invalid position, frame/origin/segment change, or a subsequent noneligible observation. Predicted, retained and delayed samples cannot themselves become turn candidates. All pending prediction, uncertainty and noncurrent flags up through B stay on the A→B connection; the following connection begins with C's evidence. A bad preceding link cannot be repaired by retaining a corner. Original mission-start, predecessor and bounded eviction rules apply. The live scan-time decision history and exact-current-decision checks are unchanged.

`observe()` returns the latest newly retained waypoint (or `None`). A promoted corner can be older than the current input; when both B and C are retained in one call, the return value is C. Consumers needing all retained points should use `waypoints()` or `to_dict()` rather than assuming one returned record per input. No serialization schema version bump is required.

## Verification and limitations

`python -m unittest discover -s tests -p test_turn_aware_trajectory.py -v` exercises 16 controlled tests, including an L-shaped path, simultaneous promotion and normal sampling, straight motion, reversal, vertical turn, small motion rejection, configuration, gap/frame changes, prior evidence flags, uncertainty, retained GPS duplicates, capacity eviction and exact live decision identity. A corner fixture with A=(0,0,0), B=(0.6,0,0), C=(0.6,0.9,0) retains B and produces a 1.5 m reverse candidate, instead of the approximately 1.082 m diagonal shortcut.

This is a heuristic, not path reconstruction or clearance. Fine turns, slow motion below the minimum leg threshold, noisy poses and curvature between recorded observations can still cause geometric approximation errors. More retained points can exhaust the cache sooner. No point supplies independent obstacle/hazard coverage. The route validator is still mandatory; TRAJ-04 is mitigated only within the controlled scope. Recorded comparison and whole-project regression remain separate verification steps.
