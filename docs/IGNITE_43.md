# Step 43 · IGNITE adaptive drone intelligence

Select **IGNITE — Hybrid fire-response drone**. The mission combines recorded Flight 0001 RGB and thermal observations with independently simulated LiDAR, IMU, GPS and a simulated facility. The camera motion probe established trackable features but did not validate a metric trajectory or usable scene geometry. The simulated map depicts the facility scenario. IGNITE incident observations have no metric location.

The prepared clip covers original seconds 410–485. RGB is 1920 × 1080 at 30 fps. The source samples RGB on the 10 Hz decision clock using sequential decoding, then applies the existing detector throttles. Thermal uses the 75 aligned original 640 × 512 uint16 TIFFs, with first and last source times 0.043835616 s and 74.212785388 s. The display comes from the latest eligible TIFF. The sample-held thermal MP4 remains a preparation artifact. The runtime retains manifest identities, source timestamps and age. Sources and attribution are available in the [IGNITE project](https://github.com/Ding-Research-Lab/IGNITE) and [dataset card](https://huggingface.co/datasets/Kyoma001/IGNITE-fire-dataset).

All 75 original TIFFs decoded and carried the expected FLIR normalized 16-bit TLinear gain metadata. The adapter uses the authors' Celsius formula, DN × 0.04 − 273.15, and the shared radiometric detector at the dataset's 80 °C threshold. This is a dataset conversion with no independent instrument calibration or pixel registration validation. Missing conversion metadata withholds radiometric inference. TIFF pixels are held between arrivals and are processed once per eligible source identity. Thermal freshness and recovery gap tolerate 1.5 s, compared with the measured maximum 1.0023 s interval. The existing recovery count and healthy-time requirements still apply.

## Perception and navigation

The mission uses the existing Ultralytics YOLO11n COCO person target and FireWatch YOLO11s v0.1.0 smoke and fire detector. The default FireWatch backend is OpenCV CPU. The optional ONNX Runtime backend is passed through from the server. The person model uses its configured PyTorch CUDA path with CPU fallback. Both weights retain the existing checksum validation. Fine-tuning, training time and token usage are inapplicable. Device VRAM and utilization were not measured during the integrated run.

The single-owner runtime applies scheduled and manual delivery faults before the models. Camera components feed the shared sensor health, reliability, recovery, fusion, missing-information and rescue tracking engines. Positive reports retain source time, model confidence when available, and provenance. A detector's empty result does not establish absence. Detector outputs and incident tracks have no ground-truth labels for this clip. Frame-bound overlays use the same measured frame identity. Simulated navigation uses its existing dense LiDAR profile. GPS loss drives return intent. GPS-to-LiDAR alignment and IMU-assisted ICP retain their existing disabled defaults. Healthy GPS therefore need not produce a GPS-assisted mode when an eligible local LiDAR estimate exists.

## Integrated runs before detection screening

Both integrated local runs used four OpenCV threads and published 751 decisions with matching evidence counts. Unpaced in-process stepping took 69.36 s and 88.24 s (1.081× and 0.850×). Step P95 was 325.70 ms and 476.32 ms. Startup took 2.71 s and 2.38 s. The repeat overlapped regression work. These timings exclude HTTP, browser rendering and JPEG encoding. The prior 274.26 s result used the preliminary preview.

| Observation | Result |
| --- | --- |
| Raw model candidates across the run | 179 person, 32 smoke, 22 fire |
| Distinct TIFF detector executions | 67 of 75, with eight source samples withheld during the outage |
| Decisions with eligible visual support | 584 adaptive, 447 with RGB only |
| Position availability | 670 adaptive decisions, 421 decisions with eligible GPS for the fixed baseline |
| Dual-camera outage | Both streams withheld and visual fusion abstained on all 20 decisions |
| GPS and LiDAR outage | Navigation unavailable from 40.0 through 48.0 s, with LiDAR-only in a new segment at 48.1 s |

The fixed comparison filters the same faulted perception evidence to RGB and uses GPS eligibility as the availability criterion for an independent fixed GPS readout. It measures availability on matched decisions. It does not compare localization error across the unaligned GPS and LiDAR frames or compare model accuracy. Playback reported 2.54 m position uncertainty at 27 s, 3.20 m at 36 s and 1.16 m at 65 s.

Each scheduled fault first appeared at its specified start decision. RGB restored delivery at 30.0 s and completed recovery at 30.5 s. Thermal delivered a fresh post-outage TIFF at 36.2 s and completed recovery at 38.2 s. LiDAR delivered at 48.0 s and its health gate reported restored at 48.2 s. GPS delivered at 60.0 s and its health gate reported restored at 61.0 s. IMU remained available. The first thermal delivery was published at 0.1 s.

The historical return window retained the existing GPS-loss request. At 75 s the recordings ended and the current assessment returned a partial candidate with unknown status, no eligible LiDAR evidence for validation, and incomplete obstacle and hazard coverage. No candidate was selected. The main mission therefore ends without movement. Select **Simulated return validation · surveyed corridor** to exercise the real planner and validator with a fixture position instrument, simulation-local wall scan and separate controlled survey attestations. The accepted 6 m path appears at 6.0 seconds. Arrival is measured at 12.5 seconds, with a 0.05 m fixture position uncertainty. Use **Cancel virtual return** in Spatial Intelligence or disable LiDAR from Sensor Intelligence during execution to exercise cancellation and suspension. The survey and sensor inputs belong to this deterministic fixture.

## Launch and verify

From the repository root in CMD:

```cmd
set "SENSEFUSION_IGNITE_ROOT=C:\Users\konet\IGNITE"
npm.cmd --prefix dashboard\frontend run build
.conda-env\python.exe -B -m dashboard.server --port 8776 --optimized-playback --opencv-threads 4
```

The environment variable is optional when the dataset lives in the current user's IGNITE folder. Open `http://127.0.0.1:8776/`, select IGNITE and press Play. At 6.7 s and 9.2 s check that the aircraft boxes are absent. At 20.6 s verify RGB is withheld while thermal holds the most recent TIFF; check grouped outlines and fullscreen playback. At 28–30 s verify both cameras lose current support. Observe recovery through 38.2 s. In Spatial, verify position is withheld during 40–48 s and resumes in a new segment. At 66.5–66.6 s and 73 s check that the circular marker has no fire overlay. Pause during the 65–75 s window and assess the current tick. Verify the clock stays fixed and the default route remains ineligible. Resume and verify footage ends at 75 s. Switch to the separate return validation and inspect the green path, moving marker and terminal state. Restart and try Cancel or a LiDAR override while executing. Browser access was unavailable. The Step 42 sustained performance issues and four deferred Step 44 checks remain open.

## Final camera and detection corrections

During representative RGB review, person scores of 0.276 at 6.7 s and 0.301 at 9.2 s belonged to aircraft structure near the frame edges. IGNITE applies a 0.40 person threshold after inference. Fire uses 0.55 plus a compact red/orange circle check within the candidate crop. The full replay's 0.522 candidate at 66.5 s and 0.606 candidate at 73 s both depict the landing marker. Candidate scores and boxes remain available in published decision diagnostics. Admitted RGB candidates are unconfirmed. RGB and thermal share a clock with no verified pixel correspondence. The circularity heuristic and thresholds can discard genuine detections, and results are not ground-truth precision or recall. Smoke remained supported. Visible flames in the inspected 15 s frame did not yield a matching FireWatch fire box in the sample probe.

The original thermal hold was 1.5 s on the server and 0.5 s in the browser, shorter than the sample interval. The IGNITE camera path now uses the same thermal limit at both ends, retains compatible pixels during decoding and transient errors, cancels stale or failed-stream requests, and prefers the latest eligible RGB frame when encoding. Thermal overlays merge close regions into at most eight displayed groups and show labels as tooltips. Fusion still uses the original TIFF evidence. In a 51-step loopback comparison the display eligibility rule admitted 25 of 50 healthy thermal decisions before and 50 of 50 after. Both withheld the startup tick. RGB reported a current JPEG for 18 versus 21 decisions, and a cached eligible JPEG for 33 versus 30. Loopback step P95 was 405 ms and 365 ms in these short runs. Those are server response observations, without browser decode or compositor timing. IGNITE retains frame-bound JPEG presentation because independent native raw preview can run ahead of authoritative decisions and continue through input outages. RGB cadence remains limited by analysis and JPEG delivery.

The corrected 751-decision unpaced run took 65.58 s (1.144×) with 319.84 ms step P95. The earlier pre-screening runs measured 69.36–88.24 s. Workstation load varied, so these timings do not isolate a speedup from the camera changes. All raw candidate counts matched the earlier runs. Screening admitted 37 of 179 person candidates, 32 of 32 smoke candidates and zero of 22 fire candidates. The run recorded 543 observed and 6,967 unknown incident reports, which are decision-level reports rather than unique entities. Adaptive visual support changed from 584 to 361 decisions and RGB-only support from 447 to 201. The 67 TIFF executions, all 20 dual-camera abstentions, position availability counts and final return verdict were unchanged.

```cmd
.conda-env\python.exe -B scripts\evaluate_ignite_preview.py --output outputs\ignite43_screened.json
.conda-env\python.exe -B -m unittest discover -s tests -p test_virtual_return.py -v
```

## Footage transition and spatial evidence

At 75 seconds both recorded streams stop publishing measurements. The dashboard retains only the last eligible images from the same mission clock and displays them under **Recording ended — historical footage** with their source timestamps. The historical image lease is for display and carries no live overlays. If a camera was unavailable at the last decision, its panel reports that no eligible final frame was available. Stop, restart and mission switching invalidate the lease.

The default IGNITE replay completed with no eligible route. The final published evidence produced frozen RGB at 74.900 s and thermal at 74.212785388 s. The compact telemetry exposed 96 distinct recent observation entries and the historical images remained retrievable after completion. In Spatial Intelligence and Rescue Intelligence, opening a recorded event shows its source, timestamp and model confidence when available. This inspection leaves playback unchanged. IGNITE camera events have no map positions.

The surveyed-corridor validation retains an outbound track in solid cyan and measured return movement in dashed green, with a separate muted route proposal. Mission Overview and Spatial Intelligence show the same moving marker, remaining distance, progress and terminal result. The loopback verification received acceptance at 6 m, then completion at 0 m with 13 published positions in each track, including the shared turnaround point. Completion remained visible after playback ended. Cancellation and LiDAR-loss suspension passed service tests.

Localized incident markers still require the current assessment, compatible frame, origin and segment, and eligible observed location evidence. Fire uses orange, person blue and smoke a translucent grey marker. Current markers include uncertainty and evidence details. Earlier assessments remain available for historical inspection in Rescue. Grouped reports are summaries of evidence.

For this update, launch on port 8777 with the same server options above. Play IGNITE past 75 seconds and verify that both historical labels remain visible after completion. Switch to Spatial or Rescue and expand an observation while paused to check that the clock stays fixed. Restart to verify the historical images clear. Play the surveyed-corridor validation, inspect both tracks in Overview and Spatial, and repeat with cancellation or a LiDAR disable command. Use the industrial simulation to inspect current localized incident markers and historical Rescue evidence. Browser access was unavailable during this verification.

## Interactive demonstration

Start the dashboard on port 8778. Choose **IGNITE** and leave **Demo mode** set to **Interactive**. The mode is fixed for a run. To switch, stop and select **Automated Demo** before playing again. Automated Demo retains the original fault and return assessment windows. The evaluation script explicitly selects it, so the saved scheduled results remain comparable.

Play to about 3 seconds, then pause and use the five controls in Mission Overview. Inject RGB failure and use **Single step**. Inspect the thermal reliability and the difference between a surviving observation and an inference. Inject Thermal failure and step again to show visual abstention. Use **Restore all operator inputs** and resume for several seconds to let distinct samples pass recovery. While running, disable GPS to show the LiDAR position estimate and uncertainty, then disable LiDAR to show position withheld. Restore both and inspect the new continuity segment. IMU also supports disconnect and restore. Stop the run before switching modes. No degradation control is exposed because the operator API supports delivery interruption and restoration.

| Requirement | Implementation and source | Demonstration and evidence | Boundary |
| --- | --- | --- | --- |
| Detect missing or degraded inputs | Delivery gates in `src/simulation/sensors.py` and `src/runtime/ignite_source.py`, health in `src/sensor_health/monitor.py` and `src/simulation/navigation.py` | Queued RGB disable held the published timestamp. Single step at 3.1 s reported missing RGB. The same sequence works during playback for navigation. | Manual control tests actual delivery loss. Signal-quality indications depend on measured evidence. |
| Estimate remaining reliability | Existing camera scorer and navigation health. Overview renders published scores and eligibility in `FaultPanel.tsx`. | After RGB loss, the thermal reliability score was 1.00 and delivery stayed eligible. | Scores are heuristic. |
| Generate a temporary representation | Existing `src/fusion/missing.py` provides qualitative inference. Existing navigation provides a position estimate with eligible sources. | Smoke supported a combustion-environment inference at 3.0 s. GPS loss at 7.4 s retained a simulated LiDAR position estimate. | The smoke cue does not estimate gas concentration. A surviving thermal observation is a fallback, and a LiDAR estimate does not recreate GPS data. |
| Quantify uncertainty | Fusion support and existing navigation uncertainty, projected in `dashboard/visualization.py` and `dashboard/spatial.py`. | Smoke inference weight was 0.381. After GPS loss, position uncertainty was 0.885 m. After LiDAR loss, position was withheld. | The weight is uncalibrated. Unknown uncertainty stays visible as unknown. |
| Continue with provenance | The adaptive panel separates eligible observed support, earlier support, inference and withheld results. Camera provenance and historical leases remain separate. | Both cameras were unavailable at 3.2 s. No eligible visual contribution remained. GPS/LiDAR loss did not produce a current position. | No synthesized camera footage or metric placement of IGNITE incidents. |
| Recover and reassess returning inputs | `src/sensor_health/recovery.py` and shared navigation health use freshness, distinct samples and consistency before recovery completes. | Camera restoration started recovery at 3.3 s. Both camera factors reached 1.0 by 7.3 s. Restored GPS and LiDAR passed by 9.7 s. | IGNITE demonstrates reliability recovery and reintegration. It has no matched channels for numeric prediction recalibration, and neither instrument nor model calibration is claimed. |

Run `.conda-env\python.exe -B scripts\verify_ignite_interactive.py` for the complete local operator sequence and machine-readable results in `outputs/ignite_interactive_verification.json`. The run exercised paused requests, single-step publication, resumed playback and overlapping faults. Browser access was unavailable. Use the earlier footage checklist to check RGB smoothness, held thermal imagery, screened aircraft and landing-marker detections, thermal overlays and fullscreen. The four deferred Step 44 checks remain open.

## Detection windows and synchronized RGB presentation

Independent model probes used the original 1920 × 1080 RGB frames and the existing weights. The review windows were used to sample and score the results. The runtime rules use image content, model output and sensor eligibility throughout the clip.

| Reviewed evidence | Previous configuration | Current configuration |
| --- | --- | --- |
| Flame, 5–20 s | The 640 full view generated no matching box at its normal threshold in the sampled frames. A diagnostic threshold of 0.12 exposed weak boxes at 15 and 18 s. | FireWatch retains the full view and makes a second 640 pass on a central crop when the full view detects smoke. Visible flame boxes scored 0.225 at 14.5 s, 0.333 and 0.270 at 15 s, and 0.168 at 16 s. The sampled flame at 18 s remained below the 0.15 cropped threshold. |
| Smoke, 5–20 s | Full-view smoke worked, with 32 admissions across the automated run. | The same full-view smoke threshold admitted the same 32 boxes. Reviewed scores include 0.743 at 6 s and 0.625 at 19.5 s. |
| Person, 68–74 s | At 640 the reviewed person was missed. Full-view 1280 at 0.06 found small candidates around 68–71 s that would fail the prior 0.40 screening threshold. | The aircraft-excluding crop at 960 yielded 0.189 at 69 s and 0.172 at 70 s, compared with 0.086 and 0.098 for that crop at 1280. The automated run admitted six track-consistent candidate boxes from 68.0 to 71.2 s, with a 0.383 score at 71.2 s. Frames sampled at 73 and 74 s still missed the person. |
| Aircraft and landing marker | The full-view person model found false boxes on the aircraft, including 0.401 at 14 s and 0.516 at 68 s. The 73 s marker generated a 0.606 fire candidate. | The fixed crop omits the reviewed aircraft edges from person inference. Accepted person boxes use a 0.12 threshold inside the crop and are mapped back to source pixels. Late fire candidates, including the 73 s marker, were withheld by the full-view threshold and the circular-marker screen. |

The miss occurred in model inference and admission before fusion. Detector scheduling also matters. Automated Demo withholds RGB starting at 15 s, so it published the 14.5 s flame and could not publish the 15–16 s RGB results. Interactive mode keeps eligible RGB at these times unless the operator disconnects it. There is no new temporal filter or thermal corroboration requirement. Every admitted RGB result remains an unconfirmed candidate with a source timestamp and no metric location. The crop excludes some environmental pixels along with aircraft structure, the additional fire pass can miss flames without smoke, and a limited scene review gives no dataset-level accuracy estimate.

| Automated Demo, 751 decisions | Previous screened replay | Current replay |
| --- | ---: | ---: |
| Admitted RGB fire / smoke / person boxes | 0 / 32 / 37 | 3 / 32 / 10 |
| Decisions with adaptive / fixed RGB support | 361 / 201 | 343 / 174 |
| Decisions with adaptive position / fixed GPS eligibility | 670 / 421 | 670 / 421 |
| TIFF inferences / dual-camera abstentions | 67 / 20 | 67 / 20 |
| Unpaced wall time / mission throughput | 65.58 s / 1.144× | 106.89 s / 0.702× |
| Processing step P95 | 319.84 ms | 567.25 ms |

The measurements used the same local RTX 5050 Laptop GPU workstation, OpenCV CPU FireWatch and four OpenCV threads. The unpaced timer includes image acquisition, synchronous inference, simulation and decision processing. It excludes HTTP, JPEG delivery and browser work. The runs occurred under different workstation loads and do not isolate the added inference cost. Changing detector inputs and adding a fire pass can slow mission-time advancement. Navigation transitions, recovery decisions and the final blocked return matched the previous run. Box counts include repeated evidence and do not count people or fires.

A separate `--interactive` run with no operator faults published all 751 decisions and processed all 75 TIFFs. It admitted five flame boxes during 5–20 s at 14.5, 15.0, 16.0 and 17.5 s, and the same six person boxes from 68.0 to 71.2 s. The run measured 142.10 s, 0.528× and 813.69 ms step P95 while regression checks were running. No return was requested in this mode. A separate service run passed the interactive outage, abstention and recovery sequence.

The earlier RGB presentation waited for frame-bound JPEGs from the 10 Hz decision path. JPEG encoding, transfer and decoding were therefore additional constraints, and synchronous inference still governs decision delivery. The new RGB view privately decodes the prepared MP4 while running and presents only frames within 0.5 s of the latest published RGB source timestamp, allowing a microsecond for timestamp rounding. Playback rate correction is bounded, and seeks are reserved for larger drift with a cooldown. Overlay rendering requires matching movie and analyzed frame timestamps. The view falls back to frame-bound JPEGs when native presentation is ineligible or unsupported, during pause, and at the historical transition. Thermal still uses held TIFF images. The local RGB endpoint returned 200 for HEAD and 206 for a 1,024-byte range. Browser FPS, compositor smoothness, display drift and fullscreen behavior remain unmeasured because the browser access host was unavailable.

From the repository root in CMD, launch the updated build and reproduce the automated measurement:

```cmd
set "SENSEFUSION_IGNITE_ROOT=C:\Users\konet\IGNITE"
npm.cmd --prefix dashboard\frontend run build
.conda-env\python.exe -B -m dashboard.server --port 8779 --optimized-playback --opencv-threads 4
.conda-env\python.exe -B scripts\evaluate_ignite_preview.py --output outputs\ignite43_detection_final_screened.json
.conda-env\python.exe -B scripts\evaluate_ignite_preview.py --interactive --output outputs\ignite43_detection_final_interactive.json
```

Open `http://127.0.0.1:8779/` and use the default Interactive mode to observe 14.5–16 s and 68–71.2 s. The **Native RGB** readout reports presented frames per second and lag behind the published RGB timestamp. Toggle overlays and inspect paused frame-bound evidence. Repeat with RGB disconnect, recovery, restart and fullscreen. In Automated Demo, verify withheld RGB at 15 s and the frozen historical cameras at 75 s. The ignored output directory contains `ignite_window_review.jpg` and `ignite_window_screened.jpg` with raw comparison and screened results, and full-resolution examples such as `ignite_final_14.5s.jpg` and `ignite_final_70.0s.jpg`.

Verification passed 717 Python tests, 48 frontend tests, TypeScript and production build, dependency and Git whitespace checks, the Step 40 paused assessment, and the Step 41 loopback faults and 501-decision comparison against `cbdca69`. The largest numeric difference against that comparison was 9.71 × 10⁻¹⁴. Browser verification remains open.

## State-aware seeking and emergency return refinement

The shared dock seeks within 0–75 seconds in IGNITE. Click, release the drag handle, or complete a keyboard adjustment to submit one request. The mission owner processes every required decision in forward seeks. A backward seek opens a new clock and replays to the target with fresh sensor health, recovery, fusion, tracking and navigation. The owner reuses initialized detectors with separate per-run cadence state. The dashboard clears incompatible camera tokens, plot and map retention, evidence inspections and assessments on the restored decision. Automated faults still use their original exploration times. Seek requests preserve the running or paused state. A manual sensor or return command locks seeking for that run. Restart explicitly clears those commands. Seeking is unavailable during active return and on other sources.

The loopback verification sought forward to 28.000 s in 24.97 s wall time, with both cameras correctly unavailable, then sought backward to 12.000 s in 17.49 s on a fresh clock. The paused assessment stayed at 28.000 s. Seeking while running to the recording boundary took 47.47 s from 12.000 s. Both final eligible frames remained viewable after completion at source times 74.900 s RGB and 74.212785388 s thermal. These are full replay operations. Longer targets may take substantial wall time.

AI and Diagnostics show human presence, fire, smoke and heat hazards first for IGNITE. Model confidence, fused evidence strength, input coverage and uncertainty have separate labels. Audio, gas and air temperature are unconfigured for IGNITE and their conditions are grouped separately. The previous fire coverage of 0.50 arose from sharing the generic RGB-plus-audio configuration. IGNITE now expects RGB for fire coverage throughout the run, including during faults. Usable RGB can provide coverage of 1.00 even when no flame evidence is admitted. The RGB outage does not reduce the denominator. Smoke and TIFF hotspots remain separate conditions. Rescue shows the exact assessment time in mission-relative minutes, seconds and milliseconds, with evidence and provenance available to expand.

### Footage-driven simulated navigation

The profile samples the recording every 0.6 s. It excludes the reviewed aircraft edges, requires round-trip-consistent optical flow, fits a robust affine transform, and requires at least 35 inliers spread across six image cells and an inlier fraction of at least 0.45. Image translation drives relative motion at an assumed 0.009 simulated metres per pixel at 960 × 540, bounded to 0.12 m per sample. Relative image rotation guides yaw. Image scale contributes only a small relative vertical cue. Of 125 profile rows, 66 admitted motion and 59 were indeterminate, including the first frame. Indeterminate intervals hold the simulated pose and report unknown image motion. No interval passed the conservative low-motion gate. Scene depth, actual position, yaw and hovering remain unverified. Aircraft exclusions and distributed inliers reduce sensitivity to smoke and vegetation, with residual ambiguity in monocular motion.

The new deterministic navigation scene generates simulated GPS, LiDAR and IMU observations from simple test surfaces. The estimator still consumes only sensor evidence. The map defaults to estimated trajectories and current eligible navigation measurements. The optional reference layer depicts simulation geometry. Camera events have no metric location in this scene. The WebGL renderer, scene and orbit camera remain mounted through decision updates. Buffered line and point layers are reused, the grid keeps its framing, and compatible markers update in place. Loss of a frame-compatible scan or position still removes that evidence from the map.

At 75 s the configured emergency withholds RGB, thermal and GPS while allowing LiDAR and IMU to continue subject to their normal gates. The runtime requests and assesses return at the boundary. The automated mission rejected execution because the start was unreachable in the current continuity segment and the route validator had no eligible LiDAR evidence. The mission also lacks independent hazard coverage for clearance. The main mission ends at 75 s. The execution path uses the existing virtual route validator and reports remaining distance and estimated time only for an accepted route. The separate surveyed-corridor validation demonstrates travel, arrival, cancellation and suspension. At acceptance it estimates 6 s remaining for the 6 m route at 1 m/s. Its measured completion is at 12.5 s mission time. The timeline distinguishes exploration from return when a duration estimate exists.

### Measurements and check sequence

The local 751-decision automated run measured 95.27 s unpaced (0.787×) and 562.25 ms step P95, compared with 106.89 s (0.702×) and 567.25 ms in the prior run. Two older server listeners were idle or completed during the measurement. The model configurations and inference cadence stayed fixed. This comparison includes a different navigation scene and does not isolate runtime or GPU costs. Detections remained 3 fire, 32 smoke and 10 person admissions across the automated replay. Adaptive versus fixed RGB support remained 343 versus 174 decisions. Adaptive position was available on 670 decisions and fixed GPS was eligible on 420. There were 67 TIFF inferences and 20 dual-camera abstentions. An early native RGB reading in Edge showed 11.0 fps and 0.17 s behind the decision. This is a spot sample, not sustained playback throughput. No browser GPU-memory profile was recorded.

Edge verified click-to-seek while playing, drag-to-seek while paused, custom orbit through a forward seek into later playback, and the fixture's 3D return through 12.500 s arrival. A final review removed the mission-clock key that had recreated the map on rewinds. Sustained compositor behavior across all fault boundaries and the four deferred Step 44 checks remain open. The full verification passed 720 Python tests, 50 frontend tests, TypeScript, the production build, dependency and whitespace checks, Step 40 paused assessment, Step 41 loopback regression, and the IGNITE interactive sensor recovery sequence. Loopback results are under the ignored `outputs/` directory.

```cmd
set "SENSEFUSION_IGNITE_ROOT=C:\Users\konet\IGNITE"
npm.cmd --prefix dashboard\frontend run build
.conda-env\python.exe -B -m dashboard.server --port 8780 --optimized-playback --opencv-threads 4
.conda-env\python.exe -B scripts\evaluate_ignite_preview.py --output outputs\ignite43_refined_automated.json
```

1. Select **IGNITE**, switch to **Automated Demo**, and start. Pause, seek to 28 s, and check both withheld camera feeds. Click **Assess current situation** and compare the clock before and after. Drag back to 12 s and confirm the replay remains paused with the new clock and eligible frames. Focus the seek handle and use an arrow key to test release-to-commit behavior.
2. Open **Spatial Intelligence** and select **3D orbit**. Drag the viewpoint and check it while seeking and across the 40–48 s LiDAR outage. The scan can legitimately disappear when its evidence expires. Repeat in 2D and fullscreen. Check the 75 s transition in **Mission Overview** for the frozen cameras, GPS loss and rejected return with reasons.
3. Run **Interactive**, inject a fault, and verify that the dock explains the seek lockout. Restart to clear the commands. In AI and Diagnostics, expand **Not part of this mission** and compare fire input coverage during RGB delivery and loss. Check the **Native RGB** readout while playing to inspect local presentation rate and lag.
4. Select **Simulated return validation · surveyed corridor**. Observe the estimated duration change and the green travelled track. Repeat with cancellation and with LiDAR disabled during travel. The return phase has no historical IGNITE footage in this separate fixture.

## Final submission

This configuration supersedes the earlier experimental trajectory and 75-second terminal outcome above. The mission uses eleven configured waypoints and monotone Hermite interpolation. The resulting 51.175 m reference path is a simulation aligned to the footage's progression. LiDAR, IMU and GPS measurements come from the deterministic simulator. Independent estimation retains the normal uncertainty, orientation and continuity gates. The 2D and 3D maps share a scene projection with distinct estimated and reference views.

The scheduled emergency starts at 75 s. Delivery withholds RGB, thermal and GPS. LiDAR and IMU remain subject to standard eligibility. The final available frames are historical. Automated Demo rejects the autonomous return because of current localization uncertainty and the missing or degenerate eligible route. A separate configured reference journey runs at 1.7 m/s and ends at the first decision on or after its calculated arrival, 105.2 s. Reference completion is a simulation result. The surveyed-corridor validation retains the independently accepted execution path with eligible fixture evidence, including measured arrival, cancellation and suspension.

### AI-track checklist

| Item | Final value |
| --- | --- |
| Person model | **YOLO11n**, Ultralytics assets v8.3.0, COCO person class. Local Ultralytics 8.4.224 and PyTorch 2.15.0+cu132, CUDA when available. |
| Fire and smoke model | **FireWatch YOLO11s v0.1.0** (`beed9ae9d3cedf3101e73bdfda2b3772032f1e1a`), provider **leskoont / FireWatch**, D-Fire model provenance. Local ONNX inference through OpenCV 5.1.0 DNN CPU in the submission run. |
| Thermal and navigation | Deterministic threshold detector on the original radiometric TIFFs using dataset metadata. Existing LiDAR odometry and IMU/GPS fusion consume simulated sensor measurements. |
| Dataset | IGNITE Fire Dataset, Ding Research Lab, Flight 0001. Prepared 75 s RGB excerpt from source 410–485 s and 75 synchronized original radiometric TIFFs. The import smoke test used a 2 s excerpt from the same clip. Newer College belongs to a separate navigation experiment. |
| Training and fine-tuning | None for SenseFusion. Existing pretrained weights, 0 hours of project training or fine-tuning. Cache preparation runs inference only. |
| Runtime LLM | No LLM in the IGNITE runtime, 0 tokens. |
| Processing step | **34.26 ms P50, 46.08 ms P95** across 1,053 unpaced Automated Demo decisions. Local Python step wall time includes runtime processing. |
| End-to-end latency | Full sensor-to-render wall-clock latency was not measured. The browser readout measures painted frame rate and source-time lag relative to the latest published RGB decision. |
| Workstation and memory | RTX 5050 Laptop GPU, 8,151 MiB usable VRAM, driver 610.91, 23.64 GiB system RAM. Cached benchmark peak process working set 960.4 MiB. PyTorch allocator peaks 10.24 MiB allocated and 30 MiB reserved. Graphics, driver, and cold-inference memory are outside those allocator counters. |
| Adaptive versus fixed-modality | Matched 751 exploration/boundary decisions, **343 versus 174** visual-support decisions and **590 versus 420** position or fixed-GPS eligible decisions. Across the full 1,053 decisions, position availability was **744 versus 420**. Baselines use the same deliveries and fixed RGB or GPS eligibility. These counts measure availability. |
| Automated test count | **775 passing** from 724 Python and 51 frontend tests. TypeScript, production build and dependency checks passed. |

The final cached Automated Demo ran at **2.82×** unpaced during exploration and **2.95×** over the full mission. It used 300 person and 120 fire/smoke cached executions, ran distinct thermal inference on 67 TIFFs, and withheld visual support in all 20 dual-camera outage decisions. It retained 3 fire, 32 smoke and 10 person admissions across the replay, including the reviewed flame and person examples. The final Interactive cache-backed replay preserved five flame boxes from 14.5–17.5 s and six boxes on the visible person from 68.0–71.2 s. The earlier images at 18 s and 73–74 s remain documented misses. Candidate counts include repeat observations and carry no verified physical entity count.

The existing RGB cache was reused. Its cold preparation took 64.95 s. The cache includes exact source frame and timestamp identity, RGB clip content, weights, model configuration and detector preprocessing/filtering code. Unmatched frames can use live inference. Sensor delivery, health, fusion, missing information, uncertainty and recovery are evaluated at runtime. The interactive regression covers all six capabilities through observed support, fallback or abstention, and recovery.

In Edge at 1×, Mission Overview reported **30.0 fps over 8 s** before the outage, **26.2 fps over 8 s** during recovery, and **29.9 fps over 8 s** after recovery. The observed source-time lag was **0.13–0.30 s**. The camera withheld RGB during the scheduled outage and showed contemporaneous thermal imagery. These are representative rolling frame-callback measurements. Edge verified the historical camera labels, completed 2D and 3D reference path, orbit controls, and the Import Mission form. The local HTTP check verified submitted-file validation, persistence, real detector execution and RGB dropout. Step 40 paused assessment, Step 41 interactive loopback and the IGNITE operator sequence passed. The four deferred Step 44 checks remain open.

### Launch and import

Run from the repository root in CMD:

```cmd
set "SENSEFUSION_IGNITE_ROOT=C:\Users\konet\IGNITE"
npm.cmd --prefix dashboard\frontend run build
.conda-env\python.exe -B -m dashboard.server --port 8781 --optimized-playback --opencv-threads 4
```

Use **Import Mission** beside the source selector, enter a name, choose an RGB MP4 and select **Validate & Create Mission**. Supported inputs have strictly increasing decoded timestamps, 5–60 fps, up to 120 seconds, 1920 × 1080 and 512 MiB. Media and metadata are kept under ignored `outputs/imported_missions/`. Imported playback uses the shared recorded runtime, perception and incident tracking. Its configured modality is RGB. Thermal, navigation sensors and multisensor import are unconfigured.

The completed cache remains in `outputs/ignite_perception_cache.json`. Prepare it only when it is missing or stale. Run evaluation in a separate terminal:

```cmd
.conda-env\python.exe -B -m src.runtime.ignite_cache C:\Users\konet\IGNITE
.conda-env\python.exe -B scripts\evaluate_ignite_preview.py --extended --output outputs\ignite43_final_submission.json
.conda-env\python.exe -B scripts\verify_ignite_interactive.py
```
