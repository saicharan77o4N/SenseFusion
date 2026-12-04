# GPS–LiDAR alignment evaluation, Step 32C.2

Run `.\.conda-env\python.exe scripts/evaluate_gps_lidar_alignment.py`. The [machine-readable results](GPS_LIDAR_ALIGNMENT_RESULTS.json) include every synthetic observation. The recorded replays use the existing mission configurations and the default disabled origin-compatibility assertion. They do not read reference poses or override sensor-origin limitations.

| Replay | Observations | Distinct eligible GPS | Alignment available | Result |
| --- | ---: | ---: | ---: | --- |
| Newer College 01 | 100 | 50 | 0 | RS_C1-derived simulated GPS origin is unverified relative to LiDAR; all decisions reported unverified origins. |
| Newer College extended 12–23 s | 109 | 0 | 0 | No GPS stream; insufficient correspondences. |

No recorded transform error or position RMSE is claimed: there is no accepted alignment or independent compatible reference. Recorded adaptive-engine processing, including LiDAR odometry and IMU consumption but excluding acquisition and health assessment, took median/p95 **11.40/13.13 ms** and **11.89/19.64 ms**, respectively, in this run.

The deterministic synthetic replay has 160 decisions at 10 Hz, GPS every 0.5 s, co-located origins, a known rigid transformation, Gaussian GPS noise with 0.05 m per-axis standard deviation, and linearly accumulating LiDAR position drift. The fixed seed is 3202. Truth generates the sensor inputs and scores the outputs; it is not passed to the engine. LiDAR-only is the uncorrected synthetic odometry position, and the corrected arm is the adaptive engine output; both are scored at the same 160 timestamps in the known LiDAR coordinate frame, with no fitted evaluation alignment.

Alignment was first available at 2.5 s after six correspondences and remained available for **135/160** decisions. Its training correspondence RMSE was **0.0630 m**; rotation error relative to the known transform was **0.1189 rad**, and translation error was **0.0472 m**. The fixed transform is fitted to noisy, drifting positions, so these errors include drift and measurement effects. Position RMSE was **0.4620 m** for uncorrected LiDAR and **0.3570 m** for corrected output on this trajectory. This is a controlled single-trajectory result, not a general accuracy claim.

GPS was interrupted over synthetic indices `[65,105)` (6.5–10.5 s). All 40 positions were available and marked continuous; the correction offset remained unchanged throughout. No correction changes occurred on any retained or missing GPS observation. Restoration produced a **0.0500 m** correction step and retained continuity. Across the run the maximum per-measurement correction step was **0.0500 m** and the maximum accumulated offset magnitude was **0.5330 m**. The step cap does not bound the accumulated offset. The synthetic adaptive-engine median/p95 was **0.0401/0.0595 ms** with controlled odometry and a stub IMU; it is not comparable to recorded ICP timing or an end-to-end flight benchmark.

Exact timestamp pairing, provisional observability and residual limits, unknown real sensor-origin compatibility, fixed alignment, uncalibrated uncertainty and lack of independent real-world accuracy validation remain limitations. GPS–LiDAR alignment does not imply verified operational navigation.
