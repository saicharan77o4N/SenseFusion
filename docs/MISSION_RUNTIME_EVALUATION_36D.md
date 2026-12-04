# Step 36D unified mission runtime evaluation

The evaluation drives each recorded source through `MissionRuntime` and `PlaybackController` to EOF. Each complete replay runs unpaced to measure available throughput. Separate short control probes on both navigation sources use an injected clock so that candidate ticks remain staged while controls operate.

## Reproduction

Run each command in a fresh process for isolated peak working-set counters. The evaluation reuses the Step 35 latency summaries and the existing Windows process-memory sampler.

```powershell
.\.conda-env\python.exe -B scripts/evaluate_mission_runtime.py fire_scene_01 --output outputs/runtime_fire_scene_01_36d.json
.\.conda-env\python.exe -B scripts/evaluate_mission_runtime.py newer_college_01 --output outputs/runtime_newer_college_01_36d.json
.\.conda-env\python.exe -B scripts/evaluate_mission_runtime.py newer_college_extended_12_23 --output outputs/runtime_newer_college_extended_12_23_36d.json
```

The evaluator hashes the ordered eligible upstream and published observation identities independently. Fire identities include original decision seconds and individual frame IDs, times and revisions. Navigation identities include recorded epoch nanoseconds and source-relative nanoseconds. The browser serialization check parses the decimal string back to the exact published epoch on every tick. The digest comparison covers adapter transport from the upstream replay pipeline. It is not a verification of sensor capture synchronization or source detector accuracy.

The navigation controls cover pause and resume with a staged tick, single-step, speed changes, assessment and return-command guards while staged, stopping with an unpublished observation, restart with a fresh clock and first navigation state, and rejection of a genuine stale report after restart. The complete replays inject total outage over `[2, 2.5)` seconds and LiDAR loss over `[3, 3.3)` seconds. The original also injects GPS loss over `[1, 1.4)` seconds. The extended mission starts without GPS and requests return manually. Both cancel on tick index 50.

## Outcomes and limits

Each navigation replay abstained on five total-outage ticks. The original mission reported nine ticks of GPS loss after healthy operation. The extended mission retained its startup-absence designation throughout. No assessment preferred a recorded return candidate or claimed provisional clearance. Return assessment was absent after the cancellation took effect. Published assessments matched the live mission, clock and timestamp, and immediate repeated requests produced no duplicate report.

All **5,773 eligible observations** were published in order, including 5,564 fire, 100 original navigation and 109 extended navigation decisions. The ordered digests matched in each run. Four negative fire pre-roll observations stayed upstream. Fire published no localized incidents or component errors. A short follow-up on each navigation source verified that both the original route and its validation impact disappear after cancellation, including when an assessment is attempted before the cancellation tick.

EOF cleared live data and closed each runtime without reported cleanup uncertainty. The evaluation checks reported tracker limits, history bounds and display-cell budgets. The memory samples cover the whole process, including dependencies and the short control probes. They do not isolate GPU memory or establish a long-duration memory ceiling. Recorded positioning accuracy and independent scene coverage remain unverified.

## Measured runtime cost

| Measure | Fire | Original navigation | Extended navigation |
|---|---:|---:|---:|
| Startup + replay wall time (s) | 444.83 | 8.51 | 9.20 |
| Replay wall time excluding startup (s) | 435.45 | 7.13 | 8.00 |
| Achieved unpaced speed | 0.428× | 1.402× | 1.358× |
| Poll median / P95 (ms) | 41.58 / 326.47 | 69.69 / 86.74 | 72.06 / 93.33 |
| Assessments / total assessment time (s) | 186 / 8.625 | 10 / 0.409 | 12 / 0.398 |
| Assessment median / P95 (ms) | 38.58 / 91.70 | 20.64 / 147.93 | 22.34 / 105.69 |
| Browser tick payload range (bytes) | 43,148–170,032 | 6,268–7,535 | 5,793–6,992 |
| Browser assessment payload range (bytes) | 12,963–943,952 | 5,344–26,095 | 10,502–23,897 |
| Peak process working set (MiB) | 2,078.8 | 104.8 | 105.3 |

Replay wall time includes polls, assessment, browser encoding and measurement work. Poll and assessment timings measure their respective controller calls. Achieved speed uses elapsed source time divided by wall time between the first and last publications. The replay processes started concurrently, so early measurements can include host contention. Each process's working-set peak is measured separately.

The fire tracker retained at most 27 incidents in sampled reports. Each navigation assessment stayed within 512 display cells per kind and sampled at most 11 trajectory waypoints. The fire process's working set was about 2,061 MiB near the final tick and fell to 1,758 MiB at EOF. This is compatible with bounded report history for the tested replay. Allocator retention, longer missions and repeated model reloads still warrant measurement.

No blocking correctness defect surfaced in the recorded scenarios. The runtime is ready for Step 37 simulator integration. Step 42 should profile fire inference and JSON work separately, reduce assessment payload and tail latency, and repeat startup and memory measurements under sustained load. [Machine-readable aggregate results](MISSION_RUNTIME_EVALUATION_36D_RESULTS.json) · [Issue register](ISSUE_REGISTER.md)
