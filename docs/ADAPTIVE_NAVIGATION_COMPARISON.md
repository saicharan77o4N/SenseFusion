# Step 32F: adaptive navigation comparison

Reproduce with `.\.conda-env\python.exe scripts/evaluate_adaptive_navigation.py`. The [machine-readable results](ADAPTIVE_NAVIGATION_COMPARISON_RESULTS.json) retain decision-level states, uncertainties, scores, transitions and timings. Local plots show [recorded trajectories in separate native frames](../outputs/adaptive_navigation_recorded.png), [synthetic availability and per-frame error](../outputs/adaptive_navigation_synthetic.png), and the [synthetic trajectory in its known truth frame](../outputs/adaptive_navigation_synthetic_trajectory.png).

Both recorded missions use the same monitored observations in all three arms: GPS-only and LiDAR-only mask the other modalities, while adaptive uses all eligible inputs. Each run is independent. Five schedules use clean data or GPS, LiDAR, IMU, or all three unavailable over mission-relative `[2,4)` seconds, followed by the normal recovery monitor. The clean row uses the same `[2,4)` window without injection. GPS is simulated from the recorded reference in the original mission; the extended mission has no GPS. GPS/LiDAR origins and frames are unverified and remain separate. Recorded IMU translation is not initialized. Experimental GPS alignment, IMU-assisted ICP and moving initialization remain disabled.

The table shows **position / orientation decisions during `[2,4)`**, out of 20 decisions per replay. These are availability counts, not accuracy or safety measurements.

| Mission | Schedule | GPS-only | LiDAR-only | Adaptive |
| --- | --- | ---: | ---: | ---: |
| Original | Clean | 20 / 0 | 20 / 20 | 20 / 20 |
| Original | GPS unavailable | 0 / 0 | 20 / 20 | 20 / 20 |
| Original | LiDAR unavailable | 20 / 0 | 0 / 0 | 20 / 5 |
| Original | IMU unavailable | 20 / 0 | 20 / 20 | 20 / 20 |
| Original | All unavailable | 0 / 0 | 0 / 0 | 0 / 0 |
| Extended | Clean | 0 / 0 | 20 / 20 | 20 / 20 |
| Extended | GPS unavailable | 0 / 0 | 20 / 20 | 20 / 20 |
| Extended | LiDAR unavailable | 0 / 0 | 0 / 0 | 0 / 4 |
| Extended | IMU unavailable | 0 / 0 | 20 / 20 | 20 / 20 |
| Extended | All unavailable | 0 / 0 | 0 / 0 | 0 / 0 |

During the original LiDAR outage, adaptive used retained or new simulated GPS position and produced five IMU orientation predictions, up to **0.4999 s** from the last anchor. In the extended outage it had no position and produced four orientations during the failure interval, up to **0.4000 s**; an additional orientation prediction occurred outside that interval. Neither recorded replay produced IMU translation. On LiDAR return, odometry starts a new independent segment, so no cross-gap continuity is claimed. In the original simultaneous-failure replay adaptive had position on 59 of 60 post-interval decisions, versus 56 for GPS-only and 59 for LiDAR-only; the extended replay had 68 of 69 post-interval positions for both LiDAR-only and adaptive. Remaining position and orientation counts, per-decision frame/source transitions and recovery scores are in the JSON.

Restoration is gradual at the reliability layer: after the original simultaneous outage, LiDAR effective reliability rose from unavailable at 4.0 s to approximately 0.50 at 4.1 s and 1.0 at 4.3 s; GPS was unavailable at 4.1 s and rose through 0.2, 0.4 and 0.6 at 4.2, 4.4 and 4.6 s. This does not assert globally smooth position across independent local frames. GPS-only cannot claim local-segment continuity. In clean full replays, LiDAR-only and adaptive each reported 99 continuous positions out of 100 original decisions and 108 out of 109 extended decisions.

Uncertainty is a provisional engineering indicator, not calibrated covariance. Adaptive clean replay withheld orientation on **31** original and **50** extended decisions due to its orientation uncertainty limit; one extended decision selected an eligible IMU orientation alternative, leaving 60/109 adaptive orientations versus 59/109 LiDAR-only. No recorded position-uncertainty rejections occurred in adaptive clean runs. All counts, including other schedules, are in the JSON. When a LiDAR measurement triggers an alternative IMU orientation and then reanchors the estimator in the same decision, the prior prediction age is unavailable in the published state; the report does not treat that age as zero.

Clean processing median/p95, in milliseconds, was **0.05/0.07 GPS-only, 11.22/13.13 LiDAR-only and 11.38/13.76 adaptive** for the original mission, and **0.04/0.07, 12.25/20.79 and 12.52/22.56** for the extended mission. Timing covers engine processing, including each arm's odometry and IMU work, but not input acquisition, failure injection or health assessment. These are single-run figures and GPS-only still runs the disabled paths. No recorded trajectory RMSE is calculated: simulated GPS is reference-derived, physical origin/frame alignment is unverified, and independent LiDAR segments cannot be merged fairly. Prior conditional reference studies remain separate historical results.

## Controlled synthetic mission

The independent 81-decision synthetic mission supplies controlled exact local LiDAR poses, known global motion, compatible co-located sensor origins, noisy GPS with a known rigid frame transform, and an explicitly initialized IMU translation state. Sensor scores use a prescribed 0.4 s recovery ramp rather than the recorded health monitor. It exercises individual outages, simultaneous outages and restoration. It is a controlled interface experiment, not a performance comparison on real sensor data.

| Arm | Position available | Orientation available | Continuous position | Median / p95 engine time (ms) |
| --- | ---: | ---: | ---: | ---: |
| GPS-only | 67/81 | 0/81 | 0 | 0.022 / 0.033 |
| LiDAR-only | 67/81 | 67/81 | 64 | 0.121 / 0.205 |
| Adaptive | 74/81 | 72/81 | 69 | 0.415 / 0.617 |

Adaptive achieved alignment and bounded corrections, transitioned from LiDAR to **five IMU translation predictions** (maximum horizon **0.5 s**), then GPS-only, then unavailable. All sensors were unavailable over `[5.4,5.8)` s and the output abstained; restored LiDAR created a new segment with no cross-gap continuity. No synthetic uncertainty-limit rejection occurred. Within each same segment the correction change was bounded by 0.05 m per GPS measurement; the test also checks the prescribed recovery ramp and that retained GPS does not repeatedly update it.

The synthetic comparisons use the known transform and segment origins only for scoring, and GPS is scored at its original measurement timestamp. Adaptive position RMSE was **0.01262 m** in segment 0 (35 positions, including five predictions), **0 m** in segment 1 (15), **0.00308 m** in segment 2 (22), and **0.00981 m** for its two GPS-frame positions. GPS-only RMSE at its measurement times was **0.02164 m** over 67 positions. LiDAR-only RMSE was zero in all three segments because the synthetic LiDAR poses are exact by construction. Counts and errors are not pooled across frames or different position timestamps; these measurements do not establish comparative real-world accuracy.

The synthetic run exposed a discontinuity defect: a previously accumulated GPS correction was dropped when an IMU prediction took over in the same LiDAR segment. The engine now retains that offset for compatible IMU translation. A fresh GPS correction update is attributed to GPS; an older retained correction is named in provenance without presenting GPS as a currently active source. A regression verifies the offset, five bounded predictions, source attribution, total-failure abstention and segment reset.

Recorded origin calibration, reference frame/timing semantics, IMU translation initialization, uncertainty calibration and operational accuracy remain unresolved. The synthetic exercise assumes idealized poses and supplied initial velocity/gravity; it cannot close those limitations.
