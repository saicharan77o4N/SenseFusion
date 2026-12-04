# Progress and roadmap

## Six-day roadmap

| Day | Planned focus | Status |
|---|---|---|
| 1 | Infrastructure and sensor acquisition | Acquisition foundation implemented |
| 2 | Acquisition completion and AI perception | Acquisition, RGB detection and uncertainty-aware thermal display analysis implemented; fusion and validation remain planned |
| 3 | Sensor health, adaptive fusion, failure injection and uncertainty | Health, provisional reliability, controlled injection and prototype fusion implemented; uncertainty validation remains planned |
| 4 | Navigation, mapping and rescue intelligence | Planned; recorded navigation acquisition exists |
| 5 | Dashboard and system integration | Planned |
| 6 | Evaluation, testing and presentation | Planned; acquisition unit tests exist |

## Acquisition milestones through Step 14

The following step grouping reconstructs the work sequence from the available history; it is not a claim that commit messages contained these step numbers. Counts are recorded verification results at the relevant stage, not counts permanently attached to commits.

| Step | Milestone | Commit / verification |
|---|---|---|
| 1 | Video acquisition | `bec660c`; 3 tests reported |
| 2 | Timestamp-based video replay | `5204362`; 8 tests reported |
| 3 | Initial temporal offset estimation | Included in `5204362`; 12 tests reported |
| 4 | Multi-window, multi-feature synchronization | Included in `5204362`; 16 tests reported |
| 5 | Acquisition pipeline and synchronization cache | `51bb4be`; 21 tests reported |
| 6 | Interactive acquisition preview | `06ff3b9`; 26 tests reported |
| 7 | Simulated gas and temperature datasets | `2d014d8`; 30 tests reported |
| 8 | Numeric sensor and environment integration | `e4eb6bb`; 36 tests reported |
| 9 | ESC-50 sample collection | Local ignored dataset; source manifest pins its revision; no dataset commit identified |
| 10 | Simulated mission audio | `dab0a01`; 40 tests reported |
| 11 | Streaming audio and mission pipeline | `b3c16e4`; 48 tests reported |
| 12 | Newer College selective data preparation | `3c3e6e3`; 100 scans validated |
| 13 | Independent LiDAR–IMU acquisition | `1d15cf6`; 57 tests reported |
| 14 | Simulated GPS and mission configuration | `247a1c8`, `6f10044`; 63 then 68 tests reported |

The initial repository and environment were established in `b0d54dd`; `a3c7db0` added a PowerShell cache ignore. The actual historical commit log is authoritative if this grouping is later reconciled with project records.

## Phase 2: initial RGB detection

YOLO11n RGB person detection, offline mocked tests and a CUDA smoke test are implemented in the current working tree; commit pending. The acquisition code remains independent of inference. Detection is not survivor identification and an empty detection set is not evidence that nobody is present.

Step 17 fire/smoke review: a pinned dual-class FireWatch ONNX model is integrated experimentally through OpenCV CPU inference after comparing two dual-class ONNX exports. Small visible flames were missed in the sampled frames; independent labeled validation remains open. See [candidate review](FIRE_SMOKE_REVIEW.md). No third-party PyTorch checkpoint was loaded.

Step 18 adds thermal quality diagnostics and optional caller-supplied palette segmentation. The supplied video has no verified palette mapping, so default processing withholds hotspot candidates. This is not a validated thermal fire detector.

Step 18 radiometric extension: the independent 24-pair FLAME 3 sample is read losslessly as float32 and processed with explicit measurement-quality masks. Exploratory 60, 80, 100 and 150 °C thresholds each produced regions in 12/12 Fire-labeled images and 0/12 No Fire images; this is a small image-level comparison, not pixel-level accuracy or generalization. All 83 tests and `pip check` passed in the project environment. Unknown no-data and saturation conventions, capture timing and scene-level labels remain open.

Step 19 adds independent explainable demonstration rules and causal trends for simulated environmental measurements. The 186-row evaluation remains separate from real video conditions and is not an occupational exposure or safety assessment. All 89 tests and `pip check` passed in the project environment. Occupational reference types and demo rules are documented in [ENVIRONMENT_PERCEPTION.md](ENVIRONMENT_PERCEPTION.md).

Step 20 adds YAMNet acoustic classification using the official 521-class TFLite artifact and LiteRT CPU. An exploratory 18-clip and simulated-mix evaluation found multiple missed classes and interference; it does not establish rescue-domain performance. All 92 tests and `pip check` passed in the project environment. No audio inference reads the synthetic event annotations.

Step 20 follow-up adds a separate experimental 527-class AST backend and a simulated demo audio track. AST and YAMNet show complementary but inconsistent results on a small, partly related sample. Real calls-for-help, actual explosions and structural failures were not independently evaluated; broader frontend validation, licensing of mixed audio and real-world performance remain open. See [AST_AUDIO_REVIEW.md](AST_AUDIO_REVIEW.md).

Step 20 integration adds class-specific, independently routed YAMNet and AST evidence with causal five-second AST context, a configurable 1 Hz rate, and provisional overlap/gap event IDs. The AST frontend has limited numerical agreement with the official TorchAudio Kaldi reference after waveform centering; the common empty mel filter remains present. Both simulated recordings were evaluated; detection gaps and false speech remain. All 98 tests and `pip check` passed. This is an experimental demonstration, not verified rescue perception.

## Step 15 acquisition checkpoint

Documentation, dependency inventory, the relocated ESC-50 preparation script and Open3D ignore rules were committed in `8755fd6`. The historical issue register was merged with provisional findings; status evidence is recorded in [ISSUE_REGISTER.md](ISSUE_REGISTER.md). The existing 68-test suite and `pip check` passed at that checkpoint. Clean-environment reproduction and the remaining engineering issues are still open. Acquisition is implemented for two independent experiments.
# Step 20 targeted speech follow-up

## Step 21 streaming perception

## Day 3, Step 22: sensor health monitoring

Step 25 adds an optional explainable fusion wrapper with fixed modality denominators, bounded causal caching, content-revision and stream-transition invalidation, conservative image usability gates and separate gas metrics. In a 5,000-observation repeated synthetic benchmark, fusion-only median/p95 was 0.1594/0.3200 ms healthy, 0.1398/0.2990 ms black RGB and 0.1118/0.2508 ms missing RGB. All 167 tests and `pip check` passed. Scores are provisional support, not probabilities. Synthetic tests are not comparative validation; cross-modal reconstruction, sustained recovery and broader evaluation remain scheduled for Steps 26–28.

The focused Step 25 correction retains individual boxes, deduplicates repeated physical measurements, validates inference input provenance, separates current environmental values from historical values, and caches successful executions independently with age-decayed coverage. All 176 tests and `pip check` passed. The 5,000-observation fusion-only benchmark measured 0.2004/0.4226 ms median/p95 healthy, 0.1876/0.4210 ms black and 0.1255/0.3339 ms missing. These are synthetic repeated-observation timings, not end-to-end performance.

Step 26 fixes execution-cache admission for unusable sensors, including individual gas metrics, and adds separate observed/inferred/unknown cross-modal and numerical reports. Persistence outperformed two-point trend on combined synthetic holdouts for each of the four metrics and is the provisional default. A 5,000-call inference-only benchmark measured 0.0541 ms median / 0.0946 ms p95. All 190 tests and `pip check` passed. See [MISSING_SENSOR_EVALUATION.md](MISSING_SENSOR_EVALUATION.md); sustained recovery and independent validation remain future work.

The Step 26 correctness follow-up bounds history age and inter-sample gaps, uses metric-specific uncertainty, distinguishes direct sensor/decision states, rejects inferred evidence before deduplication, and preserves conflict warnings. All 202 tests and `pip check` passed. Regularly sampled synthetic holdout errors were unchanged; inference-only median/p95 was 0.0591/0.0791 ms. Detector revision behavior was checked with mocked backends; real-model and all-transition coverage remains open under DET-REV-01.

Step 27 adds optional sustained recovery and causal prediction comparison wrappers. The synthetic simultaneous outage reached restored at 6 seconds for RGB, thermal, gas and temperature and 7 seconds for audio; three delayed CO comparisons each had +2 ppm error. Recovery/recalibration-only median/p95 were 0.0543/0.0992 ms and 0.0361/0.0657 ms respectively over 1,000 repeated reports. All 221 tests and `pip check` passed. The numbers are illustrative; exact-time matching, recovery factors and uncertainty adjustments remain provisional. See [RECOVERY_EVALUATION.md](RECOVERY_EVALUATION.md).

Step 28 runs one actual-model FLAME 2 mission pass through fixed, adaptive and complete fusion arms. The complete arm had lower direct coverage in this replay, with no gate-invalid eligible contributions in any arm; 0 of 657 predictions found a compatible later calibration observation. A separate limited schedule experiment improved throughput at fewer inferences but did not evaluate missed events. The selected simulated environmental holdouts favored trend on aggregate and persistence on stable windows. All 228 tests and `pip check` passed. See [STEP28_COMPARISON.md](STEP28_COMPARISON.md); independent accuracy validation and DET-REV-01 remain open.

Step 29 adds optional nanosecond-based GPS, LiDAR and IMU health, reliability, recovery and controlled playback failures. Eight 100-scan Newer College replays observed all scheduled warnings, including simultaneous failures, and zero unexpected clean-run warnings. The clean LiDAR scan median was 28,940.5 finite nonzero XYZ points; all 99 non-initial IMU batches had ten samples. After the focused correction, clean monitoring latency was 6.20 ms median / 8.45 ms p95. GPS is simulated and thresholds and sensor frames remain unverified. See [NAVIGATION_HEALTH_EVALUATION.md](NAVIGATION_HEALTH_EVALUATION.md).

Step 30 adds optional LiDAR-only ICP odometry with independent local segments after interruptions. In the 100-scan replay, 99 adjacent clean registrations were accepted; disconnection and reduced-density experiments each produced two unaligned segments. A focused correction rejected all 20 ambiguous frozen-content observations in a separate replay. All 257 unit tests and `pip check` passed. Reference-to-LiDAR calibration remains unverified, so no reference drift is claimed. See [LIDAR_ODOMETRY_EVALUATION.md](LIDAR_ODOMETRY_EVALUATION.md).

Step 31 adds optional short-horizon IMU orientation integration and explicit-assumption translation integration, with causal LiDAR anchors and calibrated-frame utilities. In a controlled two-second LiDAR outage, five orientation-only predictions were available before the 0.5-second horizon expired; translation abstained. LiDAR and reference trajectories are reported separately because frame alignment remains unverified. All 270 tests and `pip check` passed. See [IMU_MOTION_EVALUATION.md](IMU_MOTION_EVALUATION.md).

Step 32B.5 completes focused adaptive-navigation integration validation using the actual IMU estimator and controlled accepted LiDAR results. It covers held-sample anchoring when the latest IMU sample precedes a LiDAR decision, compatible reanchoring of initialized translation without double integration, rotating nonzero-lever-arm LiDAR-origin state, continuous IMU translation fallback with uncertainty growth, and correct withholding across new independent segments, missing IMU input and horizon expiry. A regression now prevents an old `lidar_segment_*` translation from being published after a new unaligned local segment is initialized. All 303 tests and `pip check` passed; `git diff --check` passed. GPS–LiDAR alignment, IMU-assisted ICP and moving-state initialization remain unimplemented by design.

Step 32C adds opt-in GPS–LiDAR rigid alignment and bounded position correction, with exact causal timestamp matches, explicit co-located-origin confirmation, distinct observations, motion geometry and residual gates. Synthetic tests cover alignment, rejection and segment reset. The alternative IMU selection requires the current continuous LiDAR segment to match its prior anchor, and registration residual uncertainty has distinct position and angular coefficients. The first mission's simulated GPS uses an unverified RS_C1 origin, and the extended mission has no GPS input.

Step 32C.2 evaluates both existing missions and a controlled synthetic trajectory. Neither recorded replay produced alignment: the first has an unverified GPS/LiDAR origin relation and the second has no GPS. Synthetic alignment was available for 135/160 decisions; LiDAR-only and corrected position RMSE were 0.4620 m and 0.3570 m, respectively. During 40 GPS-outage decisions the correction remained fixed and position continuity was reported; restoration's correction step was 0.05 m. See [GPS_LIDAR_ALIGNMENT_EVALUATION.md](GPS_LIDAR_ALIGNMENT_EVALUATION.md) for transformation error, latency and limitations. This does not establish recorded or operational accuracy.

Step 32D.1 adds opt-in gyro rotation initialization for ICP, with exact scan-interval targeting, causal sample-gap and health gates, LiDAR-frame rotation conversion, identity fallback and explicit registration attribution. Translation is not inferred from IMU. Synthetic tests exercise the convention, noncommuting rotations, asynchronous samples and a known point-cloud transformation. See [IMU_ASSISTED_ICP_32D.md](IMU_ASSISTED_ICP_32D.md).

Step 32D.2 compares identity and IMU initializations at 0.30 and 0.15 m on both recorded missions. Both accepted 99 and 108 registrations respectively. Extended conditional translation errors decreased with IMU initialization, while conditional rotation errors increased; original-mission results were mixed. Injected unavailable IMU and removed samples fell back to identity on all affected batches. A synthetic noisy/bias comparison and trajectory plots are included in [IMU_ICP_COMPARISON.md](IMU_ICP_COMPARISON.md). The reference-frame assumptions remain unresolved and identity remains the default.

Step 32E.1 adds a separate opt-in moving-state LiDAR/IMU least-squares initializer. Synthetic multiaxis motion recovers velocity, gravity and gyro/accelerometer biases; static and single-axis motion are rejected by excitation or rank gates. Invalid measurements, interruptions and segment changes are rejected or reset. Its provisional assumptions and synthetic limitations are in [MOVING_IMU_INITIALIZATION_32E.md](MOVING_IMU_INITIALIZATION_32E.md).

Step 32E.2 evaluated both recorded missions with default, fine and IMU-assisted ICP. No recorded candidate was accepted: excitation was insufficient except for eight extended IMU-assisted windows that failed the gyro residual gate. A noisy and LiDAR-jittered synthetic sequence accepted 11/30 candidates; an independently withheld 0.5-second prediction from a fixed anchor gave 0.00195 m IMU versus 0.01772 m constant-velocity RMSE. See [MOVING_IMU_INITIALIZATION_EVALUATION.md](MOVING_IMU_INITIALIZATION_EVALUATION.md). The recorded zero-acceptance result does not provide a recorded prediction comparison; the experimental initializer remains opt-in.

Step 32F compares GPS-only, LiDAR-only and adaptive navigation on both recorded missions under clean, individual and simultaneous outages and restoration, plus a controlled synthetic transition sequence. In the recorded LiDAR outage, adaptive retained GPS position for all 20 original-mission decisions and provided five orientations; the GPS-free extended mission provided four orientations and no position. A same-segment GPS correction is now retained during IMU fallback, with current GPS updates distinguished from retained provenance. The synthetic run exercised five bounded translation predictions and total-failure abstention. All 327 tests, calibration verification, `pip check` and `git diff --check` passed. See [ADAPTIVE_NAVIGATION_COMPARISON.md](ADAPTIVE_NAVIGATION_COMPARISON.md); recorded frames, origin and operational accuracy remain unverified.

Step 32 is complete for the prototype scope, including the final alignment-invalidation correction: discarding a nonzero GPS correction now explicitly breaks output position continuity, while an ordinary GPS outage retains a valid correction. All 329 tests, `pip check` and `git diff --check` passed at that correction. Simulated GPS and unverified real GPS–LiDAR alignment, and unsupported recorded IMU translation initialization, remain P1 limitations to revisit in Step 35 or Day 6 final product validation, or earlier if they directly block implementation. Existing validation safeguards and experimental opt-in defaults remain in force.

The Step 31 initialization extension adds an opt-in causal stationary and lever-arm-corrected velocity gate. None of 92 recorded candidate windows passed; translation remains unavailable on that recording. A known-bias synthetic demonstration exercises bounded translation against withheld synthetic LiDAR positions and a constant-velocity baseline. The official camera-to-Ouster calibration chain remains incomplete. All 281 tests and `pip check` passed. See [IMU_INITIALIZATION_EVALUATION.md](IMU_INITIALIZATION_EVALUATION.md).

The provisional reference audit derives the requested nominal base-to-LiDAR transform and reports two reference-axis hypotheses on 100 exact timestamps. It identifies an unresolved direction mismatch between nominal Xacro and the existing IMU YAML loader; inference is unchanged and the issue is tracked as IMU-MOTION-05. A longer interval was screened from already local IMU metadata, with no additional recordings downloaded. All 285 tests and `pip check` passed. See [PROVISIONAL_REFERENCE_EVALUATION.md](PROVISIONAL_REFERENCE_EVALUATION.md).

The original measured 2020 camera–Ouster IMU Kalibr text and camchain were recovered from Oxford's pinned dataset and checked against their Git hashes, inverse transform and stereo composition. The calibration-session clock shift is documented separately from per-recording time correction. Reference evaluation remains provisional pending frame and timing resolution; see [CAMERA_IMU_CALIBRATION_RECOVERY.md](CAMERA_IMU_CALIBRATION_RECOVERY.md).

The IMU–LiDAR point-map reversal is corrected and both recorded and synthetic IMU experiments rerun. A measured camera–IMU–LiDAR reference-chain evaluation has been added; scan frame identity and reference export semantics remain open. See [EXTRINSIC_CORRECTION_EVALUATION.md](EXTRINSIC_CORRECTION_EVALUATION.md).

An original-PCD beam-geometry audit strongly supports the `os1_lidar` frame for three scans but does not establish original exporter or header provenance. A full-IMU screen found no passing one-second initialization windows. Exact ZIP member ranges for a potentially informative 12–23 s follow-up are indexed without requesting scan members; the interval still fails the gyro gate. See [NAVIGATION_DATASET_SUITABILITY.md](NAVIGATION_DATASET_SUITABILITY.md).

The 109 indexed 12–23 s scans were subsequently downloaded through verified bounded member ranges into a separate mission. Both baseline and a 0.15 m voxel experiment accepted 108 registrations; 0/101 initialization windows passed. A controlled interruption preserves orientation-only fallback. See [NAVIGATION_EXTENDED_EVALUATION.md](NAVIGATION_EXTENDED_EVALUATION.md).

Step 24 adds optional deterministic mission failure injection with separate evaluation metadata, manual controls and shared microphone handling. A synthetic one-second-cadence experiment detected RGB/thermal frozen content after 2 seconds, audio clipping after 1 second and the other tested non-noise warnings at the first sampled failure observation. The stale warning uses the injected delivery state rather than independent detection. Injected audio noise was not flagged by current health checks. In one 500-observation run on 192x128 images and 16 kHz audio, RGB blur plus audio noise injection took 1.0765 ms median / 1.4441 ms p95, versus 0.0008 / 0.0013 ms for disabled-path direct access; this is transformation-only overhead, not end-to-end model latency. All 149 tests and `pip check` passed. Audio recovery can wait for a clean context window. See the issue register for limits.

The final Step 24 correction adds revision-aware quality caching and records same-timestamp manual transitions. The revised seven-observation synthetic clean baseline produced no unexpected degradation warnings; the audio noise example remains unflagged. All 154 tests and `pip check` passed. The latest transformation-only blur/noise benchmark measured 0.9757 ms median / 1.4029 ms p95 on the same synthetic dimensions; the disabled direct-access reference was 0.0009 / 0.0019 ms.

Step 23 adds stateless provisional reliability observations with hard current-evidence gates, independent gas metric outputs and separate detector execution scores. `scripts/evaluate_sensor_reliability.py` evaluates synthetic cases and scorer-only latency: 5,000 synthetic reports per scenario measured 0.1145 ms median / 0.1803 ms p95 healthy and 0.1183 ms / 0.1802 ms degraded on the test machine. All 141 unit tests and `pip check` passed. Scores are engineering weights rather than calibrated probabilities; recovery ramp-up and fusion are not implemented.

Step 22.8 adds causal timing and acquisition-contract checks, stream-specific freshness, per-modality isolation, and bounded latest-measurement caching. In a synthetic 500-pair run with 1920x1080 RGB, 640x512 thermal and one-second 16 kHz audio, new observations took 6.855 ms median / 8.742 ms p95 and repeated polls 0.128 ms median / 0.247 ms p95 on this machine. All 133 tests and `pip check` passed. Full-frame hashing, static-scene ambiguity and non-operational thresholds remain limitations.

Added a conservative, bounded-memory sensor-health layer for the existing mission and perception interfaces. It separately reports physical stream availability/freshness, data validity/quality/stability, and AI execution state without changing any detector behavior. Thresholds are provisional in `config/sensor_health.json`; `scripts/evaluate_sensor_health.py` measures its synthetic-observation overhead. It does not infer smoke, physical hardware failure, or real-world sensor health from simple signal statistics.

The fire-mission coordinator composes the existing detectors and an optional bounded speech worker without changing their models or thresholds. A full 5,568-observation replay completed 185.75 seconds of video in 175.98 seconds including model loading (1.06×) on the test machine. FireWatch's 263 ms median inference is the main synchronous cost. One benchmark run does not guarantee real-time operation; delayed speech can become stale or be dropped. Separate staged demos remain simulated. All 108 unit tests and `pip check` passed. See `outputs/perception_pipeline/results.json` for the local benchmark and [ARCHITECTURE.md](ARCHITECTURE.md) for timestamp semantics.

The Step 21 correctness review removed the AST peak-memory reset, isolated auxiliary readers, corrected scheduling and aggregate statuses, retained final speech results and separated gas/temperature timing. The repeat full replay took 188.56 seconds including model load for 185.75 seconds of mission time (0.985×); mission-wide CUDA peak allocation was 414,492,160 bytes. The final speech task was reported as skipped. All 120 tests and `pip check` passed. Bounded speech admission and unverified physical synchronization remain limitations.

Optional CPU Whisper/VAD transcription adds periodic checks and conservative staged-English phrase cues alongside the existing acoustic detectors. Noise suppression and threshold changes were not adopted after the limited tests showed missed events and regressions. Seven staged utterances and separate controls were evaluated, but independent real rescue speech remains untested. See [SPEECH_PERCEPTION.md](SPEECH_PERCEPTION.md). All 103 unit tests and `pip check` passed in the existing environment.
