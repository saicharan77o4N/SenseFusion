# Step 37B — Deterministic multimodal sensor evidence

`SimulatedSensors` generates observations for the existing `industrial_fire_37a` facility. Its default sensor settings are versioned in `config/simulation/sensors_37b.json`. Each sampler owns a fresh forward-only environment clock and uses the scenario seed. Recreate the sampler to replay from mission start.

## Sampling and failure semantics

`next_sample_ns()` returns the next due mission-relative timestamp or `None` at exhaustion. `poll(t)` returns all newly due deliveries through `t` in timestamp order, using a fixed modality order at ties. It also returns the latest delivery per modality with a decision timestamp of `t`. Source timestamps remain unchanged. Each modality starts at zero and uses `floor(sample_index × 1e9 / rate_hz)` with rational arithmetic. A poll that exceeds the update budget is rejected before consuming samples. Consumers can use `next_sample_ns()` to advance without backlogs.

The measurement ID combines the configured sensor identity with the exact source timestamp. The content revision records the nominal or injected generation mode. Gaussian noise is seeded independently per modality and sample ordinal, so polling cadence and failures in other sensors leave the sample stream reproducible. Sensor updates expose explicit status and simulated provenance. Same-time and between-sample polls preserve measurement identity, revision and payload without generating duplicate updates.

Configure half-open mission-time failure intervals per modality. Dropout (`unavailable`) emits no measurement. Optical `blackout` emits a fresh unreadable sample. `noise` multiplies configured noise by five. `frozen` reuses the previous eligible measurement with its original time, ID and revision, or reports unavailable if none exists. The first nominal sample after an injected failure reports recovery. Status changes are emitted on each sensor’s own sampling grid.

## Measurement models and defaults

| Modality | Rate | Measurement model |
|---|---:|---|
| RGB | 10 Hz | Forward camera with 90° horizontal and 60° vertical FOV and 14 m range. Line of sight and center projection gate person, active fire and smoke cues. Boxes are normalized image coordinates. Distance and Gaussian perturbation affect the heuristic score. Reuses `DetectionResult` with explicit geometric proxy provenance. |
| Thermal | 5 Hz | Same optical geometry for visible warm regions. Apparent Celsius decays toward 24 °C with range and receives additive noise. Emits an image-space box and apparent temperature. |
| Acoustic | 2 Hz | Relative levels for distress and active fire crackle within 12 m. Uses inverse-distance attenuation, additional attenuation through occluders and an audibility threshold. Emits category and relative level. |
| Gas | 2 Hz | Point sample at the drone of the highest current overlapping scripted CO region, with Gaussian ppm noise and a zero floor. H₂S and oxygen are fixed at 0 ppm and 20.9%. Reuses `SensorReading`. |
| Temperature | 2 Hz | Point sample at the drone of the highest current overlapping temperature region, or 24 °C ambient, plus Gaussian Celsius noise. Reuses `SensorReading`. |
| GPS | 5 Hz | Isotropic Gaussian position noise in the metric `facility_z_up` frame. Physical origin is the antenna, collocated with the body origin. Reuses `GpsReading` with explicit uncertainty and mission-relative integer nanoseconds. |
| LiDAR | 10 Hz | 180 beams across 36 azimuths and five elevations with 16 m range. Each beam returns at most its first occupied surface. Range jitter is capped at the first intersection. Reuses `LidarScan` with immutable local XYZ and the `os1_lidar` axis convention. |
| IMU | 100 Hz | Body-frame specific force `R_world_from_body.T @ (a_world - g_world)` in m/s² and body-frame angular velocity in rad/s, both with additive Gaussian noise. Gravity is `(0, 0, -9.80665)` m/s². Reuses `ImuReading`. |

LiDAR and IMU have separate origins collocated with the simulated body origin and use its axes. GPS, LiDAR and IMU use mission-relative nanoseconds in both time fields to support their existing contracts. The observation wrapper provides the exact source time for all eight modalities, including payloads whose legacy timestamps are expressed in seconds. Payloads carry no facility truth snapshots, future schedules, target IDs, exact target locations or hazard extents. The LiDAR cloud exposes only sampled surfaces in the sensor frame.

## Integration limits

RGB, thermal and audio cues are geometric or scalar proxies. They provide no rendered pixels, radiometric frames, neural inference or audio waveforms. The CO model has no dispersion and the IMU model has no time-varying bias. The default trajectory stays outside the scripted gas and temperature volumes, so the point sensors exercise ambient readings on that replay. Controlled test geometry exercises nonambient readings and visible fire cues.

Step 37C needs to declare simulated extrinsics explicitly, preserve cue provenance and choose health gates appropriate to this sparse LiDAR. Existing recorded calibration, detector and health defaults continue to apply to recorded missions.

## Verification and full-mission timing

Run `.\.conda-env\python.exe scripts/evaluate_simulated_sensors.py` from the repository root for a JSON timing summary. The evaluator polls each distinct due timestamp over the entire 50-second mission, measures each `poll` call with a monotonic timer and checks exact source timestamps. The benchmark excludes downstream processing, serialization and wall-clock pacing.

| Metric | Measured result |
|---|---:|
| Polls and measurements | 5,001 polls and 6,808 measurements |
| RGB / thermal / acoustic / gas / temperature | 501 / 251 / 101 / 101 / 101 |
| GPS / LiDAR / IMU | 251 / 501 / 5,001 |
| Maximum LiDAR returns per scan | 144 |
| Median / P95 / maximum generation latency | 0.075 / 3.197 / 11.031 ms |
| Total wall time | 2.048 s |

All 11 focused sensor tests and all 571 regression tests passed. Focused coverage includes deterministic noise, independent cadence, identity retention, occlusion, first-return geometry, body-frame IMU conventions, failure and recovery, causal fire-state transitions and ground-truth isolation.
