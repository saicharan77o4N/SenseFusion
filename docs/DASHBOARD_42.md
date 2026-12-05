# Step 42 performance and mission dashboard

Implementation and evaluation against the committed Step 41 checkout `0ced042`. The application remains a local replay and simulation prototype. [Usage and browser checklist](DASHBOARD_USER_GUIDE.md) · [Machine-readable measurements](DASHBOARD_42_RESULTS.json)

## Architecture decisions

| Step | Change and rationale |
| --- | --- |
| 42A | Hash contiguous camera samples by buffer view for the existing SHA-256 freeze checks. Reuse the validated serialized tick through the optimized fire controller and deserialize for consumers that need the full object. These changes reduce copy and serialization cost at existing evidence boundaries. Detector rates, preprocessing, model parameters and batch bounds retain their existing schedules. |
| 42B | React opts into a ticketed start or restart. Initialization and all mission mutations use the existing single owner. A separate compact read reports actual initialization stages while the owner is busy. Pending initialization blocks polls and competing commands. |
| 42C | Six workspaces share a single playback session. History lives in that session. Lightweight presentation choices survive page switches. Only the selected view mounts its expensive media and scene components. Diagnostics exposes technical records, action history and a bounded browser request timing window. |
| 42D | Fusion uses backend contributions and reasons. Numeric zero and missing support remain distinct. The view presents eligibility, availability, current and historical support, explicit supported negatives and separate inference. Coverage describes usable input. |
| 42E | Reconstruction starts with affected information and shows only the published estimate, uncertainty, provenance, age and validity conditions. Recovery steps reflect published delivery, freshness, reliability, recalibration state and the fusion gate. Missing recalibration metadata remains unreported. |
| 42F | Brighter map geometry, oriented markers where supported, distinct uncertainty and route layers and explicit fit controls. The lazy renderer uses Three.js directly and splits its shader dependency. Client-only scan retention stays within one compatible clock, frame, origin and segment. |
| 42G | Native and analyzed views retain their existing distinct clocks and evidence bindings. Mode, fitting and overlays are available on the pair, with individual fullscreen fitting and overlays where applicable. Decoders and JPEG requests follow page visibility. |
| 42H | Semantic rescue summaries preserve priority, evidence and raw identity. Unknown information has its own area. Similar unlocalized occurrences group in presentation only. The exact assessment supports read-only overflow pages. |
| 42I | The shared toolbar is mounted on every page and inside fullscreen. Native fullscreen keeps the same visualization instance. The accessible maximized fallback supports Escape and restores focus. Charts preserve gaps and exact source/decision time. |
| 42J | Tests cover the shared controls, ticket lifecycle, evidence states, camera identity and compatible accumulation. The evaluator compares recorded replay profiles, startup, JavaScript sizes and default simulation evidence. |

### Startup transport

The existing origin and command validation applies. A React `POST /api/command` with a `start` or `restart` body can supply `X-SenseFusion-Initialization` with a 1–64 character request ID and `X-SenseFusion-Clock` with the expected old clock (omit when idle). HTTP 202 returns `{initialization: {id, state, stage, elapsed_ms, error}}`. The latest ticket lives in memory. A repeat of its ID and original parameters receives the same ticket. Competing and ordinary mutations return 409 while a ticket loads. Expected clock validation happens on the owner before execution. The unchanged synchronous command path serves existing clients and the classic dashboard.

`GET /api/initialization` and the static mission catalog remain available during startup. React checks that read after a lost command response and reconciles the owner through read-only status when the ticket becomes ready or fails. New playback polls start only after reconciliation and according to the requested playback state. A start requested paused publishes zero decisions. The stage labels come from actual recording and detector initialization calls. The latest stage can remain visible throughout one long detector load. Retry can proceed once the prior operation finishes. A blocked native library call has no safe cancellation mechanism on the owner.

### Spatial and incident evidence limits

The latest eligible scan and up to four historical scan records spanning at most 3.5 seconds use compatible published pose and orientation. Historical display points have a 2,048-point cap. A gap, invalid pose, or clock/frame/origin/segment change discards incompatible history. Sensor-local geometry stays sensor-local. Facility reference uses existing scenario objects and an explicit reference view. Neither scan retention nor reference geometry is used by the navigation estimator, localization, obstacle checks or return validation.

Incident category summaries distinguish current support, older evidence, inference and unknowns, with separate localized and unlocalized counts. Report entries and unique track IDs are displayed separately. Clusters of acoustic or fire reports remain presentation groups. Association, lifecycle, resolution and route inputs use the same tracking engine. Compatibility checks require the saved report’s clock, exact timestamp and revision. Up to 24 priority rows travel per first page or additional read. The service retains one same-clock overflow report. A replaced report can be reassessed from pause. The underlying evidence source still applies its existing bounded tracking policy.

## Reproduction

Run from `C:\Users\konet\SenseFusion` in Windows CMD, with the existing local recordings, weights, locked frontend dependencies and FireWatch overlay. The evaluation uses ignored output paths to export the committed tree and hard-link shared inputs. The report records data and settings actually observed.

```cmd
.conda-env\python.exe -B -m unittest discover -s tests -q
.conda-env\python.exe -m pip check
npm.cmd --prefix dashboard\frontend test
npm.cmd --prefix dashboard\frontend run build
.conda-env\python.exe -B scripts\evaluate_dashboard_42.py --overlay outputs\firewatch-ort132\candidate_local --recorded --slow-startup --simulation --output outputs\step42-review.json
.conda-env\python.exe -B scripts\evaluate_spatial_dashboard_40.py --paused-assessment
.conda-env\python.exe -B scripts\evaluate_interactive_failures_41.py --output outputs\step42-interactive-failures.json
git --no-pager diff --check
git status --short
```

The evaluator reuses the four `step42-*` profiles in `outputs\firewatch-throughput` and the exported baseline profile directory if already present. Archive or rename previous profiles at both locations before collecting a new paired measurement. Use the already prepared `candidate` directory instead of `candidate_local` where that is the accessible copy of the same pinned overlay. `--recorded` runs missing full profiles. `--slow-startup` adds an explicit 31-second fixture to the real HTTP owner and client transport test. `--simulation` compares every default demo decision directly with Step 41.

## Full recorded replay

The measured workload was 185.602 seconds and 5,564 decisions per pass. Four OpenCV threads, CUDA FireWatch, compact loopback requests and the existing detector cadence were used. The profile clocks start after model initialization and a one-tick warmup on a separate mission. Unpaced and paced runs were sequential workstation observations. Other desktop activity, CPU clocks and thermals varied. The paired numbers measure delivered performance under the observed load, including those differences.

| Result | Step 39A.6 reference | Step 41 | Step 42 |
| --- | ---: | ---: | ---: |
| Unpaced throughput | 0.841× | 0.884× | 0.958× |
| Paced throughput at requested 1× | 0.755× | 0.628× | 0.782× |
| Paced response evidence lag P95 | 57.13 s | 101.94 s | 48.12 s |
| Paced poll RTT P95 |  | 147.08 ms | 111.00 ms |
| Paced response size P95, compact polls and reports |  | 1,323 B | 1,340 B |
| Unpaced working-set peak |  | 2.28 GiB | 2.28 GiB |
| Paced device VRAM peak |  | 3.30 GiB | 2.60 GiB |

The unpaced pass finished in 193.71 s versus 209.92 s, a throughput increase of about 8.4%. The observed paced increase was 24.5% and lag P95 fell by 53.82 s. The 1.2× unpaced and 0.99× paced targets remain open. Device-wide VRAM and utilization include other processes. Step 42 CUDA passes sampled median GPU utilization of 7% unpaced and 6% paced. The profiles retained 239 CUDA computation nodes; sampled utilization cannot attribute work to an individual model. CPU process samples include multiple threads and may exceed 100%. Native playback remains independent of inference.

The Step 42 paced detector P95 times were 27.06 ms FireWatch, 22.81 ms YOLO, 5.71 ms thermal, 4.21 ms YAMNet and 80.87 ms AST. The profiling timeline also isolates decoder, acquisition, freeze hash, sensor health, incident assessment, response encoding and wait time. For the less variable unpaced comparison, freeze/hash P95 declined from 5.22 to 3.38 ms and sensor health P95 from 7.64 to 5.68 ms. AST remains a leading synchronous spike. The full profiles have identical 371 FireWatch detection-frame records and component counts of 927 YOLO, 371 FireWatch, 928 thermal, 370 YAMNet and 181 AST. Those counts verify the observed schedules. The replay does not supply labeled coverage for positive fire-class parity or a matched recall study of reduced schedules.

The retained optimization is exact buffer reuse and bounded existing scheduling. Reduced or adaptive inference rates, approximate image fingerprints and parallel detector execution were left as future candidates. A reduced rate requires event recall, timing and uncertainty comparisons. Full CPU replay remains the deployment fallback. This step measured CPU startup and exercised recorded CPU controls, with full sustained throughput measured on CUDA.

### Client performance and final stabilization

The previous Map3D chunk was 910.44 kB. The lazy renderer and shader chunks now total 537.93 kB before gzip (`322.11 kB` `Map3D` and `215.82 kB` `MapShaders`), a reduction of about 41%. Recharts remains a separate lazy chunk (`351.40 kB`), and the production build completes without the former size warning.

Final UI stabilization resolved playback-induced panel instability and fullscreen edge cases:
- Keyed `Map2D` and `Map3D` by coordinate layer (`displayedSource`) rather than continuity-segment `frameKey`, preventing canvas/WebGL teardown and camera resets across segment transitions.
- Moved `Map2D` `ResizeObserver` and `wheel` listener setup to mount-only refs, and added one-time initial-geometry framing in `Map3D` that respects user orbit/zoom.
- Stabilized `presentIncidents` group keys in `incidents.ts` using intrinsic row state so expanded Rescue groups remain open across assessment-to-later-tick transitions.
- Added a 400 ms timeout fallback to `enterVisualization` in `fullscreen.ts` and separated `expanded` vs `mode` effect dependencies in `VisualizationFrame.tsx` so restricted webviews fall back cleanly to `.expanded-visual.maximized` with shared `MissionToolbar` controls.
- Standardized fixed-height evidence/notice/fault/caption slots, consistent 2D/3D map hint lines, CSS grid `.fusion-nodes`, dark thin scrollbars, and `tabular-nums` across telemetry and timers.

Browser verification confirmed 0 px bounding-box shifts during continuous `Mission Overview` playback, stable 3D orbit across ticks, thermal fault/recovery stepping, persistent expanded Rescue groups across steps, `Recorded fire perception` native and analyzed camera modes, and shared playback controls inside maximized fullscreen on the 2D/3D map, trend plot, camera pair, and individual RGB/thermal panels. Native browser `:fullscreen` did not engage inside the embedded Chromium webview (which exercised the maximized fallback instead); sustained compositor timing, browser GPU memory attribution, and the four deferred Step 40 navigation checks remain open for Step 44.

### Dashboard launch and continuation

Launch from `C:\Users\konet\SenseFusion` in Windows CMD:

```cmd
.conda-env\python.exe -B -m dashboard.server --port 8765 --optimized-playback --opencv-threads 4
```

For the local FireWatch CUDA candidate overlay:

```cmd
.conda-env\python.exe -B scripts\run_firewatch_candidate.py --overlay outputs\firewatch-ort132\candidate_local dashboard --port 8766 --optimized-playback --opencv-threads 4
```

**Step 42 status**: Complete within prototype scope.
**Continuation checkpoint (Step 43)**: Baseline `e222021`, with the subsequent playback dock refinement left uncommitted for review. The four Step 40 manual navigation checks remain reserved for Step 44.

### Playback dock refinement

The shared playback controls now appear in a persistent bottom dock, with a read-only progress indicator and elapsed and available duration. Expanded visualizations use the same controller and a matching toolbar; the covered dock is inert while a visualization is expanded. The map header and route assessment card both invoke the existing current-tick assessment. No seeking or backend behavior was added.

On this refinement, 700 Python tests, 45 frontend tests, the TypeScript production build, pip check, the paused-assessment evaluator and the Step 41 fault evaluator passed. The latter wrote separate results to `outputs/step41-dock-review.json`. The local server started on port 8773. Browser access was unavailable in this session, so dock layout, fullscreen interaction and focus restoration require a fresh manual browser check; the earlier browser observations above refer to the preceding baseline. Existing performance limitations and the four Step 44 checks remain open.
