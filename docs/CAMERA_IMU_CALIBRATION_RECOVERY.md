# Original 2020 camera–Ouster IMU calibration recovery

The measured Kalibr result is recovered from Oxford Dynamic Robot Systems' [official Hugging Face dataset](https://huggingface.co/datasets/ori-drs/newer_college_dataset), pinned at revision `c9e5403ac30a1ae35f66e3eff0bcb73ea7427cc3`. Its original bytes are retained in [config/calibration/newer_college_2020](../config/calibration/newer_college_2020/). Run `python scripts/verify_recovered_calibration.py` to verify the repository Git blob hashes, SHA-256 hashes, directions, inverse and stereo composition. The two files total 4,829 bytes. No bag, point cloud or PDF was downloaded.

| Original path under `2020-ouster-os1-64-realsense/04_calibration/kalibr_output/cam-ouster-imu/` | Bytes | Git blob SHA-1 | SHA-256 |
| --- | ---: | --- | --- |
| `results-ouster_imu-cam_2020-03-11-10-05-35_0.txt` | 3093 | `c93033d8b56e03a7d99a1f647e8e0475c7653a4a` | `ac59e756e225127ac3ee11c0a658e55cba9f1f532f6170c015666486f7db1918` |
| `camchain-ouster_imu-cam-rooster_2020-03-11-10-05-35_0.yaml` | 1736 | `51e75b93b31090a2185e2cf03f7d6a4ee7d48f65` | `3bc13fa24af9ef8ca888c5523b1df57d1c53d0ca4052b818b7e02310fa781feb` |

The recursive, paginated pinned repository tree contained 276 entries. It includes separate 2020 `cam-ouster-imu` and `cam-realsense-imu` results, camera-only YAML, two PDF reports (6.0 and 7.2 MB), and large calibration recordings; the latter were not retrieved. The camera-only filename identifies D435i serial `844212071220`; the recovered camera–Ouster files themselves do not independently specify that serial. The calibration session is named `rooster_2020-03-11-10-05-35_0`. The [official stereo platform](https://ori-drs.github.io/newer-college-dataset/stereo-cam/platform-stereo/) identifies an Ouster OS1-64 and RealSense D435i; the official [2020 paper](https://arxiv.org/abs/2003.05691) and [calibration page](https://ori-drs.github.io/newer-college-dataset/stereo-cam/calibration-stereo/) describe Kalibr calibration of both onboard IMUs. The camchain uses `/camera/infra1/image_rect_raw` and `/camera/infra2/image_rect_raw`, each 848×480. These facts identify the 2020 stereo configuration, though do not independently establish the serial of every recorded session or the precise frame semantics of every reference CSV export.

The [2021 extension](https://ori-drs.github.io/newer-college-dataset/multi-cam/platform-multi/) uses a different OS0-128 and Alphasense platform. Its calibrations, including those in the research [Calibrex example](https://rsasaki0109.github.io/Calibrex/tutorials/calibrex_check/), are not substitutes and were not used. Oxford's official platform description and the published 2020 paper corroborate the two-IMU configuration; searches of other research sources did not establish a more authoritative calibration for this original session.

## Direction and timing

The report explicitly defines `T_ci` as **IMU to cam0**, metres, and `T_ic` as its inverse. The full-precision camchain `T_cam_imu` is a homogeneous point transform: `p_cam0 = T_cam0_imu p_imu`. Its first three rows are:

```text
 0.7099216284  -0.7041416662   0.0139926911   0.0156275251
 0.0246000268   0.0049362298  -0.9996851866  -0.0198164804
 0.7038509219   0.7100423561   0.0208262402  -0.0754414301
```

There is no quaternion convention to infer from this matrix. The maximum discrepancies between full-precision YAML and the rounded report are 4.92e-9 for the forward matrix and 3.88e-9 for the inverse. Rotation orthogonality error is below 5e-16, determinant error below 7e-16, and `T_cam1_imu @ inverse(T_cam0_imu)` agrees with the stereo baseline to 4e-15; small differences depend on numerical libraries.

The report explicitly defines `t_imu = t_cam + shift`: for cam0 the Kalibr session shift is **-0.061870199311054246 s** (cam1 -0.06186951049836398 s). This is not automatically the per-recording drift correction described by the [official synchronization instructions](https://ori-drs.github.io/newer-college-dataset/stereo-cam/calibration-stereo/). Whether and how it applies after a particular export's timestamp corrections remains unverified; do not silently add, subtract, or extrapolate it. The first local drift-correction row is outside the evaluated 9.9-second subset.

## Scope and remaining limitations

The measured camera–IMU result is recovered. A later audit corrected the documented-frame Ouster IMU–LiDAR transform direction and evaluated the measured chain; see [EXTRINSIC_CORRECTION_EVALUATION.md](EXTRINSIC_CORRECTION_EVALUATION.md). PCD frame identity, reference CSV frame/direction provenance and per-export temporal conventions remain unverified. The [provisional reference evaluation](PROVISIONAL_REFERENCE_EVALUATION.md) remains unchanged. The Kalibr residuals are not a proof of accuracy for later recordings; the original calibration PDF and raw observations were not inspected.

Validation in the project environment: `.\.conda-env\python.exe scripts/verify_recovered_calibration.py` passed, `.\.conda-env\python.exe -m unittest discover -s tests -q` passed all 285 tests, and `.\.conda-env\python.exe -m pip check` reported no broken requirements.
