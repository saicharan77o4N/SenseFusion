# Step 32D.2: IMU-assisted ICP evaluation

Reproduce with `.\.conda-env\python.exe scripts/evaluate_imu_icp.py`. [Machine-readable results](IMU_ICP_COMPARISON_RESULTS.json) retain configurations, per-scan outcomes, timing, and trajectories. Plots are [recorded trajectories](../outputs/imu_icp_recorded_trajectories.png) and [synthetic trajectories](../outputs/imu_icp_synthetic_trajectories.png). Plots under `outputs/` are local generated artifacts.

Both recorded missions used their existing monitored observations and identical default ICP settings for each pair, except the requested 0.30 or 0.15 m voxel size and whether the causal gyro prior was enabled. The reference was loaded only after all inference and failure/synthetic runs. Reference metrics assume `world_from_cam0` and the measured camera–IMU–LiDAR chain, use exact timestamps and align only the initial pose. Frame direction, recorded scan-frame provenance and synchronization are unresolved; the LiDAR-map-derived reference is not independent ground truth. All 100 or 109 poses matched, respectively, with one continuous segment in these clean runs.

| Mission | Voxel (m) | Initial guess | Accepted | Abs. translation RMSE (m) | Abs. rotation RMSE (rad) | Relative translation RMSE (m) | Relative rotation RMSE (rad) | Path (m) |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 0.30 | identity | 99 | 0.2095 | 0.00487 | 0.02348 | 0.000758 | 2.0415 |
| Original | 0.30 | IMU | 99 | 0.2486 | 0.00586 | 0.02342 | 0.000755 | 2.0354 |
| Original | 0.15 | identity | 99 | 0.1142 | 0.00298 | 0.01440 | 0.000711 | 1.1644 |
| Original | 0.15 | IMU | 99 | 0.1135 | 0.00297 | 0.01441 | 0.000711 | 1.1656 |
| Extended | 0.30 | identity | 108 | 0.8379 | 0.04603 | 0.10610 | 0.017426 | 7.6613 |
| Extended | 0.30 | IMU | 108 | 0.5387 | 0.08176 | 0.06528 | 0.019071 | 5.5092 |
| Extended | 0.15 | identity | 108 | 0.6957 | 0.04534 | 0.08289 | 0.017343 | 6.1351 |
| Extended | 0.15 | IMU | 108 | 0.5018 | 0.08212 | 0.05943 | 0.019066 | 4.7910 |

All 99 and 108 assisted accepted registrations actually used the IMU rotation. On the extended interval conditional translation errors decreased but rotation errors increased. On the original 0.30 m replay absolute errors increased; at 0.15 m the two arms were similar. These conditional outcomes do not support changing the identity default.

| Mission | Voxel | Guess | Median fitness | Median inlier RMSE (m) | Processing median / p95 (ms) |
| --- | ---: | --- | ---: | ---: | ---: |
| Original | 0.30 | identity | 0.99845 | 0.11061 | 10.79 / 12.24 |
| Original | 0.30 | IMU | 0.99845 | 0.11061 | 11.41 / 12.76 |
| Original | 0.15 | identity | 0.99891 | 0.08762 | 12.88 / 15.27 |
| Original | 0.15 | IMU | 0.99891 | 0.08762 | 13.36 / 16.79 |
| Extended | 0.30 | identity | 0.99128 | 0.15488 | 10.48 / 17.48 |
| Extended | 0.30 | IMU | 0.99157 | 0.15488 | 10.70 / 20.10 |
| Extended | 0.15 | identity | 0.99284 | 0.14046 | 12.85 / 23.34 |
| Extended | 0.15 | IMU | 0.99307 | 0.13875 | 13.46 / 24.99 |

Fitness and inlier RMSE summarize accepted registrations; the JSON also includes p95. Timing covers prior construction and LiDAR preprocessing/registration for every decision, including the first scan, but excludes acquisition, health assessment and other adaptive navigation processing. These are single-run timings, not throughput guarantees.

For the original mission at 0.30 m, unavailable IMU over `[2,3)` s affected 11 scan batches and all 11 registrations used identity. Missing samples over `[4,5)` s affected 10 batches and all 10 registrations used identity. One scan timestamp lay inside the scheduled missing-sample interval while its entire IMU batch preceded the interval; its valid prior was correctly retained. After the respective intervals, 68 and 48 accepted registrations used the IMU prior. Missing-sample fallback applies when the causal gap or other validation fails; the system does not claim to identify individual dropped samples within the allowed gap.

The synthetic 31-scan scene uses exact known rigid motion, 0.02 rad/s per-sample Gaussian gyro noise, and two biases: `(0.01,-0.015,0.02)` rad/s and a deliberately large stress bias `(0.4,-0.3,0.8)` rad/s. At 0.30 m all four runs accepted 30 registrations. Low-noise identity versus assisted absolute translation RMSE was **0.00329 / 0.00190 m**, absolute rotation RMSE **0.00112 / 0.00023 rad**, and relative translation RMSE **0.000398 / 0.000508 m**. With the larger bias, assisted absolute translation / rotation RMSE became **0.00264 m / 0.00084 rad**, and relative translation RMSE **0.000412 m**, against the same identity baseline. The prior helped some metrics and worsened relative translation in this one scene; bias reduced the improvement. It is an illustrative controlled test, not a robustness envelope.

Gyro and scan timing, calibration, bias and motion distortion remain unverified for operational deployment. A rotation-only seed does not require or provide an IMU translation estimate. No thresholds or default settings were changed.
