# SenseFusion mission dashboard

SenseFusion runs local recordings and an industrial simulation. Sensor fault controls change replay or simulation inputs. Return and rescue panels report evidence and provisional assessments for operator review.

## Open and control a mission

Build the frontend and run one dashboard from the repository root in Windows CMD. The existing model and recording setup applies. [Setup](SETUP.md)

```cmd
npm.cmd --prefix dashboard\frontend ci
npm.cmd --prefix dashboard\frontend run build
.conda-env\python.exe -B -m dashboard.server --port 8765 --optimized-playback --opencv-threads 4
```

Open `http://127.0.0.1:8765/`. The previous console is available at `/classic`. For the local FireWatch CUDA overlay, use the following launcher and open `http://127.0.0.1:8766/`.

```cmd
.conda-env\python.exe -B scripts\run_firewatch_candidate.py --overlay outputs\firewatch-ort132\candidate_local dashboard --port 8766 --optimized-playback --opencv-threads 4
```

- Select a mission and press **Play** in the bottom playback dock, which remains available across all six workspaces. The header shows the latest startup stage and elapsed initialization time. If transport drops, use **Reconnect** to read the owner’s status. If initialization fails, read the error and retry. A failed command and a lost connection are shown separately.
- **Play**, **Pause**, **Resume**, and **Replay** share one button. **Single step** publishes one eligible decision from pause. **Restart** starts a fresh clock with fresh chart and map history, sensor overrides and assessments. **Stop** releases the active mission so you can select another. The progress bar displays elapsed mission progress. It has no seek action.
- Press **Space** to play, pause or resume when focus is outside interactive controls. Use **Fullscreen** to expand a visualization. The shared toolbar stays available there. **Exit fullscreen** or **Escape** returns to the panel with its current view state. Browsers that deny native fullscreen use a maximized panel.

## Navigate the workspace

IGNITE defaults to **Interactive**. Mission Overview contains the sensor controls, camera footage, adaptive intelligence and map. Pause and single-step to inspect pending and applied sensor actions. **Automated Demo** can be selected before starting the mission to replay the original fixed schedule. See the [operator sequence](IGNITE_43.md#interactive-demonstration).

| View | What to inspect |
| --- | --- |
| Mission Overview | Source, sensor health counts, supported cameras or compact map, latest rescue assessment, reconstruction and return summary |
| Sensor Intelligence | Health, freshness, reliability and source details by modality, fault controls and trends |
| AI Intelligence | Select an evidence category, inspect its sensor contributions, review affected estimates and recovery stages |
| Spatial Intelligence | 2D and 3D views, map layers, navigation uncertainty and return assessment |
| Rescue Intelligence | Current or earlier assessment, incident filters, category summaries and underlying evidence |
| Diagnostics | Technical fusion and recovery records, the latest transport timings, runtime state, operator receipt history and paused decision inspection |

### Sensors, fusion and recovery

Use **Inject failure** or **Restore** on a sensor card. **Inject all supported failures** asks for confirmation. **Clear all operator overrides** leaves scheduled faults in effect. A queued command preserves the published evidence and timestamp. A subsequent eligible decision applies it. Restored delivery can appear before reliability recovers. Read the recovery panel for freshness, reliability, recalibration records when supplied, and the current reintegration gate.

The fusion panel shows evidence state, heuristic support, usable-input coverage and relevant sources. Expand a source to inspect the reported detector contribution, eligibility and time. An available sensor may supply no contribution to the selected category. An unavailable score has no number. Explicit zero is preserved. A positive observation requires eligible supporting evidence. Earlier evidence has a historical label. Separately inferred information is identified and explained in reconstruction. Generic combustion inference has a broader meaning than a specific smoke or fire detection.

Reconstruction shows affected information, source ages, conditions, methods and numeric ranges when the runtime reports them. Qualitative estimates use their semantic result and published support. Unknown records explain why a result was withheld. The trend selector includes measurements, inferred numeric readings and reliability. Change the time range or hide a series and hover for source and decision timestamps. Gaps show where a reading is unavailable.

### Maps, cameras and incidents

- In 2D, drag to pan and scroll to zoom. In 3D, drag to orbit, use right drag to pan and scroll to zoom. **Fit view** frames current geometry. **Reset view** restores the initial view. The estimated map, sensor-local scan and synthetic facility reference use distinct views and provenance. Recent compatible points are historical display geometry. Return candidates still depend on the current route assessment.
- Use **Assess current tick** in the map header or route assessment card to assess the published decision. Pausing first keeps the mission time fixed during assessment. Route results remain provisional and do not constitute flight clearance.
- For recorded fire, **Native raw preview** uses the source videos and shows its lead over processed evidence. **Analyzed frames** show exact publication-bound imagery with source identity, time and optional compatible boxes. Earlier frames show their age. Either camera or the pair can expand. Fit and overlay controls are available where applicable. The simulator uses evidence proxies and supplies no recorded footage.
- Rescue filters apply to type, severity, lifecycle and information kind. Expand categories and grouped reports to inspect raw IDs, provenance, location and known uncertainty. Unlocalized and earlier reports stay distinct from current localized evidence. Counts refer to report entries or unique tracks. The number of physical fires or people remains unverified. Additional pages, when available, read an exact saved assessment. With playback advancing it may be replaced. Pause to investigate one report.

## Short browser check

1. Play the industrial demo and switch among the six views. Confirm that the mission clock continues. Pause from the fullscreen 2D map and check that the same paused timestamp appears in Sensors and Rescue.
2. Inject thermal failure while paused. Confirm that the time stays fixed. Step and inspect the thermal fusion contribution. Restore, step and inspect the published recovery. Try the trend’s fullscreen, series control, time range and hover details.
3. Open the 3D map, orbit and fit it. Return to Rescue, assess the current paused tick, filter and expand a category, and inspect an incident ID. Check that the result says **Current assessment** and retains the paused timestamp.
4. Stop and play recorded fire. Observe initialization. Use the pair and both individual camera fullscreen views. Compare native preview and analyzed frames, toggle overlays and check frame provenance. Pause or step with the shared toolbar.

For the Step 43 demonstration on port 8781, use IGNITE Automated Demo for the scheduled emergency and reference journey. Use Interactive for manual sensor failure and restoration. **Import Mission** accepts a local RGB-only MP4 and adds a validated recording to the source selector. [Launch, limits and verification](IGNITE_43.md#final-submission)
