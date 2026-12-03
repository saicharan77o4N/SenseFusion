# Corrected LiDAR–IMU directions and measured reference experiment

`T_A_B` maps a point in B into A. Ouster's local Xacro defines `T_sensor_lidar` as yaw 180° and translation `(0,0,0.036180)` m; `T_sensor_imu` has identity rotation and translation `(0.006253,-0.011775,0.007645)` m. Therefore:

* `T_imu_lidar = inverse(T_sensor_imu) @ T_sensor_lidar` has rotation diag(-1,-1,1) and translation `(-0.006253,0.011775,0.028535)` m.
* `T_lidar_imu = inverse(T_sensor_lidar) @ T_sensor_imu` has the same rotation and translation `(-0.006253,0.011775,-0.028535)` m.

The first dataset YAML entry, `os1_lidar_to_os1_imu`, numerically represents `T_lidar_imu`; its name is a parent-to-child pose convention, not a point-map arrow. The previous loader used the opposite association. The correction changes the implied z lever arm by 57.07 mm. Each entry matches its independently composed Xacro matrix within 1.3e-16. Independent origin checks locate the LiDAR origin in IMU coordinates at `(-0.006253,0.011775,0.028535)` and the IMU origin in LiDAR coordinates at `(-0.006253,0.011775,-0.028535)` m. For example, LiDAR point `(1,2,3)` maps to `(-1.006253,-1.988225,3.028535)` m in IMU. This agrees with the Ouster sensor-frame conventions described by its [sensor documentation](https://static.ouster.dev/sensor-docs/image_route1/image_route3/sensor_data/sensor-data.html), subject to verifying which frame the PCDs actually contain. Quaternion `z=+1` and `z=-1` are the same 180° rotation.

Consumer audit: `lidar_pose_to_imu` correctly composes `T_world_lidar @ T_lidar_imu`; anchoring and stationary initialization call that function. Velocity fitting uses converted IMU-origin positions, and `lidar_velocity_from_imu` uses `R_world_imu (omega × t_imu_lidar)`. IMU integration maintains world-from-IMU orientation and uses the corrected anchor. Regression tests include sensor origins, transformed points, a rotated pose with noncommuting axes and the rotational lever-arm velocity. This resolves IMU-MOTION-05 for the documented Ouster frames, not the separately open question IMU-MOTION-06 of whether the downloaded PCD coordinates actually use `os1_lidar` or `os1_sensor`.

## Measured calibration reference experiment

The evaluator uses the recovered Kalibr `T_cam0_imu` and composes `T_cam0_lidar = T_cam0_imu @ T_imu_lidar`. Compared with the nominal optical/URDF chain, the translation difference is **0.025547 m** and rotation difference **0.025448 rad**. The camera–IMU component is measured, while the Ouster internal sensor-frame transforms are nominal and PCD frame identity is not established. No extrinsic is fitted to the trajectory. Reference data is read only in the evaluator, never in inference.

The source is the pinned official 2020 short-experiment `ground_truth/registered_poses.csv`, verified against its manifest SHA-256. Official documentation describes stereo reference poses as RS_C1; the local platform README describes robotic base, so the exact export's axes and pose direction remain assumptions. CSV uses seconds/nanoseconds and xyzw quaternions. All 100 LiDAR timestamps have exact reference matches; equality does not establish physical synchronization. No Kalibr-session time shift is automatically applied to synchronized exports. Prior nominal optical and robotic-base hypotheses remain in [PROVISIONAL_REFERENCE_RESULTS.json](PROVISIONAL_REFERENCE_RESULTS.json).

| Conditional 100-pose result | Measured camera chain | Prior nominal optical hypothesis |
| --- | ---: | ---: |
| Absolute translation RMSE | 0.209515 m | 0.209500 m |
| Absolute rotation RMSE | 0.004871 rad | 0.004860 rad |
| Consecutive relative translation RMSE | 0.023481 m | 0.023496 m |
| Consecutive relative rotation RMSE | 0.00075835 rad | 0.00075819 rad |
| Reference endpoint / path | 0.015240 / 0.728193 m | 0.015239 / 0.728012 m |

Estimated endpoint is 0.306745 m, path is 2.041528 m. These are **provisional comparison statistics**, not verified accuracy: the reference relies on LiDAR map registration, and export axes, scan frame and synchronization are unresolved. See [machine-readable results](MEASURED_REFERENCE_RESULTS.json) and `outputs/measured_reference_trajectory.png`.

## Replayed IMU and initialization results

The original [IMU motion](IMU_MOTION_RESULTS.json) and [initialization](IMU_INITIALIZATION_RESULTS.json) results are retained but their original extrinsic-based quantities are superseded by [corrected motion](IMU_MOTION_CORRECTED_RESULTS.json) and [corrected initialization](IMU_INITIALIZATION_CORRECTED_RESULTS.json). The same gates still accept **0/92** recorded candidate windows; no recorded translation prediction is enabled. Gate counts remain 92 gyro, 73 LiDAR motion, 92 velocity inconsistency and 92 missing accelerometer-bias-prior rejections (overlapping). The eight-prior-pose velocity estimate changed from `(-0.081340, 0.030676, -0.082522)` to `(-0.081332, 0.030568, -0.082521)` m/s; inconsistency changed from 0.398026 to 0.398129 m/s, failing the same gate.

In a controlled 2–4 s LiDAR interruption, 5/20 decisions yield orientation predictions up to 0.5 s, and none yields translation. Withheld clean LiDAR orientation consistency has median 0.010736 rad and maximum 0.018260 rad, unchanged because both transforms have the same rotation. This is not independent ground truth. In explicitly synthetic motion with known gravity and supplied bias, at 0.5 s the IMU position error is 0.0000637 m versus 0.127475 m for constant velocity; orientation error is effectively zero versus 0.05 rad for constant orientation. Heuristic position/orientation uncertainty grows to 0.25 m / 0.025 rad. These synthetic errors are not recorded-motion performance or calibrated uncertainty coverage.

Measured this run: IMU consume median/p95 0.544/1.496 ms; initialization median/p95 0.507/1.513 ms; synthetic prediction median 1.359 ms. Timings are environment-dependent and the motion replay overlapped other checks. No gates, models or prediction horizons were relaxed.

Reproduce in the project environment with `.\.conda-env\python.exe scripts/evaluate_measured_reference.py`, `scripts/plot_measured_reference.py`, `scripts/evaluate_imu_motion.py` and `scripts/evaluate_imu_initialization.py`. The evaluation scripts write new corrected result names and preserve the historical JSON files.
