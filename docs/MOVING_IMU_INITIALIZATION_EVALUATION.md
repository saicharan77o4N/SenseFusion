# Moving-state initialization evaluation, Step 32E.2

Reproduce with `.\.conda-env\python.exe scripts/evaluate_moving_initialization.py`. The [machine-readable results](MOVING_IMU_INITIALIZATION_RESULTS.json) contain every window, gate result, recorded LiDAR-derived IMU pose and any withheld predictions. The initializer and its thresholds are unchanged. Reference poses are loaded only after all initialization and prediction runs; they never enter inference.

Each existing mission is replayed with default 0.30 m identity ICP, 0.15 m identity ICP, and 0.30 m IMU-assisted ICP. A candidate is a decision with enough valid history to progress beyond `insufficient_valid_history`; windows overlap and are not independent trials. Each accepted window would initialize a fresh actual `ImuMotionEstimator` at its own LiDAR-derived IMU-origin pose, then withhold later LiDAR from the predictor and score subsequent IMU-only predictions through the existing 0.5 s horizon. The unmodified clean LiDAR motion is retained only for subsequent comparison. Reference scoring, when possible, uses an initial anchor and the measured camera–IMU chain under the provisional `world_from_cam0` hypothesis.

| Mission | ICP | Candidates | Accepted | Candidate rejection | Cumulative rotation min / median / max (rad) |
| --- | --- | ---: | ---: | --- | --- |
| Original | Default | 88 | 0 | 88 insufficient excitation | 0.0061 / 0.0153 / 0.0202 |
| Original | Fine | 88 | 0 | 88 insufficient excitation | 0.0036 / 0.0117 / 0.0132 |
| Original | IMU-assisted | 88 | 0 | 88 insufficient excitation | 0.0058 / 0.0153 / 0.0199 |
| Extended | Default | 97 | 0 | 97 insufficient excitation | 0.0052 / 0.0374 / 0.2676 |
| Extended | Fine | 97 | 0 | 97 insufficient excitation | 0.0035 / 0.0321 / 0.2732 |
| Extended | IMU-assisted | 97 | 0 | 89 insufficient excitation; 8 gyro residual or bias gate | 0.0052 / 0.0616 / 0.4669 |

Each run also had 12 decisions with insufficient valid history. For the eight extended IMU-assisted windows reaching the gyro fit, component RMS gyro residual was **0.0463–0.0520 rad/s** against the unchanged **0.03 rad/s** limit; fitted gyro-bias norms were **0.0356–0.0390 rad/s**. Translation rank, condition, position residual, and gravity, velocity and accelerometer-bias estimates were not computed because no window passed the earlier gates. The initializer does not publish a rejected gyro-bias vector as a usable estimate. IMU-assisted ICP shares gyro input with the initializer, so those residuals are correlated and cannot independently validate gyro bias.

No recorded initialization was accepted. Consequently there were **zero recorded withheld predictions** and no recorded constant-velocity, withheld-LiDAR or conditional-reference prediction errors to report. This is an abstention outcome, not evidence that those predictions would have succeeded. The reference frame, timing and physical scan-origin assumptions remain unresolved, and the LiDAR-map-derived reference is not independent ground truth.

## Noisy synthetic interruption

A deterministic 4.1-second multiaxis trajectory (seed 3202) supplies known motion and biases, 100 Hz IMU samples and 10 Hz LiDAR poses. Independent Gaussian noise has per-axis standard deviations of 0.005 rad/s gyro, 0.03 m/s² acceleration, 0.001 m LiDAR position and 0.0005 rad LiDAR orientation. These are illustrative assumptions, not a measured noise characterization. The measured nonzero IMU–LiDAR lever arm is included. Of 30 candidate windows, **11** were accepted. The preselected 4.1 s anchor was accepted, with rank **9**, condition **106.16**, component position residual **0.00117 m** and gyro residual **0.00769 rad/s**.

At that anchor, vector errors were **0.00306 m/s** for final IMU velocity, **0.00354 m/s²** for gravity, **0.000409 rad/s** for gyro bias and **0.00487 m/s²** for accelerometer bias. Estimated local gravity was approximately `(0.00158, -0.00272, -9.80828)` m/s²; gyro bias `(0.01179, -0.01788, 0.00933)` rad/s; accelerometer bias `(0.08004, -0.05275, 0.04402)` m/s²; and final velocity `(0.78603, -0.37117, 0.38073)` m/s. All 11 accepted reports matched the current anchor timestamp, segment, and LiDAR-pose-to-IMU-origin position and orientation; the selected estimator also had the matching `lidar_segment_0` frame and timestamp. The synthetic LiDAR and IMU origins were distinct.

After that fixed anchor, LiDAR was withheld from the actual IMU estimator. Five predictions at 0.1–0.5 s were available and the 0.6 s prediction expired. Position RMSE against withheld synthetic truth over those five predictions was **0.00195 m**, versus **0.01772 m** for constant velocity from the same estimated anchor. At 0.5 s the errors were **0.00215 m** and **0.03184 m**, respectively. Both methods inherit the same 0.00208 m anchor position error; this is one favorable, model-consistent trajectory, not an independent flight-accuracy result.

The synthetic poses have independent jitter but no realistic ICP drift, outliers, timing offset, motion distortion or changing biases. Recorded pose and IMU errors may be correlated, especially for IMU-assisted ICP. Gate thresholds, frame conventions and bias stability remain provisional. The initializer stays opt-in and the stationary and orientation-only defaults are unchanged.
