# Visual intelligence dashboard

## Step 39B · Perception

Only synchronized JPEG mode renders spatial overlays. The server verifies the latest published observation, media sensor, frame number, raw source time, aligned component time, content revision and detector evidence identity before projecting boxes. A JPEG cache lease keeps its overlay and pixels together. The per-camera encoder stays capped at five attempts per wall second. One eligible detection-bearing frame can wait for the next slot. A compatible earlier image is labeled cached and is withheld on blackout, source incompatibility or age expiry. The SVG uses the displayed JPEG aspect ratio and maps original detector coordinates into that rectangle during resizing and fullscreen.

An empty successful result is distinct from detector unavailability or stale evidence. Thermal highlights are relative-intensity candidates from eligible detector output. They have no model-confidence percentage or temperature conversion. Recorded JPEG smoke exercised both images, explicit empty and unavailable output, and a positive FireWatch smoke box. The short clip produced no positive YOLO person or thermal box. Synthetic regression fixtures cover eligible boxes and rejection paths. Native Range playback remains independent.

## Step 39C · Sensors

The sensor catalog contains RGB, thermal, audio, gas, environmental temperature, GPS, LiDAR and IMU. Cards use health, reliability, eligibility, recovery and source times from the appropriate backend reports. Fire video is recorded, with simulated audio, gas and temperature inputs. Where the original navigation mission supplies GPS, its input is simulated. The industrial demonstration uses simulated sensor evidence throughout.

Charts keep up to 240 published points, downsample steady evidence at 250 ms mission-time intervals, preserve transitions to missing or inferred values, and refresh at most four times per wall second after mount. Decision and source times remain decimal nanoseconds, and chart positions use elapsed time. The selected series supports keyboard and pointer exploration. Recharts 3.8.0 is lazy-loaded and resolves React and React Is 19.3.1.

## Step 39D · Fusion and rescue

Fusion cards expose heuristic support, coverage, contributing modalities, available model scores, weights and disagreement. Missing-sensor observations preserve observed, inferred and unknown classifications. Expandable details expose reconstruction methods, supporting times, heuristic uncertainty ranges and abstention reasons. Sensor cards show recovery factors. Current runtime sources publish no recalibration report.

Incident cards use validated priority reports and retain severity, lifecycle, evidence source, exact last-seen time and verified localization status. Unlocalized warnings occupy a separate group. A historical incident report is identified by its report timestamp and remains separate from the current assessment. High-severity stale tracks retain their operator review flag. Source changes, terminal states and transport loss clear live presentation. Full per-decision evidence is fetched on demand while paused using the original read-only endpoint.

## Verification and performance

Short loopback HTTP replays used the local recorded fire models with the CPU FireWatch backend and optimized playback. The fire and demo passes measured from approximately one to seven seconds of published mission time in unpaced mode with normal due assessments. Native-mode API passes left JPEG disabled. They did not render native video. The JPEG pass requested both feeds. Compared runs were sequential, and a second pass set ran under concurrent workstation load.

| Replay | First throughput | Second throughput | Second median response | Second P95 response |
| --- | ---: | ---: | ---: | ---: |
| Fire compact only | 0.840× | 0.601× | 855 B | 856 B |
| Fire compact with visualization | 0.812× | 0.595× | 12,888 B | 12,954 B |
| Fire visualization with JPEG metadata | 0.672× | 0.539× | 13,941 B | 14,108 B |
| Industrial demo with visualization | 3.182× | 2.109× | 15,476 B | 15,943 B |

Sizes exclude JPEG transfers. The two sampled JPEG responses were 58,047 B and 60,273 B. Recorded and demo assessment replies reached 21,193 B and 31,986 B with compact incident details. Full paused status responses were approximately 72 kB for recorded fire and 91 kB for the demo. Both recorded navigation sources preserved epoch nanoseconds and published compact sensor views in short replay checks. Their final median responses were 5,335 B and 5,075 B respectively.

Node validation of captured responses, including JSON parsing and chart-history updates, measured 0.074 ms P95 for compact fire and 0.131 ms P95 for the demo. A separate React static markup benchmark for the sensor, fusion and incident panels measured 2.165 ms P95 for fire and 2.613 ms P95 for the demo. These estimates exclude DOM layout, chart drawing, video decoding and GPU compositing. Edge rendered the console and connected to the local API. The Windows computer-use helper stopped before interactive playback because it could not verify the active URL. Browser rendering FPS, fullscreen interaction and sustained evidence lag remain unverified in this pass.

All 680 Python tests and 24 frontend tests passed. TypeScript, the Vite production build, pip check and Git whitespace checks passed. No detector thresholds, algorithms, original footage, CUDA configuration or navigation calibrations changed. [CMD launch instructions](SETUP.md)
