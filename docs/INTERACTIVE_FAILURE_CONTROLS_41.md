# Step 41 interactive failure controls and incidents

## Supported mission sources

| Mission | Operator-controlled modalities | Input provenance |
| --- | --- | --- |
| Industrial disaster demo | RGB, thermal, microphone, gas, temperature, GPS, LiDAR, IMU | Synthetic sensor proxies and simulated navigation measurements |
| Recorded fire perception | RGB, thermal, microphone, gas, temperature | Recorded cameras with simulated auxiliary inputs |
| Original recorded navigation | GPS, LiDAR, IMU | Recorded LiDAR and IMU with reference-derived simulated GPS |
| Extended recorded navigation | LiDAR, IMU | Recorded LiDAR and IMU |

The remaining modalities display **Unsupported** because the mission source lacks those inputs. Operator dropout controls act on the local processing pipeline. Fire's **Native raw preview** plays the source footage independently. **Synchronized evidence · detections** reflects the published camera evidence.

## API and playback

Use the existing same-origin `POST /api/command` endpoint. This example requests simultaneous RGB and thermal dropout.

```json
{
  "action": "sensor_override",
  "command_id": "fault-example-1",
  "mission_id": "<runtime.mission.mission_id>",
  "clock_id": "<runtime.mission.clock_id>",
  "expected_revision": 0,
  "operation": "disable",
  "sensors": ["rgb", "thermal"]
}
```

- `disable` and `restore` accept a nonempty list of unique supported modality IDs. `disable_all` and `restore_all` derive their entire target set from the active source. The command validates every target before changing policy.
- Read `playback.sensor_controls` in `GET /api/status` or the existing playback replies. It carries `supported`, `requested`, `effective`, `scheduled`, `revision` and `history_version`. `scheduled` lists configured modes at the published decision. It can be active alongside a manual override.
- The expected revision comes from the same mission and clock. A stale mission, clock or revision yields HTTP 409. Malformed requests and unsupported modalities yield HTTP 400. A valid accepted request increments the revision once. Repeating the same target state with a new ID produces a `no_change` receipt and preserves measurement state.
- Retry the same command ID with its original parameters and revision to retrieve its receipt while retained. IDs accept 1–64 ASCII letters, digits, hyphens or underscores. Conflicting reuse returns HTTP 409. A forgotten command's original revision is stale. `GET /api/sensor-actions` returns the mission and newest 32 receipts. Status polling carries the history version and omits the receipt list. The mutation response includes `playback.sensor_action`.
- Receipts report `pending`, `applied`, `superseded`, `no_change` or `not_applied`. For overlapping requests, `superseded_sensors` identifies replaced parts of a command. Acceptance time refers to the published decision visible to the owner when it accepted the command. Application time refers to the first published decision that consumed the request. The browser uses decimal strings for absolute and mission-relative nanoseconds. Before the first decision, acceptance timestamps are null.
- The HTTP owner serializes acceptance with all other runtime operations. While paused, commands leave the time, decision count, evidence and assessment revision intact. A forced assessment still assesses the current published decision when the existing assessment guards permit it. Single step publishes the next decision. An already staged decision keeps its original policy and may publish first.
- While playing, the next unacquired decision consumes the requested policy. A paced simulator waits before acquisition using its exact LiDAR schedule. Fire can buffer a raw input to discover tied timestamps and can separately hold a fully acquired decision for pacing. Optimized polling can finish its in-flight batch before accepting another owner operation and stops a subsequent batch at the control transition.
- Restart creates a fresh mission clock, command revision, source and history. Stop, EOF and runtime failure mark outstanding receipts as `not_applied`.

## Measurement and recovery behavior

Operator dropouts withhold measurements upstream. Scheduled faults retain their configured intervals and precedence. An operator dropout masks scheduled effects until cleared. Clearing it leaves any active scheduled fault in effect.

The simulator advances the same delivery schedule during an outage, with explicit missing updates to invalidate held samples. Restoration waits for the next scheduled measurement. Fire applies its normal detector, health and recovery pipeline to inputs filtered by the existing injector. Audio inference waits for a window whose start is at or after restoration, including optional longer context readers. Held camera frames and numeric readings from before the restoration boundary are withheld. Recorded navigation suppresses scans, GPS selections and IMU intervals before navigation health. GPS restoration requires a new post-boundary fix.

Freshness, distinct samples, signal quality and the configured hold times continue to govern recovery. A restored stream can remain unavailable or recovering. A newly established navigation frame and segment can differ from the pre-outage estimate. Route assessment still follows the existing position, uncertainty and spatial evidence gates. The dashboard sources publish recovery records. The standalone prediction recalibrator is exercised independently by `scripts\evaluate_recovery.py`.

## Incident presentation

The filtered feed displays up to 24 existing priority rows. Filters combine by type, severity, lifecycle and information kind. The **Historical** filter includes earlier assessments, stale or resolved tracks, and entries supported entirely by cached evidence. Their original observed, inferred or unknown classification remains visible. Current assessment labels require a matching published mission, clock, timestamp and assessment revision.

The feed sorts unresolved entries by descending existing priority and breaks ties by incident ID. Resolved entries follow. Similar unlocalized fire, smoke and acoustic reports can appear in an expandable group. Group totals count report entries. Localized entries retain their frame and uncertainty and stay individually inspectable. Expanding a group exposes each incident ID, latest event, evidence IDs, timestamps, provenance and priority factors. Filters and groups have no effect on the tracker, spatial overlays or return assessment.

## Evaluation results

The loopback evaluator exercised the production dashboard service, including real simulation deliveries and optimized recorded fire playback. The 74 measured phase snapshots include exact receipt times, per-sensor availability and reliability, recovery states, evidence counts, inference and reconstruction methods, uncertainty, position, return intent, route assessment and HTTP timings. Every snapshot passed the suppressed-evidence checks. [Step 41 machine-readable results](INTERACTIVE_FAILURE_41_RESULTS.json)

| Scenario | Verified outcome |
| --- | --- |
| Each of the eight simulated modalities | Each fault was accepted at 0.600 s and effective at 0.700 s. Each restore was accepted at 0.700 s and applied at 0.800 s. The backend recorded distinct validated recovery times from 1.000 s to 3.000 s. |
| RGB and thermal | Both deliveries stopped together. The first failed decision had zero observed or inferred rescue events and ten unknown conditions. RGB and thermal validated at 1.300 s and 1.400 s. |
| Gas and temperature | Both deliveries stopped together. All four numeric estimates abstained at the first failed decision. The two observed rescue events came from other sensors. Both numeric streams validated at 3.000 s. |
| GPS, then LiDAR and IMU | GPS dropout activated return intent at 0.700 s. At 0.800 s position was unavailable and the return candidate was rejected for that reason. Recovery established LiDAR segment 1 and the route assessment remained unknown. |
| All eight sensors | The outage at 0.700 s yielded no position, zero observed or inferred rescue events and ten unknown conditions. Restoring delivery at 0.800 s began recovery. All eight streams reached their recovery gates by 3.000 s. The post-outage LiDAR estimate used segment 1. |
| Scheduled RGB overlap | The scheduled blackout started at 3.000 s. Manual dropout joined it at 3.100 s. Clearing the override at 3.200 s left the blackout active. RGB validated recovery at 5.400 s. |
| Repeated cycles | Three microphone dropout and restore cycles published distinct decisions. Repeated disable commands returned `no_change`. |
| Paused and optimized playback | Queuing a command while paused preserved the exact decision and let its assessment proceed. Recorded fire normally published one to three decisions per observed batch. The transition poll published exactly one decision, with all five requested inputs withheld. |
| Restart | Restart during an active bulk outage created a new clock, zero revision and empty receipts. A request for the previous clock returned HTTP 409. |
| Concurrent clients and a retry | Two commands submitted at the same revision returned HTTP 200 and 409. Retrying the accepted ID after application returned its original receipt with the application timestamp. |

Thermal-only loss supported an inferred thermal-hazard cue using `rgb_fire_to_thermal`. Early simultaneous gas and temperature loss supplied insufficient evidence for numeric reconstruction. Return candidates remained subject to independent validation. The existing Step 40 paused-assessment regression at 36.300 s also passed, including its position-uncertainty rejection and sensor-local scan behavior.

### Step 40 comparison

A fresh export of `cbdca69` and the working tree each produced 501 dense-profile decisions with the configured schedules and zero operator overrides. The evaluator asserts that it loaded the correct checkout, compares compact sensor, navigation and fusion data and the spatial assessment, and omits run-specific clock IDs. Non-numeric fields and integer timestamps matched exactly. The maximum absolute floating-point difference was 4.80 × 10⁻¹⁴, within the 10⁻⁹ comparison tolerance.

| Loopback HTTP measure | Step 40 | Step 41 |
| --- | ---: | ---: |
| Median compact poll body | 15,806 B | 15,982 B |
| P95 compact assessment body | 67,220 B | 75,729 B |
| Median poll latency | 66.76 ms | 71.79 ms |
| P95 poll latency | 89.78 ms | 100.37 ms |
| Unpaced playback wall time with due assessments | 39.82 s | 42.71 s |

Compact polls added 176 bytes at the median, about 1.1%. Incident IDs and priority detail account for assessment growth. These are single, sequential loopback runs under workstation load. Sustained throughput and rendering measurements remain Step 42 work.

## Verification scope

All 696 Python tests and 34 frontend tests passed, along with TypeScript validation, the production build, pip check and Git whitespace checks. The Step 40 spatial HTTP smoke passed on both recorded navigation sources and the industrial demo. The synthetic runtime regression passed all nine checks, including abstention at all 20 scheduled complete-navigation-outage decisions. The standalone recovery evaluation verified distinct-sample gating and matched prediction comparisons after recovery.

Edge verification exercised the React demo through a paused RGB fault request at 0.000 s, application at 0.100 s, and restored delivery entering recovery at 0.200 s. It exercised bulk confirmation, eight effective fault badges, bulk restoration, and action history through 0.400 s. The current-tick assessment and map rendered. The observed-evidence filter narrowed the incident feed from 13 entries to three. The individual acoustic-fire entry exposed its incident, event, evidence and measurement IDs and priority factors. Group membership and priority ordering were verified in automated tests.

### Implementation files

| Area | Files |
| --- | --- |
| Runtime and inputs | `src/runtime/{sensor_controls,mission_runtime,playback,simulated_source,fire_source,navigation_source}.py`, `src/simulation/sensors.py`, `src/acquisition/failure_injection.py`, `src/perception/perception_pipeline.py`, `src/navigation/{failure,health}.py` |
| Dashboard server | `dashboard/{service,server,visualization}.py` |
| React dashboard | `dashboard/frontend/src/{App,FaultPanel,IntelligencePanels}.tsx`, `dashboard/frontend/src/{api,playback,incidents}.ts`, `dashboard/frontend/src/styles.css` |
| Tests and evaluation | `tests/{test_interactive_failures,test_recorded_fire_source}.py`, `dashboard/frontend/tests/{incidents,playback}.test.ts`, `scripts/evaluate_interactive_failures_41.py`, `docs/INTERACTIVE_FAILURE_41_RESULTS.json` |
| Documentation | `AGENTS.md`, `docs/{ARCHITECTURE,PROGRESS,ISSUE_REGISTER,SETUP,SPATIAL_INTELLIGENCE_40,INTERACTIVE_FAILURE_CONTROLS_41}.md` |

## Independent verification

Run from Windows CMD at the repository root.

```cmd
.conda-env\python.exe -B -m unittest discover -s tests -q
.conda-env\python.exe -m pip check
npm.cmd --prefix dashboard\frontend test
npm.cmd --prefix dashboard\frontend run build
.conda-env\python.exe -B scripts\evaluate_interactive_failures_41.py
.conda-env\python.exe -B scripts\evaluate_spatial_dashboard_40.py --paused-assessment
.conda-env\python.exe -B scripts\evaluate_spatial_dashboard_40.py
.conda-env\python.exe -B scripts\evaluate_simulated_runtime.py
.conda-env\python.exe -B scripts\evaluate_recovery.py
git --no-pager diff --check
git status --short
.conda-env\python.exe -B -m dashboard.server --port 8765 --optimized-playback
```

Open [the local dashboard](http://127.0.0.1:8765/) after launching the server. The optional FireWatch CUDA launcher and classic console are documented in [setup](SETUP.md).

1. Start the industrial demo, pause it and record elapsed time and decision count. Inject an RGB fault and inspect its pending state. Assess the current tick and check that time and count hold. Single step and inspect RGB health and the applied receipt.
2. Apply a thermal fault alongside RGB. Review fusion and incident reports. Restore both, step or resume, and watch the backend's freshness and recovery states. Try the bulk confirmation and cancel path before confirming a bulk outage.
3. During the configured RGB blackout at 3–5 s, inject and clear an independent RGB override. Verify that the scheduled blackout remains after clearing the override.
4. Read the action history. Restart and verify the new clock and empty history. On the extended navigation replay, verify that GPS is disabled in the panel.
5. Filter incidents by each field and expand a grouped entry to inspect its raw ID and evidence. Toggle grouping and check that localized entries, the map and the assessment remain available.

The remaining Step 40 manual navigation checks stay assigned to Step 44. They cover complete navigation outage, recovery and segment transitions, and visualization of both recorded navigation missions. Sustained performance and the 910.44 kB lazy 3D bundle warning remain Step 42 work.
