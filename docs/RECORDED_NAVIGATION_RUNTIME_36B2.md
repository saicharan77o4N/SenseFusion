# Step 36B.2 recorded navigation mission adapter

`create_recorded_navigation_runtime(config_path, failure_intervals=...)` opens either existing Newer College mission configuration through the unified runtime. The default is `config/missions/newer_college_01.json`. The extended recording uses `config/missions/newer_college_extended_12_23.json`. Each start creates fresh acquisition, failure injection, sensor health, adaptive navigation and mission controller state. Adaptive navigation uses the existing LiDAR odometry and IMU estimator defaults, with experimental GPS alignment and IMU initialization disabled.

One source observation produces one adaptive decision and one controller advance. The enclosing runtime identity binds the mission, clock and spatial reference. The tick keeps the exact recorded epoch timestamp, the original `relative_timestamp_ns` and a separate runtime `elapsed_ns` measured from the first admitted tick. The adapter rejects nonadvancing timestamps, relative clock origin changes and health or controller timestamps that disagree with the observation. Future browser consumers need exact handling of epoch nanoseconds beyond JavaScript's safe integer range. [Runtime lifecycle](MISSION_RUNTIME_36A.md)

## Tick and assessment contracts

Each tick includes navigation position, orientation, uncertainty, mode, continuity, segment and active sources. Health observations retain their source times, reliability and recovery state. `gps_configured` distinguishes the extended recording's startup absence from the original mission's simulated GPS. The controller preserves loss-after-healthy status and return intent. Scan metadata contains identity, frame and point count. Raw point clouds stay inside the navigation pipeline.

`request_return()` and `cancel_return()` queue the corresponding controller action for the next poll or paused step. The last queued action wins before that next tick. A snapshot with `pending_return_control` means the displayed route assessment should be invalidated. Assessment is unavailable while the control is pending. A new assessment after the next tick uses that decision and its current evidence. Restart and termination discard queued controls.

The adapter runs mapping, return planning, alternative routing and validation only in `assess()`. It passes the current scan only with a compatible published LiDAR-origin pose. It validates the raw controller report and nested rescue reports against the exact live mission, clock and timestamp before wrapping them. Return candidates and route validations must also match the current decision timestamp. The adapter uses no external hazard extents or coverage claims, and recorded fire incidents stay in their own mission. A recorded starting point can supply a partial segment anchor. A complete return requires separately confirmed mission-start evidence.

The assessment contains the bounded trajectory and route snapshots plus a display sample of at most 512 hit cells and 512 ray-supported cells by default. It retains original cell counts and a truncation flag. This display limit applies after the controller evaluates the full internal ray result. The cells represent single-scan ray evidence. Independent obstacle and hazard coverage remains a separate input to route validation.

On EOF, stop, source failure or interruption, navigation releases the current scan and live decision and invalidates assessment. Acquisition attempts to close GPS, IMU and LiDAR readers even if one reader fails. An uncertain eager close remains visible to the runtime and blocks reopen.

## Recorded smoke replay

Both local recordings were replayed for 45 ticks, approximately 4.4 s of mission time. Each run removed LiDAR in `[1.2, 1.5)` s and all three inputs in `[2.0, 2.4)` s. The original mission also removed GPS in `[0.4, 0.9)` s to exercise automatic return. The extended mission requested return at tick index 8. Both applied cancellation at tick index 36. Assessments ran at startup, roughly one-second intervals, navigation state transitions and the last tick. The smoke run used cached local recordings and default estimator settings.

| Result | Original | Extended |
|---|---:|---:|
| Ticks with healthy GPS | 36 | 0 |
| Ticks labeled GPS lost after healthy operation | 9 | 0 |
| Ticks labeled GPS unavailable before healthy operation | 0 | 45 |
| LiDAR-only / IMU-only / GPS-assisted partial / unavailable ticks | 36 / 2 / 2 / 5 | 36 / 4 / 0 / 5 |
| Ticks without position | 7 | 9 |
| Assessments | 13 | 11 |
| Partial return candidates / rejected requests | 5 / 4 | 5 / 2 |
| Blocked / unknown original route assessments | 3 / 6 | 3 / 4 |
| Assessments with available ray evidence | 9 | 9 |

Both missions abstained during total localization failure and opened separate LiDAR segments during recovery. The original mission used simulated GPS position on two LiDAR-outage ticks. The extended mission supplied only orientation during its IMU-only fallback. Neither run issued a preferred route, carried a return candidate after cancellation or produced independently confirmed coverage. These smoke checks do not establish positioning accuracy or route safety.

| Processing stage, median / P95 in ms | Original | Extended |
|---|---:|---:|
| Source advance including acquisition and navigation | 32.848 / 35.534 | 34.719 / 38.597 |
| Runtime poll | 33.243 / 35.925 | 35.291 / 39.011 |
| Poll payload normalization per call | 0.171 / 0.211 | 0.176 / 0.277 |
| Separate compact tick JSON encoding | 0.056 / 0.068 | 0.059 / 0.095 |
| Source assessment | 9.537 / 85.103 | 9.100 / 108.229 |
| Runtime assessment | 11.374 / 86.964 | 11.821 / 110.644 |
| Assessment payload normalization | 1.784 / 1.957 | 1.851 / 3.065 |
| Separate compact assessment JSON encoding | 0.316 / 0.365 | 0.319 / 0.358 |

Original tick payloads were 5,894–7,234 bytes and assessments were 5,556–23,194 bytes. Extended tick payloads were 5,510–6,695 bytes and assessments were 5,510–21,323 bytes. Startup took 1.01 and 1.09 s respectively. Byte ranges use compact JSON and include the runtime envelope. The short runs support adapter integration checks. Sustained performance and dashboard cadence remain open.
