# Extended Newer College navigation experiment

This separate experiment uses 109 original 2020 short-experiment scans in relative `[12,23)` s. Original mission files, recordings, inference settings, ICP defaults and initialization gates are preserved. The mission is [newer_college_extended_12_23.json](../config/missions/newer_college_extended_12_23.json); its own manifest and scan directory are under `data/trajectories/newer_college/manifest_extended_12_23.json` and `data/lidar/newer_college_extended/`.

The [pinned archive index](NAVIGATION_CANDIDATE_ARCHIVE_INDEX.json) identifies each member range and CRC. `scripts/prepare_navigation_extended.py` requests only exact bounded ranges, requires HTTP 206 and the exact Content-Range using the existing strict fetcher, validates ZIP headers, deflate termination, filenames, integer timestamps, lengths and CRCs, writes atomically, and records SHA-256 hashes. It downloaded **84,364,300 bytes**; all **109** files passed validation. Preflight with `deep=True` checked the stored SHA-256 and decoded every scan. Initial and final scan timestamps are `1583836603282411008` and `1583836614082887168` ns. The 108 subsequent causal scan intervals contain 1,080 IMU samples; the largest internal batch sample gap is 10.172 ms. Each batch is checked against `(previous_scan_ns, current_scan_ns]`; all 109 scans have exact integer-timestamp reference rows. Timestamp equality is not proof of physical synchronization.

Reproduce with `.\.conda-env\python.exe scripts/prepare_navigation_extended.py`, `.\.conda-env\python.exe scripts/evaluate_navigation_extended.py`, and `.\.conda-env\python.exe scripts/plot_navigation_extended.py`. Existing verified downloads are reused; the first command requires network only for missing files. Machine-readable results, including trajectories, are in [NAVIGATION_EXTENDED_RESULTS.json](NAVIGATION_EXTENDED_RESULTS.json); the plot is `outputs/navigation_extended_trajectory.png`.

## ICP comparison

Both runs use unchanged point-to-point ICP and correspondence threshold 0.8 m; only the experimental voxel size changes from 0.30 to 0.15 m. One initial scan and 108 registrations were accepted in each run. The reference evaluation is performed **after** inference, assumes `T_world_cam0` and the measured camera–IMU chain, and does not fit extrinsics. Frame and timestamp provenance remain uncertain; the reference itself is LiDAR-map-derived and is not independent ground truth.

| Metric | 0.30 m default | 0.15 m experiment |
| --- | ---: | ---: |
| Conditional absolute translation RMSE | 0.8379 m | 0.6957 m |
| Conditional consecutive relative translation RMSE | 0.1061 m | 0.0829 m |
| Conditional relative rotation RMSE | 0.01743 rad | 0.01734 rad |
| Estimated path length | 7.661 m | 6.135 m |
| Conditional reference path length | 1.243 m | 1.243 m |
| Median ICP fitness | 0.9913 | 0.9928 |
| Median ICP inlier RMSE | 0.1549 m | 0.1405 m |
| Odometry median / p95 | 11.43 / 18.38 ms | 13.76 / 25.48 ms |

The finer setting improves these conditional translation indicators but both paths diverge substantially from reference; high fitness does not establish correct motion. Motion distortion, sparse/ambiguous geometry, initialization, correlated errors and reference conventions remain possible contributors. A single interval does not justify changing the baseline. Timing is process-level and environment-dependent; the evaluation overlapped other checks. Median preprocessing was 3.79 vs 4.44 ms, and median registration 5.13 vs 7.09 ms.

## Gyroscope and initialization

For each accepted causal scan pair, the experiment converts LiDAR poses into the IMU frame, computes the relative rotation logarithm divided by exact scan interval, and compares it with the mean gyro samples in that interval. In the first 28 pairs, median gyro speed was **0.03658 rad/s**, while LiDAR-derived median angular speed was **0.00341 rad/s**. Mean gyro and LiDAR angular-rate vectors were `[-0.01847,-0.03105,0.00531]` and `[-0.000055,-0.000060,0.001362]` rad/s, respectively. Their mean difference was `[-0.01841,-0.03099,0.00395]` rad/s. In the later 80 pairs, the mean difference was `[-0.00380,-0.05720,0.00704]` rad/s, with markedly larger variability.

The early mismatch is consistent with a bias-like component but does not prove a bias: LiDAR registration, motion distortion, point/IMU frame and timing errors may also affect it, and later dynamic residuals do not support an independently validated constant estimate. There is also no measured accelerometer-bias prior. Consequently no bias-aware initializer is enabled or tested as if its calibration were known. All **101** complete baseline initialization windows failed the unchanged gates; all failed gyro mean, LiDAR velocity consistency, and missing accelerometer bias. The 0.15 m trial likewise had 0/101 ready windows. Translation remains unavailable.

In a controlled LiDAR interruption over mission-relative `[4,6)` s, the unchanged orientation-only estimator returned 5 orientation predictions, 1 expired output and 15 unavailable outputs. Against the clean LiDAR-derived trajectory after prediction, the five orientation differences had median **0.00904 rad** and p95 **0.01444 rad**. There were **zero position predictions**, because recorded translation initialization was not justified. The comparison is not independent ground truth.

Validation: 288 unit tests passed and `pip check` reported no broken requirements. The range-fetch regression covers timestamp and CRC rejection and verifies a bounded member request.
