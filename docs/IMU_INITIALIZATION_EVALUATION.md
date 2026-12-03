# LiDAR-assisted IMU initialization

**Calibration direction warning:** the later nominal Xacro audit found the local YAML entries match Xacro point-transform directions opposite to the existing loader's associations. Recorded and synthetic initialization outcomes that use this extrinsic require reassessment; inference was not modified during the audit. See [PROVISIONAL_REFERENCE_EVALUATION.md](PROVISIONAL_REFERENCE_EVALUATION.md) and IMU-MOTION-05.

Run `.\.conda-env\python.exe scripts/evaluate_imu_initialization.py` using the existing Newer College subset and Step 30 result file. The [machine-readable results](IMU_INITIALIZATION_RESULTS.json) retain every candidate window, observability diagnostic and prediction comparison. The new initializer is opt-in; [imu_initialization.json](../config/imu_initialization.json) leaves the accelerometer bias prior unset and does not alter the LiDAR-only or existing orientation-only defaults. Reference poses and simulated GPS are never passed to the initializer or motion estimator.

## Calibration and timing audit

The [official platform description](https://ori-drs.github.io/newer-college-dataset/stereo-cam/platform-stereo/) identifies OS_I as the Ouster IMU, OS_L as the point-cloud frame and RS_C1 as the left camera optical frame; the robot base uses different axis conventions. The local Ouster calibration explicitly supplies LiDAR-to-IMU and inverse transforms, with metres and `(x,y,z,w)` quaternions. Their algebraic inverse was verified in Step 31, but physical calibration and timing remain unvalidated. The [official ground-truth documentation](https://ori-drs.github.io/newer-college-dataset/ground-truth/) describes reference poses in RS_C1 and gives epoch seconds, nanoseconds, position and `(x,y,z,w)` quaternion columns. All 100 LiDAR timestamps match a reference timestamp exactly; matching timestamps alone do not verify sensor clock alignment or a spatial transform.

The [official calibration page](https://ori-drs.github.io/newer-college-dataset/stereo-cam/calibration-stereo/) specifies `camera_corrected = camera_time - time_offset`. The first local offset row is about 15.014 s after the first LiDAR scan, beyond this 9.9 s subset; no offset was extrapolated or applied. The measured 2020 Ouster-IMU-to-camera Kalibr result was later recovered; see [CAMERA_IMU_CALIBRATION_RECOVERY.md](CAMERA_IMU_CALIBRATION_RECOVERY.md). Its relationship to corrected export timestamps and the separate IMU–LiDAR direction ambiguity remain unresolved. The [official platform URDF](https://raw.githubusercontent.com/ori-drs/frontier_description/newer-college-dataset/urdf/frontier.urdf.xacro) contains mount geometry, not a complete verified measured chain. No transform was substituted in this evaluation. Reference trajectory motion and LiDAR-only motion remain separately documented in [IMU_MOTION_EVALUATION.md](IMU_MOTION_EVALUATION.md); later provisional reference comparisons are in [PROVISIONAL_REFERENCE_EVALUATION.md](PROVISIONAL_REFERENCE_EVALUATION.md).

## Initialization gates

The initializer keeps bounded, causal IMU and accepted LiDAR histories in the same continuous segment. It converts each LiDAR pose to the IMU origin with the supplied LiDAR–IMU extrinsic, then fits velocity by least squares using integer timestamp differences. Gaps, low health reliability, changed identity, rejected registration, low fitness, excessive RMSE, segment discontinuity and inconsistent per-interval velocities reset or reject the history. Stationarity requires independent gyro mean and variation, accelerometer magnitude and variation, LiDAR linear speed and LiDAR angular speed gates. None alone establishes stationarity. Defaults are provisional, including a 1 s window, at least 80 IMU samples and 8 LiDAR poses, gyro mean below 0.02 rad/s and velocity inconsistency below 0.05 m/s.

When those gates pass, mean gyro is a provisional stationary bias estimate. Gravity direction is derived from the bias-corrected specific-force direction in the local LiDAR-segment frame. A bounded, explicitly sourced accelerometer bias prior is required before translation is enabled: a stationary accelerometer alone cannot distinguish gravity from accelerometer bias. Gravity magnitude is a configured assumption. Initialization consumes a current, validated report once; it is never inferred from reference poses or hidden future samples. Both stationary classification and uncertainty remain engineering heuristics.

## Recorded data and observability

Of 100 observations, 92 windows had enough samples for evaluation. **Zero** qualified for translation initialization. Every candidate exceeded the 0.02 rad/s gyro-mean gate and 0.05 m/s velocity-inconsistency gate; 73 also exceeded the 0.03 m/s stationary-speed gate. The lowest observed gyro-mean norm was 0.03609 rad/s and the lowest velocity inconsistency was 0.21907 m/s. Small acceleration variation or low average speed alone does not prove stationarity, and gyro bias and real rotation cannot be separated conclusively here. No measured accelerometer bias prior is supplied. The recorded run therefore remains orientation-only or abstains.

As a limited excitation diagnostic, stacking `[I, -R_world_imu]` over 99 accepted poses for a hypothetical gravity/constant-bias linear system gave singular values approximately `[14.071, 14.071, 14.071, 0.0125, 0.0114, 0.00531]`, condition number 2,648. This diagnostic assumes the LiDAR orientations and ignores acceleration, timing and other errors; it is not a fitted calibration or full observability proof. The weak rotational excitation and unresolved biases do not support a reliable least-squares gravity/bias solution on this subset, so no full optimization or synthetic recorded initialization was introduced.

## Outage comparisons

Recorded translation availability was zero, so its position error cannot be reported. A separate post-hoc constant-velocity comparator fit eight pre-outage lever-arm-corrected LiDAR poses and compared predictions with withheld LiDAR poses at 0.1–0.5 s. The fitted velocity failed the initializer consistency gate (0.398 m/s versus 0.05 m/s). Its LiDAR consistency differences were 0.0281, 0.0422, 0.0595, 0.0681 and 0.0722 m; these are not independent ground-truth errors and the baseline is not deployed. The existing Step 31 orientation-only outage evaluation remains unchanged.

The synthetic demonstration starts with a known stationary pose, gravity and supplied accelerometer bias, estimates gyro bias and IMU-origin velocity from causal samples, then withholds noiseless synthetic LiDAR poses while applying known acceleration and rotation. It is intentionally favorable and is not recorded-data accuracy. IMU and constant-velocity position errors against the withheld synthetic poses were:

| Horizon | IMU position error | Constant-velocity error | IMU orientation error | Heuristic position uncertainty |
|---:|---:|---:|---:|---:|
| 0.1 s | 0.0000025 m | 0.00510 m | < 1e-6 rad | 0.05 m |
| 0.2 s | 0.0000102 m | 0.02040 m | < 1e-6 rad | 0.10 m |
| 0.3 s | 0.0000229 m | 0.04589 m | < 1e-6 rad | 0.15 m |
| 0.4 s | 0.0000408 m | 0.08158 m | < 1e-6 rad | 0.20 m |
| 0.5 s | 0.0000637 m | 0.12748 m | < 1e-6 rad | 0.25 m |

All five synthetic predictions were available; the constant-orientation baseline errors rose from 0.01 to 0.05 rad. These heuristic uncertainty values are not calibrated coverage bounds. Recorded initialization assessment took approximately 0.42 ms median / 0.53 ms p95 per observation in this run; synthetic integration was approximately 0.41 ms median per 10-sample batch. Hardware and load affect timing.
# Historical result notice

The original initialization and velocity results below used the reversed IMU–LiDAR lever arm. The corrected replay is documented in [EXTRINSIC_CORRECTION_EVALUATION.md](EXTRINSIC_CORRECTION_EVALUATION.md); the original results remain available for comparison.

