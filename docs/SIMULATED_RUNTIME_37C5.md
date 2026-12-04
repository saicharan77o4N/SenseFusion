# Step 37C.5 — Integrated simulator runtime

`src.runtime.create_simulated_runtime()` creates an idle `MissionRuntime` configured for the 50-second industrial scenario. It uses the same queued return-control subclass as recorded navigation (the subclass is mode-independent despite its historical name). `PlaybackController` is reused unchanged. Start/restart builds a new environment, sampler, perception/navigation adapters and mission controller; only the mission definition persists, and the runtime supplies a new clock identity.

```python
from src.runtime import create_simulated_runtime, PlaybackController
player = PlaybackController(create_simulated_runtime(), speed=1)
player.start(paused=True)
player.step()  # time zero
report = player.assess(force=True)
player.resume()
# Cooperatively poll and honor wait_ns; stop in a finally block.
player.stop()
```

The sampler generates every exact due timestamp, including intervening IMU samples. The source emits one decision at each LiDAR due time, even during LiDAR failure. It rejects incompatible perception cadence, nonadvancing polls and a poll budget overrun; no skipped timestamps or synthetic timestamp adjustment. A queued return request or cancellation is applied at the next emitted decision. Playback blocks controls while an unpublished tick is staged. Assessment uses the exact current decision, checks raw report, rescue snapshot, priority, route and ray-space identity/time, and cannot publish preferred clearance without independent coverage. No coverage is supplied in this source.

Tick telemetry contains eight delivery records, navigation state, perception components, fusion and reconstruction, and event records. No raw arrays, truth map, future trajectory or hidden target positions enter the payload. Current-only assessment adds incident history, priority, trajectory, map and route impacts. Display ray cells are limited to 512 per kind by default; truncation/counts are explicit, and the display subset is never used to validate routes. The existing JSON byte limits still apply. Use `browser_payload` for exact nanosecond string transport. The simulator exposes no live failure-injection control yet; scenario configuration contains deterministic failure intervals. Step 41 will handle live controls.

## Verification

The user verified the Step 37C.4 baseline: 617 tests passed, 6/6 full simulation checks, 501 decisions and 5,001 polls in 5.10 s; 30 localized person event occurrences and zero unsupported clearances. Step 37C.5 added 13 tests. Extracted-source tests with import stubs for unavailable Open3D and Ultralytics and controlled odometry passed 104 selected tests (13 new). The full unpaced controlled runtime replay passed 9/9 checks, 501 decisions, 5,001 polls, 51 assessments, 20/20 complete-outage abstentions and zero preferred candidates. Runtime replay took 11.17 s (~4.47×) with controlled odometry; poll median/P95 19.37/25.40 ms, assessment 9.48/15.63 ms. Maximum browser tick and assessment sizes were 200,576 and 250,975 bytes. These local metrics are not actual ICP or dashboard throughput. Run on project hardware:

```cmd
python -m unittest discover -s tests -p test_simulated_runtime.py -v
python scripts\evaluate_simulated_runtime.py
python -m unittest discover -s tests -q
python -m pip check
```

Expected full suite: 630 tests. Actual Open3D evaluation remains pending. Scenario coverage, target geometry, GPS alignment, IMU translation initialization and independent route coverage remain open. Full payloads should be projected into smaller dashboard telemetry during Step 42, not transmitted at every frame.
