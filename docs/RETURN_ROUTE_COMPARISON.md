# Step 33D.2 comparative return-route evaluation

The naïve baseline reported 773 complete candidates across 836 recorded ticks. Of those, 275 used links across incompatible frames, origins or segments. The continuity-aware planner returned 498 complete candidates, 254 partial candidates and 84 rejections. Recorded validation classified 1,574 segments as blocked and 1,660 as unknown. No recorded segments qualified as provisionally clear. The controlled corridor had zero false clearances across 18 segment checks.

## Reproduction and scope

Run `.\.conda-env\python.exe -B scripts/evaluate_return_routes.py` from the repository root. The script writes per-tick results, per-phase summaries, cache snapshots and synthetic results to JSON. The plots show recorded cache edges in separate native frames and the status of both synthetic route segments. [Results JSON](RETURN_ROUTE_COMPARISON_RESULTS.json) · [Recorded trajectories](../outputs/return_routes_recorded.png) · [Synthetic cases](../outputs/return_routes_synthetic.png)

Each run processes one monitored observation through adaptive navigation and feeds that decision once to `ReturnRouteRequests`, the sole cache writer. Every tick requests a manual candidate so the three approaches can be compared at the same time. Any coincident automatic GPS request is recorded separately. The naïve baseline reverses the same sampled points and starts at the current position if it was skipped. It ignores predecessor and localization checks. The continuity-aware arm uses the live planner with the beginning of each replay as the confirmed mission-start anchor. The evidence-aware arm validates the same candidate with the current scan, matching health and published pose when available.

GPS, LiDAR and simultaneous GPS/LiDAR/IMU failure schedules remove the applicable inputs over mission-relative `[2, 4)` seconds. Normal recovery resumes at 4 s. Clean runs use the same phase boundaries. The original replay has simulated GPS. The extended replay starts without GPS, so its GPS-loss control injects nothing and each extended run counts its initial automatic event as startup absence. The original replay reports one loss after healthy operation in each of the GPS-loss and simultaneous-loss schedules. During GPS-only loss, GPS was ineligible for all 20 window ticks and eligible again on 58 of 60 post-window ticks. The recorded runs use the existing conservative adaptive-navigation defaults.

## Recorded routes

Route counts are complete / partial / rejected. A complete candidate can be a single point at the anchor with zero distance. Spatial validation reports such a request as unknown and produces zero segments. A rejected candidate also produces zero segments.

| Replay | Schedule | Naïve C/P/R | Naïve incompatible | Continuity-aware C/P/R | Peak cached waypoints | Position unavailable / discontinuous positions¹ |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Original | Clean | 100/0/0 | 0 | 100/0/0 | 10 | 0/0 |
| Original | GPS loss | 100/0/0 | 0 | 100/0/0 | 10 | 0/0 |
| Original | LiDAR loss | 100/0/0 | 80 | 20/59/21 | 19 | 0/22 |
| Original | Simultaneous loss | 79/0/21 | 59 | 20/59/21 | 8 | 21/1 |
| Extended | Clean | 109/0/0 | 0 | 109/0/0 | 12 | 0/0 |
| Extended | GPS absent control | 109/0/0 | 0 | 109/0/0 | 12 | 0/0 |
| Extended | LiDAR loss | 88/0/21 | 68 | 20/68/21 | 10 | 21/1 |
| Extended | Simultaneous loss | 88/0/21 | 68 | 20/68/21 | 10 | 21/1 |

¹ Discontinuous published positions exclude the first tick. The cache also records sampled path starts. Original LiDAR loss produced two frame/origin/segment changes and ten sampled starts following an explicit continuity break. Each simultaneous-loss run and the extended LiDAR-loss run had one new sampled start on recovery. No waypoint eviction occurred.

During all four LiDAR or simultaneous outages the continuity-aware planner rejected all 20 requests in the failure window and the first recovery request. Original LiDAR loss retained simulated GPS positions, whose timestamps failed the planner's current-position gate on those 21 ticks. The other three runs had no position on those ticks. The remaining recovery requests returned partial candidates to the new LiDAR segment anchor. In the original GPS-only outage, LiDAR continuity preserved all 20 complete candidates.

Distances are sums of local straight-line edges. Clean complete routes had median / P95 **0.269 / 0.470 m** in the original replay and **0.817 / 3.296 m** in the extended replay. The GPS-loss and GPS-absent controls had the same distances as their respective clean runs. After LiDAR or simultaneous failure, partial routes measured **0.132 / 0.238 m** in the original replay and **0.755 / 3.235 m** in the extended replay. The naïve baseline agrees with the planner on the distances of compatible complete paths. The JSON retains the naïve arithmetic for diagnosis and excludes paths with unsupported links from distance distributions.

## Recorded evidence and latency

| Replay | Schedule | Blocked / unknown requests | Blocked / unknown segments | Cache + naïve median/P95 (ms) | Cache + continuity median/P95 (ms) | Cache + planning + validation median/P95 (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Original | Clean | 68/32 | 256/259 | 0.024/0.035 | 0.051/0.077 | 4.723/8.938 |
| Original | GPS loss | 68/32 | 256/259 | 0.023/0.030 | 0.050/0.064 | 4.916/9.146 |
| Original | LiDAR loss | 77/23 | 216/0 | 0.032/0.040 | 0.043/0.059 | 4.213/7.800 |
| Original | Simultaneous loss | 77/23 | 216/0 | 0.025/0.031 | 0.042/0.053 | 4.080/7.745 |
| Extended | Clean | 58/51 | 192/420 | 0.024/0.029 | 0.051/0.070 | 3.366/5.627 |
| Extended | GPS absent control | 58/51 | 192/420 | 0.025/0.034 | 0.053/0.075 | 3.535/5.539 |
| Extended | LiDAR loss | 59/50 | 123/151 | 0.027/0.035 | 0.043/0.065 | 2.544/6.445 |
| Extended | Simultaneous loss | 59/50 | 123/151 | 0.026/0.039 | 0.041/0.066 | 2.439/6.571 |

Recorded blocking means a projected LiDAR return was within the uncertainty-inflated margin under the replay's frame convention. The recorded scenes lack independent obstacle truth, and near returns may include existing surfaces along the path. The runs supply zero obstacle coverage claims, hazard coverage claims or localized hazard zones. Recorded hazard and provisional-clear counts are both zero. Repeated route requests can recheck the same legs, so segment totals count classifications per request.

Timing comes from one run per schedule and includes scan-evidence construction in the validation column. The naïve column adds the measured shared-cache update to its reverse pass. The continuity column includes that update, GPS request handling and planning. The JSON also gives cache, validation and navigation processing times separately. Acquisition, health assessment, rendering and export fall outside these figures.

## Controlled spatial truth

All arms see the same two 1 m return segments, from x=2 m to x=1 m and then to x=0 m. The synthetic oracle specifies the obstacle or hazard intersection for each segment independently of the validator. Fresh full-volume coverage is supplied only in the controlled cases that model it. The paired clear and introduced-obstacle cases use identical cached geometry.

| Case | True issue | Near leg | Base leg |
| --- | --- | --- | --- |
| Clear | None | Provisionally clear | Provisionally clear |
| Introduced obstacle | Near leg | Blocked | Provisionally clear |
| Hazard zone | Base leg | Provisionally clear | Hazardous |
| Stale evidence | Near-leg obstacle | Unknown | Unknown |
| Incompatible localization | Near-leg obstacle | Unknown | Unknown |
| Conflicting scan IDs, far first | Near-leg obstacle | Blocked | Unknown |
| Conflicting scan IDs, near first | Near-leg obstacle | Blocked | Unknown |
| Missing coverage | None | Unknown | Unknown |
| Missing scan | Near-leg obstacle | Unknown | Unknown |

The validator reported **3 blocked, 1 hazardous, 10 unknown and 4 provisionally clear** segments. All seven segment checks with a known obstacle or hazard avoided false clearance, including four positive classifications and three abstentions. Each unvalidated candidate contains all seven of these unsafe segment instances across the nine cases. Those arms report historical candidates and make no clearance classifications. The duplicate-ID permutations returned identical validation reports.

The controlled geometry measures expected behavior with known evidence. Recorded scene coverage, obstacle truth, validated GPS alignment, recorded IMU translation and operational flight performance remain open.
