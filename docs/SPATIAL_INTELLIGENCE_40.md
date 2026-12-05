# Step 40 navigation and spatial intelligence

## Continuation checkpoint

- Recovered baseline `d6a889c` with a clean working tree. The preceding dashboard checkpoint recorded 680 Python and 24 frontend tests.
- Phase 40A reproduces Step 37D, isolates sensor-density and registration effects, evaluates causal priors and checks both recordings against their existing frame constraints. It must pass regression verification before Phase 40B.
- Phase 40B will publish bounded, frame-bound samples through the single-owner runtime and render separate evidence and scenario views. Test current-only geometry, restart invalidation, continuity, resource bounds and unknown return status before browser verification.

## Phase 40A verified milestone

The full Step 37D baseline reproduced 6.588 m position RMSE, 9.281 m maximum and 329 orientation-unavailable decisions. The dense point-to-plane runtime reduced position RMSE to 0.805 m and maximum error to 1.308 m on the same first-segment 420 positions. Orientation unavailability fell to 238/501. All 14 integration checks passed in both runs, including 20/20 total-outage abstentions, automatic GPS-loss return intent and zero unsupported clearance. The 683-test Python regression suite passed before Phase 40B.

The Step 37 sampler has co-located, axis-aligned sensor origins and exact synchronous LiDAR decisions. Current-to-previous source/target transforms compose into the initial LiDAR frame. The metric comparison uses only the simulator's known first-pose gauge in the evaluator, with no trajectory fitting. No truth or evaluation transforms enter the estimator. Metrics exclude unaligned later segments from the error comparison and include them in the availability denominator.

| Original seed, 501 decisions | Baseline | Dense point-to-plane |
| --- | ---: | ---: |
| Position availability | 480 | 480 |
| Paired position RMSE, 420 poses | 6.588 m | 0.805 m |
| Maximum position error | 9.281 m | 1.308 m |
| Error at last comparable position | 7.008 m | 1.308 m |
| Position within provisional bound | 17/420 | 420/420 |
| Orientation availability | 172 | 263 |
| Paired orientation RMSE, common 102 poses across diagnostic arms | 0.0571 rad | 0.0715 rad |
| Full first-segment orientation RMSE | 0.0601 rad (112) | 0.1013 rad (203) |
| Orientation within provisional bound | 112/112 | 203/203 |
| Person error on paired optical observations | 0.347 m (30) | 0.025 m (30) |
| Fire error on paired optical observations | 0.351 m (30) | 0.025 m (30) |
| Full person / fire optical RMSE | 0.347 / 0.351 m (30 / 30) | 0.431 / 0.627 m (38 / 44) |
| Full demo wall time | 21.16 s | 24.21 s |

The candidate uses up to 864 modeled beams per scan, 0.15 m voxels, a 0.65 m normal neighborhood, and a normalized minimum-to-maximum singular value ratio of 0.03. The minimum observed accepted ratio was 0.102 in the original seed. Increasing density with the original point-to-point objective reached 4.686 m RMSE. Gyro alone at the original density reached 6.601 m. The dense candidate's normal residual was 0.020 m median and the Euclidean residual was 0.094 m median. The sparse baseline accepted the same 478 registrations at a 0.074 m median Euclidean residual despite much larger drift. This supports tangential correspondence aliasing and cumulative frame-to-frame bias as the dominant measured problem. The existing angular limit was unchanged. Angular growth uses the gated normal residual for point-to-plane registration. The wider availability includes later views with higher error. Uncertainty coverage on this scripted route is a diagnostic.

Seed 2027 repeated the original route with new sensor noise. Position RMSE changed from 6.585 m to 0.813 m on the same 420 poses, with 172 versus 263 total orientation decisions. The second seed's paired orientation RMSE changed from 0.0601 to 0.0753 rad. A separate trajectory remains to be evaluated. Candidate plus gyro was nearly identical to the candidate. Candidate plus co-located GPS accepted zero alignments. It encountered geometric and residual rejection, so GPS correction remains disabled. Moving initialization accepted no windows. With a simulator-nominal bias prior, the standalone stationary initializer accepted an anchor at 8.6 s. Withholding subsequent LiDAR from its predictor produced five causal predictions at 100–500 ms with 0.241–0.261 m absolute position error and roughly 0.094 rad orientation error. At 600 ms the predictor expired and supplied neither estimate. That single-window probe did not justify enabling translation on the integrated mission.

Recorded Newer College runs completed all 100 and 109 ticks, with 100 and 109 available positions and 69 and 60 orientations. They used their existing point-to-point defaults and recorded clock conventions. The original GPS input remains reference-derived simulation. The extended recording has no GPS. Neither recording has an independently verified pose reference in the estimator's frame. The paired evaluation and holdout are available as [machine-readable results](NAVIGATION_40_RESULTS.json).

## Phase 40B verified milestone

The map displays the published platform pose, bounded trajectory and cache links, assessed return candidates, provenance, observed scan returns and uncertainty. A scan is sampled only on assessment to a maximum of 1,024 nonzero finite points. If a compatible LiDAR pose exists, the scan is transformed with that exact pose. An eligible unlocalized scan has its own sensor-local view. Earlier live-clock samples can persist for up to 1.2 s with an explicit timestamp and age. New discontinuities, loss of scan eligibility, terminal states, clock changes and transport failure invalidate incompatible overlays. Routes and ray displays require a current assessment. The shown ray cells are sampled evidence, separate from independent spatial coverage and flight clearance.

The optional configured facility view shows the initial simulator geometry in facility coordinates. It never shares a viewport with estimated pose, incidents or return routes. The estimated view can show active localized optical proxies and their uncertainty only with compatible current spatial evidence. The application keeps unlocalized warnings in the incident feed. Spatial gas or thermal extents require independently supported extents from the route assessment. The default simulator has no such extents or supported clearance.

Three.js **0.183.2**, React Three Fiber **9.8.2** and `@types/three` **0.183.1** are pinned locally. OrbitControls comes from Three.js. The lazy renderer bundle was about 910 kB minified and 242 kB gzip. Edge rendered the simulated drone, scan and localized incidents in both 2D and WebGL. Dragging changed the orbit viewpoint. Edge's DevTools overlay sampled roughly 5.8–8.6 compositor FPS through paused demand rendering and one short interaction, with 11.9 MB GPU memory reported by the overlay. Device-wide NVIDIA readings before and during the browser check were 502 and 548 MiB and include all processes. The Windows helper lost verified URL context before a paced browser run. These are spot readings, and sustained interactive FPS and attributable VRAM remain open.

| Short unpaced HTTP replay | Median poll | P95 assessment | Scan points at most | Throughput incl. startup | Sampled backend working set |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original Newer College | 6.11 kB | 36.29 kB | 1,024 | 0.54× | 101 MiB |
| Extended Newer College | 5.87 kB | 36.43 kB | 1,024 | 0.97× | 105 MiB |
| Industrial demo | 15.69 kB | 45.80 kB | 574 | 2.06× | 110 MiB |

The HTTP samples covered 35 polls and five assessments per mission. The TypeScript client validated all captured packets. Checks exercised return controls, restart state, bounded scan payloads, exact timestamps and incompatible frame rejection. The timings include serialized HTTP, acquisition, processing and due assessments, with startup included in the throughput denominator. [Reproduction commands](SETUP.md)

Final verification passed 685 Python tests and 28 frontend tests, TypeScript, the production build, pip check and Git whitespace checks.

## Paused assessment integration correction

At 36.300 s, resuming and polling before the next deadline previously prepared 36.400 s inside the runtime. The pacing controller continued to display 36.300 s. It correctly refused to use the newer sample for an assessment, while the forced command returned null and the browser showed no reply near the button. Automatic assessments are cadence-limited. A previously approved report cannot remain current when mission, clock, timestamp or assessment revision changes.

The simulator exposes the exact next LiDAR decision timestamp, including scheduled outages. Playback waits before processing that sample, so the paused published sample remains the runtime's live sample. The forced command can assess it repeatedly without advancing the mission. Sources without an exact schedule retain staged isolation and report why a manual assessment is unavailable. The browser shows pending, success or error beside the control and keeps awaiting, assessed unknown, blocked, rejected and alternative outcomes distinct.

At 36.300 s, GPS loss activated return intent. Position uncertainty was **3.240 m**, beyond the **2.0 m** return-planner limit. The backend rejected the candidate with `current_uncertainty_unacceptable`, returned no waypoints, and gave the route validator's `unknown` outcome with `route_missing_or_degenerate`. Alternative search did not run. Current orientation was withheld by its uncertainty gate. The 583 eligible LiDAR returns remained available in **Sensor-local scan**. The estimated world view withheld the points and incident markers. During normal operation, markers also require a current assessment and an active incident with exact-time compatible localization. Historical and unlocalized warnings remain in the incident feed.

Run the exact loopback regression from Windows CMD.

```cmd
.conda-env\python.exe -B scripts\evaluate_spatial_dashboard_40.py --paused-assessment
```

The script resumes and polls before the next deadline, pauses at 36.300 s, and issues two compact and one full forced assessment. All three preserve the mission clock, timestamp, decision count and revision. The actual compact packet was also validated and rendered through the frontend spatial component. For an interactive check, launch the dashboard, choose **Industrial disaster demo**, pause just before 36.300 s, use **Single step** to reach it, then select **Assess current tick** in **Spatial intelligence**. The time should remain 36.300 s, the route card should show the rejection and the sensor-local view should display the returns. Final checks passed 687 Python and 30 frontend tests, the production build, pip check and Git whitespace checks.

### Pending manual checks for Step 44

- Complete navigation outage in the simulator.
- Recovery and continuity segment transitions in the simulator.
- Original recorded navigation visualization.
- Extended recorded navigation visualization.
