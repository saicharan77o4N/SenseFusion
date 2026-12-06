# SenseFusion — Engineering Issue Register

Baseline: Day 2, December 2, 2026. Last confirmed commit: `6f10044`. Independently verified: 68 tests passed. Step 15 documentation and reproducibility changes reported by Codex; independent review pending.

P1: important before dependent functionality; P2: improve before final demonstration; P3: deferred enhancement. Retain IDs permanently. Resolved means addressed within stated scope, not proof of real-world readiness. Documented limitations may remain inherent to the prototype. There are 72 historical IDs below (including resolved entries).

| ID | Subsystem | Description | Priority | Status | Revisit / verification |
|---|---|---|---|---|---|
| VID-01 | Video | Frame timestamps assume constant FPS | P2 | Open | Day 5 |
| VID-02 | Video | Decode failure and normal EOF not distinguished | P1 | Open | Day 3 |
| VID-03 | Video | RGB–thermal offset estimated, not independently verified | P1 | Open | Day 3; retain uncertainty |
| VID-04 | Video | Drift detection has limited validation | P2 | Open | Day 3 |
| VID-05 | Video | Greedy matching may not select closest frame | P3 | Deferred | If required |
| VID-06 | Video | Synchronization cache writes not atomic | P3 | Open | Day 6 |
| DATA-01 | Data | FLAME 2 wildfire footage rather than industrial fire | P1 | Open | Day 2 |
| DATA-02 | Data | Suitable survivor detection footage not collected | P1 | Open | Day 2 |
| DATA-03 | Data | Gas and temperature simulated | P2 | Inherent | Document |
| DATA-04 | Data | Audio constructed, not captured alongside video | P2 | Inherent | Document |
| DATA-05 | Data | Physical synchronization of five modalities unverified | P1 | Open | Day 3; synthetic alignment cannot establish capture alignment |
| DATA-06 | Data | Fire and navigation from different environments | P1 | Mitigated | Separate configurations and pipelines; 6f10044 |
| DATA-07 | Data | Some licenses restrict commercial use | P2 | Open | Day 6 |
| DATA-08 | Data | No physical drone or hardware validation | P3 | Inherent | Future |
| ENV-01 | Environment | False-color thermal cannot establish absolute temperature | P1 | Open | Day 2 |
| ENV-02 | Environment | Gas simulation does not model dispersion | P3 | Deferred | Future |
| ENV-03 | Environment | Physical range validation missing | P1 | Open | Day 2–3 |
| ENV-04 | Environment | Explicit maximum age needed | P1 | Resolved | Configuration workflow; 6f10044 |
| ENV-05 | Environment | Malformed numerical reading terminates mission | P1 | Open | Day 3 |
| ENV-06 | Environment | Illustrative simulated readings, not validated exposure measurements | P2 | Inherent | Document |
| AUD-01 | Audio | Only PCM16 WAV inputs | P3 | Deferred | If required |
| AUD-02 | Audio | Linear interpolation less sophisticated than polyphase resampling | P3 | Deferred | If required |
| AUD-03 | Audio | Generator loads full output waveform | P3 | Deferred | Long missions |
| AUD-04 | Audio | Mixing quality not comprehensively evaluated | P2 | Open | Day 2 |
| AUD-05 | Audio | No distress-call recordings collected | P2 | Open | Day 2 |
| AUD-06 | Audio | Incomplete final windows omitted | P3 | Deferred | If required |
| AUD-07 | Audio | Playback jumps skip intermediate windows | P2 | Open | Day 5 |
| AUD-08 | Audio | New window can also be stale | P1 | Open | Day 2–3 |
| AUD-09 | Audio | Path-based identity misses file replacement | P2 | Open | Day 5 |
| AUD-10 | Audio | Decoding errors terminate replay | P1 | Open | Day 3 |
| AUD-11 | Audio | Mutable provenance dictionaries | P3 | Open | Day 6 |
| AUD-12 | Audio | Stereo downmix can cancel signals or lose spatial information | P3 | Deferred | Future |
| NAV-01 | Navigation | 55.98% zero-range point samples in selected recording | P1 | Open | Day 3–4; quality assessment |
| NAV-02 | Navigation | Per-point validity mask not exposed | P1 | Open | Day 4 |
| NAV-03 | Navigation | Scans not motion-corrected | P2 | Open | Day 4 |
| NAV-04 | Navigation | IMU–LiDAR transforms unverified | P1 | Open | Day 4 |
| NAV-05 | Navigation | Reference pose and LiDAR frames require alignment | P1 | Open | Day 4 |
| NAV-06 | Navigation | Recording only 9.9 seconds | P2 | Open | Day 4 |
| NAV-07 | Navigation | Handheld recording, not drone | P2 | Inherent | Document |
| NAV-08 | Navigation | Missing or malformed data terminates replay | P1 | Open | Day 3–4 |
| NAV-09 | Navigation | IMU-only estimation accumulates drift | P1 | Open | Day 4 |
| NAV-10 | Navigation | No recorded GPS | P1 | Mitigated | Simulated substitute; 247a1c8 |
| NAV-11 | Navigation | Paths depend on working directory | P2 | Resolved | Config-based workflow; 6f10044 |
| NAV-12 | Navigation | Reference trajectory must remain isolated from inference | P1 | Ongoing | Day 4; generator may read reference, runtime may not |
| NAV-13 | Navigation | No hash verification during acquisition | P2 | Resolved in preflight | Optional deep validation; 6f10044; not continuous runtime checking |
| REP-01 | Reproducibility | ESC-50 script inside ignored data directory | P1 | Review pending | Step 15; relocation reported |
| REP-02 | Reproducibility | Downloader retrieves ZIP indexes on rerun | P3 | Deferred | If required |
| REP-03 | Reproducibility | Corrupted existing downloads rejected, not repaired | P2 | Open | Day 6 |
| REP-04 | Reproducibility | No dedicated downloader tests | P2 | Open | Day 6 |
| REP-05 | Reproducibility | Coverage check does not verify every exact pose timestamp match | P2 | Open | Day 4 |
| REP-06 | Reproducibility | Dependency versions need documentation | P1 | Review pending | Step 15; requirements reported |
| REP-07 | Reproducibility | Reusable mission configuration missing | P1 | Resolved | 6f10044 |
| REP-08 | Reproducibility | Dataset preflight missing | P1 | Resolved within implemented scope | 6f10044 |
| REP-09 | Reproducibility | Open3D screenshots untracked | P3 | Review pending | Step 15; ignore rules reported |
| GPS-01 | GPS | Reference-derived simulated positions, not satellite measurements | P1 | Inherent | Step 35 or Day 6 final product validation; earlier if directly blocking implementation |
| GPS-02 | GPS | Independent Gaussian noise omits multipath/correlated errors | P3 | Deferred | Future |
| GPS-03 | GPS | Reference frame requires LiDAR alignment | P1 | Open | Step 35 or Day 6 final product validation; earlier if directly blocking implementation |
| GPS-04 | GPS | Repeated readings must not trigger duplicate localization updates | P1 | Open | Day 4 |
| GPS-05 | GPS | Outage and recovery injection not implemented | P1 | Open | Day 3 |
| GPS-06 | GPS | Simulated GPS cannot independently validate real-world accuracy | P1 | Inherent | Step 35 or Day 6 final product validation; earlier if directly blocking implementation |
| GPS-07 | GPS | New measurement can also be stale | P1 | Open | Day 4 |
| GPS-08 | GPS | Measurement ID misses replacement at same path | P2 | Open | Day 5 |
| GPS-09 | GPS | Generator loads complete reference trajectory | P3 | Deferred | Long recordings |
| GPS-10 | GPS | Malformed GPS data terminates replay | P1 | Open | Day 3–4 |
| GPS-11 | GPS | Hardcoded Newer College reference frame | P2 | Open | Generalized datasets |
| CFG-01 | Configuration | Deep fire validation not executed | P2 | Open | Day 6 |
| CFG-02 | Configuration | Dashboard dataset selection not implemented | P1 | Open | Day 5 |
| CFG-03 | Configuration | Preflight uses private sensor methods/attributes | P2 | Open | Day 6 |
| CFG-04 | Configuration | Fire configuration requires all five files at initialization | P1 | Open | Day 3 |
| CFG-05 | Configuration | LiDAR frame restricted to Ouster frame | P2 | Open | Dataset expansion |
| CFG-06 | Configuration | Standard preflight cannot detect all payload corruption | P2 | Open | Day 6 |
| CFG-07 | Configuration | CSV validation repeated on launch | P3 | Deferred | Performance optimization |

## New Step 15 observations (additional IDs)

| ID | Subsystem | Description | Priority | Status | Revisit / verification |
|---|---|---|---|---|---|
| REP-10 | Reproducibility | Clean-environment setup has not been independently reproduced | P2 | Open | Day 6 |
| DATA-09 | Data | Authoritative provenance and redistribution rights for local RGB/thermal recordings remain unconfirmed | P1 | Open | Verify before redistribution; Day 2/6 |

## Previously addressed engineering problems

- Unreliable initial synchronization estimates: multi-feature and multi-window consensus; residual uncertainty tracked above.
- Repeated synchronization computation: cache added.
- Initialization resource leaks: exception handling and context management.
- Future numerical data exposure: causal streaming acquisition.
- Repeated audio decoding: overlap reuse.
- Audio clipping and abrupt loops: gain protection and crossfades.
- Huge LiDAR archives: selective range extraction.
- Epoch timestamp precision loss: integer nanoseconds.
- PowerShell cache tracking: ignore rule.
- Open3D dependency compatibility: pip check and regression tests passed.

## Maintenance rules

Merge provisional ACQ entries from the local repository by meaning, not by number. Preserve distinct findings, record aliases for duplicates, assign new IDs for genuinely new issues. Record fix commits and tests before marking resolved. Do not delete historical issues or claim that documentation solves a physical limitation. Keep progress and issue status updated at every milestone.

## Step 15 merge and current status

### Step 17 model review

| ID | Subsystem | Description | Priority | Status | Revisit / verification |
|---|---|---|---|---|---|
| FIRE-01 | Fire/smoke perception | Reviewed dual-class models are available as third-party pickle checkpoints; the verified non-pickle candidate covers smoke only. Safe dual-class model integration and labeled evaluation are pending. | P1 | Open | Obtain a documented non-pickle fire/smoke artifact and evaluate without deserializing untrusted checkpoints. |

The supplied AI-04 through AI-09 definitions are now recorded below, with their original IDs, priorities and milestones. They remain open; adding this detector does not imply those engineering issues are solved.

| ID | Subsystem | Description | Priority | Status | Planned resolution milestone / verification |
|---|---|---|---|---|---|
| AI-04 | Perception | Cold-start inference latency. | P2 | Open | Day 5: measure and address startup latency. |
| AI-05 | Perception | Detector state reset for replay restart. | P1 | Open | Day 5: implement and test reset behavior. |
| AI-06 | Perception | Runtime GPU failure handling. | P2 | Open | Day 3: test failures and define recovery behavior. |
| AI-07 | Perception | Detection output validation. | P2 | Open | Step 21: validate detection geometry and semantics end to end. |
| AI-08 | Perception | Cached detection freshness. | P1 | Open | Step 21: define and test freshness policy. |
| AI-09 | Perception | Combined multimodel inference performance. | P2 | Open | Step 21: benchmark concurrent or sequential multimodel inference. |

FIRE-01 update: a verified dual-class ONNX export is now integrated experimentally, but the issue remains open for independent labeled validation and deployment licensing review; the previously stated artifact blocker is addressed only within this scope.

| ID | Subsystem | Description | Priority | Status | Planned resolution milestone / verification |
|---|---|---|---|---|---|
| FIRE-02 | Fire perception | Small visible flames were missed in sampled aerial footage. | P1 | Open | Day 6: evaluate on independently labeled aerial fire imagery. |
| FIRE-03 | Smoke perception | Some smoke boxes encompass broad areas of non-smoke background. | P2 | Open | Day 6: assess localization against labeled footage. |
| FIRE-04 | Perception performance | CPU inference measured approximately 250–285 ms per sampled frame; throughput under combined load is unverified. | P2 | Open | Step 21: benchmark full multimodel workload. |
| FIRE-05 | Perception validation | Numerical parity with the publisher's inference pipeline has not been verified. | P2 | Open | Step 21: compare raw outputs and postprocessing on identical inputs. |
| FIRE-06 | Perception configuration | Static 640×640 ONNX input prevents arbitrary inference-resolution tuning. | P2 | Open | Future model evaluation: validate an appropriately exported model. |

FIRE-02 follow-up: experimental 640-pixel tiled inference found low-confidence fire boxes in sampled frames 1800 and 4500, but labels and negative controls were unavailable and duplicate boxes remained. FIRE-04 remains open: tiling averaged 594.2 ms versus 79.0 ms full-frame for FireWatch in this small CPU run. See `docs/FIRE_SMOKE_REVIEW.md`; production thresholds and inference were not changed.

| ID | Subsystem | Description | Priority | Status | Planned resolution milestone / verification |
|---|---|---|---|---|---|
| FIRE-07 | Experimental validation | Licensed prominent-flame and negative-control images were identified but could not be downloaded; neither model has been evaluated against that control set. | P1 | Open | Day 6: obtain controls with verified licenses and evaluate with independent annotations. |
| FIRE-08 | Tiled perception | Overlapping tiles can produce duplicate or overlapping boxes even after classwise NMS; tiled smoke boxes must not be treated as independent evidence. | P1 | Open | Step 21: evaluate deduplication and evidence policy on labeled data. |
| THERM-01 | Thermal perception | The local false-colour video's palette and relative heat ordering are not verified; default processing withholds candidates. | P1 | Open | Obtain original camera palette and mapping metadata; validate using known-temperature references. |
| THERM-02 | Thermal perception | Non-scene overlays or color bars are not automatically identified; exclusions require user configuration. | P2 | Open | Inspect the complete source and verify ROI exclusions before interpreting candidate masks. |
| THERM-03 | Thermal perception | Caller-supplied palette matching is sensitive to display scaling, compression, palette mismatch and scene-dependent thresholds. | P1 | Open | Validate on labeled radiometric data and measure false candidates before use. |
| THERM-04 | Radiometric data | FLAME 3 TIFF sample values exceed the source's approximate 500 °C saturation statement, and finite no-data or saturation markers are not identified. | P1 | Open | Clarify calibration and invalid/saturation conventions with dataset documentation or authors before interpreting temperatures. |
| THERM-05 | Radiometric data | FLAME 3 dataset listing says Sycan was recorded in 2023, while the paper and sampled EXIF dates indicate 2022; four sampled RGB/thermal EXIF times differ by one second. | P2 | Open | Confirm capture dates, timestamp semantics and pairing precision with the dataset authors; retain unverified alignment. |
| THERM-06 | Radiometric evaluation | The 24 selected FLAME 3 images have publisher image-level labels but no independently verified pixel-level hotspot annotations; segmentation accuracy and generalization are unmeasured. | P1 | Open | Evaluate on a larger independently annotated dataset across different burns and conditions. |
| THERM-07 | Radiometric perception | Morphological closing can include eligible pixels whose temperatures are below the threshold. | P2 | Open | Review segmentation semantics and test component boundaries before operational use. |
| THERM-08 | Radiometric perception | Hotspot candidates can be fragmented into multiple components; grouping is not implemented. | P2 | Open | Evaluate grouping against independent pixel-level annotations. |
| THERM-09 | Radiometric perception | An entirely questionable radiometric image can return success with no candidates. | P1 | Open | Define and test an explicit degraded-quality processing state. |
| THERM-10 | Radiometric acquisition | Radiometric acquisition reads individual TIFF images; continuous replay is not implemented. | P2 | Open | Design and test sequential replay when required. |
| THERM-11 | Radiometric performance | Repeated per-component masks may become expensive when many connected components are present. | P2 | Open | Benchmark component-heavy images and optimize if warranted. |

ENV-03 update: Step 19 validates gross finite and physical ranges in the perception layer; upstream CSV acquisition does not enforce all physical ranges, so the historical issue remains open for end-to-end coverage. Demonstration thresholds are not exposure limits and missing or stale values do not establish safety.

| ID | Subsystem | Description | Priority | Status | Planned resolution milestone / verification |
|---|---|---|---|---|---|
| ENV-07 | Environmental perception | Trends compare window endpoints and can be sensitive to noise; robust regression is not implemented. | P2 | Open | Evaluate alternative trend estimators against representative sensor data. |
| ENV-08 | Environmental perception | Experimental severity rules have no hysteresis and may chatter near thresholds. | P2 | Open | Evaluate alert persistence and hysteresis during integration. |
| ENV-09 | Environmental perception | A sensor identity change requires a fresh detector and trend history; replacement is not handled automatically. | P2 | Open | Define and test replay restart and sensor replacement handling. |
| ENV-10 | Environmental perception | Freshness relies on the upstream acquisition state and configured maximum age. | P1 | Open | Validate freshness policy end to end during integration; related to ENV-04. |
| ENV-11 | Environmental perception | Physical consistency across different gas concentrations is not checked. | P2 | Open | Define and validate cross-gas constraints with suitable measurement context. |
| AUD-13 | Acoustic perception | In the small ESC-50 and synthetic mix evaluation, several cough, fire, engine and helicopter examples did not meet the configured thresholds; the mixed recording is dominated by unrelated top labels. | P1 | Open | Evaluate on independent annotated real rescue-domain audio and characterize interference. |
| AUD-14 | Acoustic perception | YAMNet class thresholds are provisional and uncalibrated; overlapping and coarse labels do not establish real-world event identity. | P1 | Open | Calibrate and validate thresholds on independent labeled data before operational interpretation. |
| AUD-15 | Acoustic perception | The AST NumPy preprocessing fallback reports an empty mel filter; parity with the original model's training frontend is unverified. | P1 | Mitigated | Centering now matches the original loader; five inputs agree with the official TorchAudio 2.11.1 Python Kaldi reference within 3.59e-5 in normalized features and 2.0e-5 in scores. Both filter banks have empty filter 3. Broader validation remains open. |
| AUD-16 | Acoustic evaluation | No validated independent calls-for-help, actual explosion or structural-failure set was obtained; scream variants and proxy recordings do not establish these categories. | P1 | Open | Obtain appropriately licensed independent labeled recordings and evaluate held-out sources. |
| AUD-17 | Acoustic perception | The overlap and gap heuristic can merge distinct acoustic events or split one event; scores and temporal grouping are uncalibrated. | P1 | Open | Validate event boundaries and grouping against independent timestamped annotations. |

AUD-13/14 AST follow-up: AST improved some cough and glass matches while missing several other events, including all three drone clips and the three clean pitched scream variants at 0.20. The model comparisons used different context lengths and the inputs and controls are not independent; no existing issue is resolved. See `docs/AST_AUDIO_REVIEW.md`.

AUD-13/14 follow-up: controlled mixes with one engine source showed cough suppression at -10 to 0 dB, non-monotonic fire scores and zero target triggers in 486 correlated engine-only windows. A 0.10 threshold recovered the three clean fire clips, while three-window causal means sometimes suppressed fire peaks. This small dependent sample does not establish false-alarm rates or safe thresholds; both issues remain open. See `docs/AUDIO_ROBUSTNESS_REVIEW.md`.

THERM-04 investigation: -22.788565 and -40.558937 °C occur as the minimum in seven and six images; 293 values exceed 500 °C in five images. The experimental reader preserves all float values; the detector separately flags these patterns, without asserting actual saturation or invalidity. Resolution requires authoritative metadata or calibration evidence.

THERM-01/03 investigation: DJI's illustrated Rainbow 1 and Arctic palettes resemble portions of the seven sampled colour distributions, but the chart does not identify this recording's palette or establish a reliable colour-to-heat ordering. Green/cyan colour-only masks include scene-wide speckles; they are not hotspot evidence. Default candidates remain withheld. See `docs/THERMAL_PALETTE_REVIEW.md`; original palette metadata and independent heat references remain necessary.

Step 21 hybrid proposal is provisional: full-frame smoke at 2 Hz, experimental tiled fire at 1 Hz or on demand with fire confidence 0.25. Combined throughput, freshness, false alarms and duplicate handling remain unverified under AI-08, AI-09, FIRE-04, FIRE-07 and FIRE-08.

The tables above preserve the source register's historical statuses, descriptions, priorities, and milestones exactly. Current status differs for REP-01, REP-06, and REP-09 only: all three are **resolved within the verified Step 15 scope**, committed in `8755fd6`. No historical entry has been removed.

Phase 2 additions (working tree; commit pending):

| ID | Subsystem | Description | Priority | Status | Revisit / verification |
|---|---|---|---|---|---|
| AI-01 | RGB detection | Person detection on three fire-video frames returned no detections; this is not evidence of absence or a representative accuracy evaluation. | P1 | Open | Day 6: evaluate on independently labeled rescue-domain footage. |
| AI-02 | RGB detection | YOLO11n may miss people in smoke, occlusion, extreme viewpoints or low light; rescue-domain performance is not validated. | P1 | Open | Day 6: measure recall and false alarms using appropriate labeled data. |
| AI-03 | Licensing | Ultralytics AGPL-3.0 or enterprise licensing requires review for intended distribution and deployment. | P1 | Open | Before distribution: review applicable license terms. |

| ID | Current status and verification evidence | Commit reference |
|---|---|---|
| REP-01 | Resolved within scope: `scripts/prepare_esc50.py` exists; the ignored old path is absent; pinned revision matches the manifest and all 18 local source SHA-256 checks pass. No audio was redownloaded. | `8755fd6` |
| REP-06 | Resolved within documentation scope: direct imports match pinned NumPy 2.4.6, OpenCV 5.1.0.95 and Open3D 0.20.0; CUDA PyTorch instructions are separate; `pip check` reports no broken requirements. A clean install is still open as REP-10. | `8755fd6` |
| REP-09 | Resolved within scope: root-only Open3D camera JSON and screenshot PNG ignore patterns match the existing files; both files remain present. | `8755fd6` |
| ENV-04 | Existing resolved status retained: configured gas and temperature max ages are passed through the loader; current suite passes. | `6f10044` |
| NAV-11 | Existing resolved status retained for configuration-based workflow: project-root resolution and optional LiDAR root are implemented; legacy direct usage still requires appropriate paths. | `6f10044` |
| NAV-13 | Existing resolved-in-preflight status retained: optional deep preflight checks LiDAR SHA-256; continuous runtime validation is not claimed. | `6f10044` |
| REP-07 | Existing resolved status retained: versioned fire and navigation mission configuration and validation are implemented. | `6f10044` |
| REP-08 | Existing scope-limited resolved status retained: preflight checks metadata and CSV streams, with optional deep checks. | `6f10044` |

Verification at this checkpoint: 68 tests passed with the project interpreter; `pip check` passed. A clean-environment reproduction remains unverified.

### Provisional-to-historical mapping

Aliases map findings by meaning, not by identical priority or status. The original provisional entries are retained below for their complete wording and history; their status and priority do not override the historical records.

| Provisional ID | Corresponding issue(s) |
|---|---|
| ACQ-01 | DATA-09 |
| ACQ-02 | VID-03, DATA-05 |
| ACQ-03 | VID-04 and new VID-07 |
| ACQ-04 | NAV-03, NAV-05, NAV-04 |
| ACQ-05 | GPS-01, GPS-06 |
| ACQ-06 | DATA-03, DATA-04, ENV-06 |
| ACQ-07 | AUD-07 |
| ACQ-08 | New REP-11; related to DATA-09 |
| ACQ-09 | REP-10 |
| ACQ-10 | CFG-06, CFG-01 |
| ACQ-11 | REP-02 and new REP-12 |

### Genuinely distinct findings

| ID | Subsystem | Description | Priority | Status | Revisit / verification |
|---|---|---|---|---|---|
| VID-07 | Synchronization | Drift is not automatically corrected; absence of a drift flag does not establish that drift is absent. | P2 | Open | Timing analysis; test known drift before relying on correction. |
| REP-11 | Reproducibility | Raw inputs and generated datasets are Git-ignored, and the video inputs require separate acquisition. | P2 | Open | Clean-machine reproducibility review; verify availability and rights. |
| REP-12 | Reproducibility | Newer College transfer budget is enforced per invocation rather than cumulatively across reruns. | P2 | Open | Dataset preparation follow-up; verify cumulative accounting if a multi-run cap is required. |

## Preserved provisional register

# Acquisition issue register

These entries are based on the present code and local manifests, not a substitute for the previously maintained 72-item register. The latter must be merged when supplied, preserving its IDs and history; the `ACQ-` namespace below is provisional.

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| ACQ-01 | Fire video | RGB/thermal source and redistribution rights are not established in repository metadata. | High | Open | Dataset provenance review; milestone unassigned | Obtain authoritative source and license records. |
| ACQ-02 | Synchronization | Video alignment is estimated from motion and is not verified capture synchronization. | High | Open | Synchronization validation; milestone unassigned | Compare against independent timing ground truth. |
| ACQ-03 | Synchronization | Drift can be flagged but is not corrected; absence of a flag is not proof of no drift. | Medium | Open | Timing analysis; milestone unassigned | Test against recordings with known drift. |
| ACQ-04 | Navigation data | LiDAR scans are not motion corrected; LiDAR/reference-frame transform requires verification. | High | Open | Day 4 navigation research | Validate frames and motion handling against dataset documentation and reference data. |
| ACQ-05 | GPS simulation | GPS-like measurements are derived from reference poses, not independent real GPS. | High | Open | Day 6 evaluation design | Document separation and avoid circular evaluation. |
| ACQ-06 | Environment/audio | Environmental readings and mission audio are simulated, not measurements from the fire video. | High | Open | Day 6 evaluation design | Retain provenance and assess against independently acquired data. |
| ACQ-07 | Audio | The reader exposes the latest causal window; sparse queries may skip intermediate windows. | Medium | Open | Audio inference design; milestone unassigned | Verify required inference cadence and skipped-window behavior. |
| ACQ-08 | Dataset access | Raw inputs and generated datasets are Git-ignored, and video inputs require separate acquisition. | Medium | Open | Reproducibility follow-up | Follow clean-machine setup and verify source availability and rights. |
| ACQ-09 | Dependencies | Pinned acquisition packages and local CUDA build have not been installed and tested in a fresh environment. | Medium | Open | Reproducibility follow-up | Create a clean environment, run pip check, tests and replay. |
| ACQ-10 | Preflight | Standard preflight does not fully decode all video/audio payloads or hash every LiDAR scan; deep checks are optional and expensive. | Low | Open | Data validation policy; milestone unassigned | Run `deep=True` on a representative clean dataset. |
| ACQ-11 | Dataset preparation | Newer College transfer budget is per invocation; reruns fetch archive indexes again. | Low | Open | Dataset preparation follow-up | Audit cumulative transfer accounting if a multi-run cap is required. |
# Step 20 targeted follow-up

| ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| AUD-18 | Speech perception | VAD and transcription can hallucinate, omit speech or misinterpret negation; narrow English phrase cues and staged controls do not establish distress or generalization. | P1 | Open | Independent speech evaluation | One cough produced rejected low-confidence text; 7 staged utterances and engine/silence controls were evaluated. See `SPEECH_PERCEPTION.md`. |
| AUD-19 | Speech perception | Whisper produced a segment ending beyond its causal five-second input, and periodic window boundaries can truncate speech. | P1 | Mitigated | Improve and evaluate causal segment handling | Out-of-range segments are rejected with partial status; boundary effects and independent validation remain open. |

AUD-13/14 remain open: a causal noise-reduction comparison failed to recover mixed cough/fire and weakened glass and explosion-proxy scores; changing production thresholds is unsupported. Additional short backgrounds produced no cough/fire scores above 0.10, but are too few for calibration. Generic Vehicle is distinct from Engine. AUD-16 remains open: Windows TTS phrases and simulated mixes are not independent real rescue calls. See `SPEECH_PERCEPTION.md`.

## Step 21 integration findings

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| PIPE-01 | Perception scheduling | A bounded single speech worker drops incoming windows while busy; offline replay can produce stale results or miss calls. | P1 | Open | Day 5 scheduling review | Inspect pending and stale counts in `outputs/perception_pipeline/results.json`; evaluate real-time load and bounded backpressure. |
| PIPE-02 | Perception timing | RGB and thermal tolerance pairing uses estimated playback times; a decision can be later than the source environmental grouping timestamp. | P1 | Open | Timing validation | Decision time is the maximum adjusted frame time and source timestamps are retained; capture synchronization is unverified. |

AI-04 through AI-09 remain historical issues; the unified pipeline reports individual statuses and timing, and no evaluation here establishes operational calibration or independent event accuracy.

Step 21 verification: the complete 5,568-observation replay reported 927 person, 371 fire, 928 thermal, 370 YAMNet and 181 AST successful inferences. FireWatch median/p95 inference was 263/329 ms; whole-observation median/p95 was 6.5/266.7 ms. The optional worker reported 2,724 pending observations and 37 completed no-speech results. The benchmark ran at 1.06× including load; this is not a real-time guarantee. Results depend on local hardware and simulated audio. AI-05 still requires explicit restart by constructing a new pipeline; AI-08/09 remain open for wider integration and performance verification.

## Step 21 correctness review

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| PIPE-03 | GPU metrics | AST inference reset process-wide CUDA peak accounting, invalidating mission-wide peak metrics. | P1 | Resolved | Step 21 review | AST no longer resets peaks; regression test and complete mission benchmark reset once before replay. |
| PIPE-04 | Scheduling | YAMNet throttling could mask unavailable, invalid or stale inputs. | P1 | Resolved | Step 21 review | Throttle only valid new windows; regression tests cover stale, invalid, unavailable and skipped cases. |
| PIPE-05 | Audio isolation | Auxiliary reader failures and fixed AST window duration could disable unrelated components or mismatch configuration. | P1 | Resolved | Step 21 review | AST and speech readers open and fail independently; validated AST context is derived from existing configuration and tested. |
| PIPE-06 | Acoustic status | Aggregate acoustic success could hide partial or total detector failure. | P1 | Resolved | Step 21 review | Aggregate states reflect both child states; individual evidence remains accessible, with regression coverage. |
| PIPE-07 | Speech lifecycle | A pending final speech result could be lost at end of replay or during cleanup. | P1 | Resolved | Step 21 review | Outstanding work is collected in `final_speech_result`, with timestamp and stale/error status; final and stale cases tested. |
| PIPE-08 | Environment timing | A shared video timestamp could be mistaken for gas and temperature measurement times. | P1 | Resolved | Step 21 review | Separate components preserve each reading timestamp and decision-time age and freshness; regression tested. |
| PIPE-09 | Cleanup and metrics | A failing close could prevent other resource cleanup; benchmark matches, episodes and model calls were not distinguished. | P2 | Resolved | Step 21 review | Cleanup attempts every resource and reports errors; benchmark counts matches, episode IDs and completed inference separately. |

PIPE-01 remains open: bounded scheduling can still omit speech windows. PIPE-02 remains open: adjusted playback timestamps are not verified capture timestamps. The final speech result must be consumed after end of stream; it is not an earlier mission decision.

## Step 22 sensor-health limitations

## Step 24 failure-injection limitations

## Step 25 fusion limitations

## Step 26 missing-sensor findings

## Step 34 rescue mapping findings

| ID | Area | Finding | Priority | Status | Revisit | Follow-up |
| --- | --- | --- | --- | --- | --- | --- |
| RESCUE-01 | Target localization | The fire and navigation recordings have separate scenes and clocks. Step 34A can represent independent target geometry, and the simulator can supply labeled synthetic fixes. Recorded perception events lack a verified association to the navigation frames. | P2 | Open | Step 34B and Step 35 integration | Preserve unlocalized alerts and mission boundaries. Require validated timing, geometry, uncertainty and hazard extent for any recorded spatial map or route assessment. [Rescue event model](RESCUE_EVENTS_34A.md) |
| RESCUE-02 | Track association and map history | Step 34B groups same-source observations with provisional spatial and time gates and bounded history. Crowded scenes, occlusion and association across sensors still require independent validation. Localized hazard points lack observed extent. | P2 | Open | Step 34C and Step 35 integration | Carry track uncertainty and staleness into prioritization. Validate target identity and hazard extent independently before using map tracks for route decisions. [Rescue tracking and map aggregation](RESCUE_TRACKING_34B.md) |
| RESCUE-03 | Incident priority and route impact | Step 34C has configurable heuristic attention weights and accepts explicitly supported hazard extents. Operator workload, priority calibration, and real hazard boundaries and coverage remain unverified. | P2 | Open | Step 34D comparative evaluation and Step 35 integration | Compare ranking and warning behavior with controlled scenarios. Validate real extent, time alignment and coverage evidence before using localized hazards for operational route assessment. [Prioritization and route impact](RESCUE_PRIORITIZATION_34C.md) |

## Step 31 IMU motion findings

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| IMU-MOTION-01 | Initialization | Initial gravity alignment, velocity and sensor biases are not independently established; recorded translation prediction abstains. | P1 | Open | Step 35 or Day 6 final product validation; earlier if directly blocking implementation | Obtain justified initial conditions and characterize biases without using future measurements. |
| IMU-MOTION-02 | Calibration | LiDAR–IMU transform directions are algebraically consistent, but physical extrinsics, IMU–LiDAR timing and accelerometer convention are not independently verified. | P1 | Open | Calibration verification | Validate on independently measured motion and timing. |
| IMU-MOTION-03 | Uncertainty | Heuristic time-based uncertainty ignores LiDAR anchor uncertainty, bias covariance and inertial error correlations. | P1 | Open | Navigation validation | Evaluate bounded prediction errors against independent synchronized ground truth. |
| IMU-MOTION-04 | Evaluation | LiDAR and RS_C1 reference path lengths differ on the 100-scan subset; frame alignment is unverified and no position-error claim is valid. | P1 | Open | Reference alignment | Establish frame convention, synchronization and lever-arm transformation before quantitative comparison. |
| IMU-MOTION-05 | Calibration direction | Dataset YAML entries were associated with the wrong point-map directions; z lever arms differed by 57.07 mm. | P1 | Resolved for documented Ouster frames | Corrected loader and checked each origin and transformed point through the Ouster common sensor frame; reassessed affected experiments. Actual PCD frame identity remains separately unverified under IMU-MOTION-06. |
| IMU-MOTION-06 | Recorded scan coordinate frame | Three original PCDs agree with `os1_lidar` beam geometry to ~0.000002° median azimuth and ~0.00000004 m median z residual; `os1_sensor` differs by ~180° and 36.18 mm. The original exporter and matching ROS header have not been verified. | P1 | Open, LiDAR frame strongly supported | Source metadata / point-cloud frame audit | Inspect original export code or matching bag header/TF before treating the complete recording's LiDAR–IMU anchors as conclusively validated. See [NAVIGATION_DATASET_SUITABILITY.md](NAVIGATION_DATASET_SUITABILITY.md). |
| NAV-FUSION-01 | Adaptive navigation correction | Accumulated uncertainty, fallback continuity, alternative selection, contribution attribution, physical LiDAR origin and asynchronous IMU anchoring are covered by controlled integration regressions using the actual IMU estimator. | P1 | Resolved for prototype source-selection scope | Step 32B.5 integration validation | Held-sample, compatible reanchor, rotating nonzero-lever-arm, consecutive outage, new-segment, missing-IMU and expiry transitions passed. This does not establish GPS–LiDAR alignment, IMU-assisted ICP, moving-state initialization, calibration validity or operational navigation accuracy. |
| NAV-FUSION-02 | GPS–LiDAR alignment | Opt-in alignment and bounded correction have synthetic coverage and both recorded missions were evaluated without reference-pose leakage. No recorded alignment was justified: the first GPS origin is unverified and the extended mission has no GPS. | P1 | Open | Step 35 or Day 6 final product validation; earlier if directly blocking implementation | Confirm compatible physical origins, timing and uncertainty, then evaluate independently before enabling correction. See [GPS_LIDAR_ALIGNMENT_EVALUATION.md](GPS_LIDAR_ALIGNMENT_EVALUATION.md). |
| NAV-FUSION-03 | IMU-assisted ICP | Identity and gyro rotation seeds were compared at two voxel sizes on both recorded missions, plus synthetic bias and recorded IMU interruption scenarios. Recorded conditional results are mixed, and frame/timing assumptions remain unverified. | P1 | Open | Independent frame, timing and accuracy validation | Identity remains the default; independently validate calibration, synchronization and motion-distortion effects. See [IMU_ICP_COMPARISON.md](IMU_ICP_COMPARISON.md). |
| IMU-MOTION-07 | Moving initialization | Experimental moving initialization accepted no recorded windows in six mission/ICP comparisons; synthetic noisy-pose initialization and short withheld IMU prediction succeeded in one controlled trajectory. Independence from LiDAR drift, frame/timing errors and real bias is unestablished. | P1 | Open | Step 35 or Day 6 final product validation; earlier if directly blocking implementation | Keep opt-in; assess independently measured motion, realistic odometry drift, timing and bias sensitivity before relying on translation. See [MOVING_IMU_INITIALIZATION_EVALUATION.md](MOVING_IMU_INITIALIZATION_EVALUATION.md). |
| NAV-FUSION-04 | Adaptive correction continuity | Previously accumulated GPS correction was dropped during same-segment IMU translation fallback, while continuity was still reported. | P1 | Resolved for tested same-segment synthetic scope | Step 32F | Retain the correction, distinguish current GPS updates from retained provenance, and verify bounded prediction, total-failure abstention and segment reset. Real frame/origin and uncertainty validation remain open. See [ADAPTIVE_NAVIGATION_COMPARISON.md](ADAPTIVE_NAVIGATION_COMPARISON.md). |
| NAV-FUSION-05 | Alignment invalidation continuity | A GPS-frame change could invalidate alignment and discard a nonzero correction while same-segment position continuity was still reported. | P1 | Resolved for targeted synthetic scope | Step 32 final correction | Report the discarded-correction reason and break output continuity on reset; a normal GPS outage retains the correction. Existing frame, origin and calibration limitations remain open. |
| TRAJ-01 | Trajectory / return planning | Step 33D.1 closed a sampling-dependent route admission defect. Delayed and retained fixes disqualify links even when sampling or deduplication skips them. Step 33D.2 found 275 naïve routes across incompatible coordinates and only partial candidates after LiDAR recovery. Cache eviction can still break predecessor links. | P1 | Open | Day 6 final product validation | Preserve frame/origin/segment boundaries, respect missing predecessors and truncation, and require independent route and uncertainty validation before any return-route use. [Trajectory cache](TRAJECTORY_CACHE_33A.md) · [Return planning](RETURN_PLANNER_33B.md) · [Comparative evaluation](RETURN_ROUTE_COMPARISON.md) |
| TRAJ-02 | Spatial obstacle and hazard evidence | Step 33D.1 corrected admission of displaced scan poses and replacement decisions and made conflict handling deterministic. Step 33D.2 found zero synthetic false clearances across 18 segment checks and zero provisionally clear recorded segments. Coverage, sensor calibration and hazard localization still require independent evidence. | P1 | Open | Step 35 and independent sensor validation | Evaluate lightweight LiDAR free-space estimation and validate its coverage, occlusion handling and pose/calibration independently. Verify hazard coverage separately. Treat unobserved space and missing or stale evidence as unknown. [Spatial validation](ROUTE_VALIDATION_33C.md) · [Comparative evaluation](RETURN_ROUTE_COMPARISON.md) |
| TRAJ-03 | Alternative return routes | A blocked cached return route has no alternate candidate. | P1 | Open | Step 35 | Evaluate alternate candidates using independently supported traversability. Validate each candidate against current obstacle and hazard evidence and abstain when no supported alternative exists. |
| TRAJ-04 | Waypoint retention | Distance and time sampling can omit turns, allowing a straight return segment to cut across a corner. | P2 | Open | Step 35 | Evaluate turn-aware waypoint retention within the cache budget. Check that retained geometry preserves turns while respecting existing continuity boundaries. |
| TRAJ-05 | GPS startup and loss reporting | The Step 33D.2 evaluation distinguishes GPS absent from mission startup from GPS lost after healthy operation. The live request interface can still report both as GPS failure. | P2 | Open | Day 5 dashboard integration and Step 35 navigation review | Expose separate startup-absence and in-mission-loss states. Verify dashboard labels and automatic request behavior for both states. |
| TRAJ-06 | Route validation lifetime | A dashboard can continue displaying a validation result after its localization or spatial evidence expires or changes. | P2 | Open | Day 5 dashboard integration | Surface validation time and expiry. Mark expired or invalidated assessments unknown and revalidate against current localization and evidence before displaying provisional clearance again. |

The Step 33 baseline was independently reverified on December 4, 2026. All 373 tests passed with `.\.conda-env\python.exe -B -m unittest discover -s tests -q`.

Provisional reference evaluation used 100 exact timestamps and both optical/base hypotheses; nominal mounting geometry, reference axes, pose direction and timing remain unverified. Absolute translation RMSE was 0.2095/0.2049 m and consecutive relative translation RMSE was 0.02350/0.02364 m respectively, conditional on these assumptions. See [PROVISIONAL_REFERENCE_EVALUATION.md](PROVISIONAL_REFERENCE_EVALUATION.md). No navigation inference code was changed.

Step 31 initialization extension: 0/92 recorded candidate windows passed provisional motion, consistency and bias-prior gates. The original 2020 camera–Ouster IMU Kalibr text and camchain have been recovered; see [CAMERA_IMU_CALIBRATION_RECOVERY.md](CAMERA_IMU_CALIBRATION_RECOVERY.md). The documented-frame transform direction is corrected in [EXTRINSIC_CORRECTION_EVALUATION.md](EXTRINSIC_CORRECTION_EVALUATION.md); IMU-MOTION-06, reference-export frame provenance and timing conventions remain open. A limited gravity/bias design matrix has condition number about 2,648. IMU-MOTION-01/02/03/04 and LODOM-01 remain open.

Extended 12–23 s recording: 0/101 complete windows pass the unchanged initialization gates. Early gyro–LiDAR mismatch is bias-like but not independently identifiable; later residuals vary, and accelerometer bias remains unavailable. The 0.15 m voxel trial improves conditional translation indicators relative to 0.30 m but both trajectories remain discrepant and the default is unchanged. See [NAVIGATION_EXTENDED_EVALUATION.md](NAVIGATION_EXTENDED_EVALUATION.md); IMU-MOTION-06 and reference frame/timing issues remain open.

## Step 30 LiDAR odometry findings

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| LODOM-01 | LiDAR odometry | Reference poses describe RS_C1; the required reference-to-LiDAR transform and conventions are not established, so reference trajectory error and drift are not measured. | P1 | Open | Calibration validation | Verify frame transforms and timestamps before independent trajectory comparison. |
| LODOM-02 | LiDAR odometry | Scan-to-scan ICP thresholds and reciprocal consistency are provisional; repetitive geometry, uncorrected scan motion and degenerate scenes can yield misleading registration. | P1 | Open | Independent trajectory validation | Evaluate diverse labeled recordings and motion compensation. |
| LODOM-03 | LiDAR odometry | Gaps or rejection begin separate local segments with unknown relative alignment; no loop closure or global localization exists. | P1 | Open | Future navigation integration | Evaluate explicit relocalization without silently bridging outages. |
| LODOM-04 | LiDAR odometry | Identical scans at advancing timestamps could be accepted as zero motion, and repeated polling could advertise continuity without a new registration. | P1 | Resolved in focused Step 30 correction | Regression and controlled replay | Health stability warnings or repeated content now yield ambiguous motion and break continuity; 20 frozen observations were rejected in the separate recorded-scan replay. All 257 unit tests and `pip check` passed. Real stationary scenes remain indistinguishable from frozen content. |

## Step 29 navigation health findings

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| NAV-HEALTH-01 | Navigation health | Thresholds, repeated-scan warnings, position-jump checks and recovery weights are provisional and cannot diagnose hardware failures or real GNSS quality. | P1 | Open | Independent sensor validation | Validate representative sensors, motion and disruptions; simulated GPS is not recorded GNSS. |
| NAV-HEALTH-02 | LiDAR | Original zero-range count is available but per-point original range is not; finite nonzero XYZ is only a geometric proxy for valid returns. | P1 | Open | Acquisition extension | Preserve and validate original per-point ranges before using return counts operationally. |
| NAV-HEALTH-03 | Navigation injection | GPS stale injection uses explicit upstream stale state, manual control history is unbounded, and intervals use playback time; stale detection and hardware faults are not independently validated. | P2 | Open | Navigation integration | Test real timestamps and bounded context-aware manual controls. |
| NAV-HEALTH-04 | Sensor frames | GPS, LiDAR and IMU frames and capture synchronization are not verified as aligned; no poses are inferred by health monitoring. | P1 | Open | Navigation integration | Validate calibration and synchronization against independent references. |
| NAV-HEALTH-05 | Navigation correctness | Repeated polling could erase GPS jump or LiDAR repeated-content warnings, all-zero scans remained eligible, and IMU sample filtering could overwrite upstream states. | P1 | Resolved in focused Step 29 correction | Regression coverage | Warning persistence, zero-point eligibility, upstream IMU states and independent GPS freshness boundaries have targeted tests; all eight failure replays completed, 245 unit tests passed and `pip check` found no broken requirements. |

## Step 28 comparative evaluation findings

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| EVAL-01 | Evaluation | FLAME 2 mission videos lack synchronized independent hazard and person labels; simulated audio and numerical data cannot establish real-world detection accuracy. | P1 | Open | Independent validation | Evaluate labeled synchronized multimodal missions, including missed and false events. |
| EVAL-02 | Scheduling | Default full shared comparison processed 185.60 s in 225.30 s; a 20 s perception-only reduced-rate experiment improved throughput but did not assess missed events. | P1 | Open | Performance and event validation | Measure single-configuration deployment throughput and event recall at alternate rates. |

Step 28 partial DET-REV-01 verification: actual RGB/YAMNet/AST/Whisper backends returned skipped/repeated without reused predictions on the same input with a changed revision; direct disconnection and new-input restoration were exercised. A real-model, speech-enabled replay observed shared audio unavailability and superseded in-flight results. Same-timestamp manual transitions and all timing combinations remain unverified. CAL-01 remains open: the full mission produced 0 compatible comparisons for 657 unique issued predictions. See [STEP28_COMPARISON.md](STEP28_COMPARISON.md).

## Step 27 recovery and recalibration findings

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| REC-01 | Recovery | Sample-count, duration, gap and signal-quality rules are provisional; actual sensor cadences and failure/recovery behavior are not field validated. | P1 | Open | Step 28 | Evaluate independent recorded and live sensor interruptions at representative rates. |
| CAL-01 | Recalibration | Comparisons require later eligible observations at exactly the predicted target time; different sampling cadences may leave few or no matches. | P1 | Open | Step 28 | Measure match rates on real streams and evaluate any alternative matching policy without future leakage. |
| CAL-02 | Recalibration | Bounded same-sensor MAE expansion is heuristic, and three correlated synthetic matches do not calibrate uncertainty or establish interval coverage. | P1 | Open | Step 28 | Test prediction error and empirical range coverage on independent datasets. |

Step 27 verification: issued prediction records retain the adjusted uncertainty actually returned, and inconsistent decision timestamps are rejected. The synthetic recovery evaluator, 221 unit tests and `pip check` pass; the open issues above remain unresolved.

Step 27 final correction: recovery watermarks remain monotonic when a whole reliability report or an individual record disappears. A same-sensor measurement seen without reliability is retained as a watermark and cannot count on a later poll. Full recovery-to-recalibration pipeline regressions match three compatible delayed CO observations (MAE/RMSE 2 ppm); an ordinary later return with a different source timestamp produces no comparison. All 225 unit tests and `pip check` pass. CAL-01 remains open because practical match rates are unknown.

REL-02 update: sustained distinct-sample recovery and a bounded causal recalibration prototype are implemented in Step 27; field validation, practical matching rates and calibration remain open under REC-01 and CAL-01/02. Prior status is retained below as historical context.

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|
| FUS-06 | Fusion execution cache | Successful executions on unavailable, invalid or unusable inputs could be cached and later counted as coverage after recovery without new inference, including a partially invalid gas stream. | P1 | Resolved in Step 26 scope | Step 26 regression | Execution admission checks current sensor eligibility and usability; gas records retain individual eligible metric identities. Blackout/recovery and partial-gas tests pass. |
| MISS-01 | Reconstruction | Synthetic persistence/trend comparisons are small and not independent real-world validation. A sudden change during an outage can make persistence dangerously wrong; ranges are heuristic, not calibrated prediction intervals. | P1 | Open | Step 28 | Evaluate on independently recorded time series with realistic missingness and report error and coverage. |
| MISS-02 | Cross-modal inference | Scream, staged phrase, fire-crackle, RGB fire and smoke cues are semantically ambiguous and do not confirm people, combustion, temperature, gas identity or location. | P1 | Open | Step 28 | Evaluate on independent labeled rescue-domain data; retain provenance and uncertainty. |
| MISS-03 | Reconstruction | Abrupt changes, noisy two-point trends, long gaps and sensor replacement can defeat estimates; no sustained recovery, calibration or feedback policy is implemented. | P2 | Open | Step 27 | Assess recovery and prediction-versus-observation recalibration separately. |
| MISS-04 | Reconstruction correctness | Old or discontinuous observations, undifferentiated uncertainty units, ambiguous direct states and conflict propagation needed additional safeguards. | P1 | Resolved in Step 26 correction scope | Focused review | Configurable history age and sample gaps, per-metric uncertainty, explicit direct states and conflict abstention have deterministic regressions. Real-world calibration remains open under MISS-01/03. |
| FUS-07 | Fusion correctness | An inferred-origin candidate could suppress an observed candidate during deduplication before being rejected. | P1 | Resolved in Step 26 correction scope | Focused review | Inferred-origin inputs are removed before candidate deduplication; regression verifies observed evidence survives. |
| DET-REV-01 | Detector input revision | RGB throttling and YAMNet, AST and Whisper duplicate checks do not force reinference merely because content revision changes under the same physical ID. Mocked-backend tests show skipped/repeated outputs do not return old detections, scores or cues; fusion invalidates incompatible cached evidence. | P1 | Open | Real-model failure-transition evaluation | Verify all real detector/reader combinations, asynchronous boundaries and recovery on representative recorded missions; do not assume revised inputs were freshly inferred. |

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| FUS-01 | Fusion | Fixed weights, linear freshness and simple per-modality maxima are provisional engineering heuristics, not calibrated probabilities or validated fusion accuracy. | P1 | Open | Step 28 | Compare with independent annotated multimodal recordings and baselines. |
| FUS-02 | Fusion | Sampled brightness/contrast gates can miss small features or exclude useful imagery; FLAME 2 palette ordering and cross-modal spatial alignment remain unverified. | P1 | Open | Independent sensor and timing validation | Evaluate usability and spatial/timing registration against independent references; HEALTH-01/02 and PIPE-02 remain open. |
| FUS-03 | Fusion | Stream-transition barriers conservatively discard evidence at the transition timestamp; missing modalities are not reconstructed and recovery ramp-up is not implemented. | P2 | Open | Steps 26–27 | Study continuity, recovery and missing-sensor inference separately. |
| FUS-04 | Fusion | Speech phrase cues, palette candidates and environmental rule triggers use unit indicators rather than model probabilities; unavailable negative evidence cannot establish absence. | P1 | Open | Step 28 | Validate task-specific interpretations and measured confidence independently. |
| FUS-05 | Fusion correctness | Same-category boxes could overwrite stronger candidates; repeated results, empty execution coverage, provenance and environmental eligibility required correction. | P1 | Resolved in Step 25 correction | Focused correctness review | Individual boxes, bounded deduplication, age-decayed independent execution records, input contract validation and current-versus-historical measurements have regression coverage. The deduplication window remains bounded. |

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| INJECT-01 | Failure evaluation | A synthetic noise-interference example was not flagged by existing signal-quality checks; stale warnings use the explicit injected delivery state, and no injected example establishes real-world detection coverage. | P1 | Open | Independent sensor evaluation | Evaluate representative labeled recordings and noise conditions without using injection labels in health scoring. |
| INJECT-02 | Failure injection | Unavailable audio overlapping a context window is withheld conservatively, including after restoration; in-flight speech across a microphone generation change is discarded. This can reduce coverage. | P2 | Open | Scheduling and field integration | Evaluate context recovery delays and operational scheduling under representative loads. |
| INJECT-03 | Failure injection | Manual controls are serialized and their interval history grows with the number of toggles; navigation sensor adapters are interfaces only. | P2 | Open | Day 4 / dashboard integration | Add bounded retention with context-aware expiry and synchronization if needed; implement navigation adapters. |
| INJECT-04 | Failure injection / health cache | Revised image or audio content could reuse cached quality for the original physical measurement, or change audio identity and fail causal validation. | P1 | Resolved in Step 24 correction | Step 24 verification | Explicit content revisions invalidate cached statistics while retaining measurement identity; tests cover repeated polls, restoration and rolling-history replacement. |
| INJECT-05 | Failure injection / microphone | A manual disable and enable between observations at the same mission timestamp could hide the transition and retain pre-failure evidence. | P1 | Resolved in Step 24 correction | Step 24 verification | Manual transitions advance the failure generation, withhold old visual/audio samples and supersede in-flight speech; shared YAMNet/AST paths and final speech are tested. |

Step 24 correction evaluation: seven consecutive clean synthetic observations with varying deterministic audio produced zero unexpected degradation warnings. One synthetic noise-interference case still produced no quality warning (INJECT-01). Explicit injected upstream stale state prevents stale input consumption; its warning does not establish independent stale detection. This remains an engineering demonstration, not a real-world fault-detection evaluation.

Step 23 corrects upstream `invalid`, `failed` and `error` acquisition states so these cannot appear available to reliability scoring. HEALTH-01 through HEALTH-04 remain open; resolving HEALTH-05 within Step 22.8 scope does not validate physical synchronization, threshold calibration, static-scene interpretation or cache identity assumptions.

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| REL-01 | Reliability | Fixed demonstration weights and health-state penalties are not calibrated to empirical error rates or certified sensor performance. Unknown quality factors are neutral and separately exposed, so a score of 1 does not mean all aspects were assessed. | P1 | Open | Independent sensor evaluation | Calibrate and validate with representative instruments and data. |
| REL-02 | Reliability | Recovery is stateless and immediately eligible when gates permit it; sustained recovery, hysteresis and recalibration are not implemented. | P2 | Open | Step 27 | Evaluate recovery trajectories without counting repeated polling as new evidence. |

HEALTH-05 (P1, resolved within Step 22.8 scope): Causal source/decision timing, age consistency, modality freshness, per-modality isolation and bounded latest-measurement caching have targeted regression coverage. The full suite and `pip check` pass. Synthetic 1080p RGB / 640x512 thermal / 16 kHz audio monitoring took 6.855 ms median for new measurements and 0.128 ms for repeated polls. This is not a real-time guarantee. Exact new-frame hashing remains costly, IDs must identify immutable measurements, and sampled quality metrics and static-scene ambiguity remain open under HEALTH-01/02. Sustained recovery and reliability ramp-up remain for Step 27.

| Issue ID | Subsystem | Description | Priority | Status | Planned resolution milestone | Verification |
|---|---|---|---|---|---|---|
| HEALTH-01 | Sensor health | Brightness, contrast, blur, clipping, energy and repeated-buffer checks are provisional stream-quality indicators. They cannot reliably identify smoke, physical hardware faults, or real-world sensor health. | P1 | Open | Field validation | Compare against instrumented failures and independently labeled operating conditions. |
| HEALTH-02 | Sensor health | Frozen-content warnings can arise from valid static scenes, replay artifacts or intentionally repeated data; they are reported only as data-quality degradation. | P2 | Open | Navigation and field integration | Validate temporal criteria by modality and acquisition cadence. |
| HEALTH-03 | Sensor health | Plausible gas/temperature ranges and freshness thresholds are configurable demonstration bounds, not calibration, exposure limits or safety policy. | P1 | Open | Sensor validation | Set bounds from sensor specifications and verified deployment context. |
| HEALTH-04 | Sensor health | GPS, LiDAR and IMU health adapters are reserved for navigation integration and are not implemented in this step. | P2 | Open | Navigation integration | Define modality-specific validity, rate and frame-consistency checks. |

## Step 34D evaluation findings

| ID | Subsystem | Description | Priority | Status | Revisit |
|---|---|---|---|---|---|
| RESCUE-04 | Performance | Full incident snapshot generation measured 25.65 ms median and 52.50 ms P95. | P2 | Open | Day 5: lightweight dashboard snapshots and throttled serialization. |
| RESCUE-05 | Synchronization | Four negative synchronization pre-roll timestamps were rejected by the rescue adapter. The evaluator excludes these ticks after upstream processing. | P2 | Mitigated | Day 5: establish a consistent production mission-clock policy. |
| RESCUE-06 | Incident lifecycle | Default 3-second association window is shorter than the 5-second stale threshold, preventing normal stale-track reactivation under default settings. | P2 | Open | Day 5: review lifecycle semantics and test recovery association. |

Step 34D completed 15/15 controlled synthetic checks and 5,564 recorded rescue evaluation ticks. The recorded mission produced no independently localized rescue events. End-to-end processing took 213.75 seconds. Existing GPS, IMU initialization, spatial coverage and alternative-route P1 issues remain open.

See [RESCUE_COMPARISON_34D.md](RESCUE_COMPARISON_34D.md).

## Step 35 navigation integration findings

| ID | Updated status | Verification and remaining work |
|---|---|---|
| TRAJ-02 | Partially mitigated | Bounded 3D LiDAR ray mapping implemented; 15 tests passed. Independent volumetric coverage remains unverified. |
| TRAJ-03 | Prototype implemented | A* alternative routing implemented; 20 tests passed. Synthetic obstacle and hazard detours succeeded. Recorded alternatives remain unsupported. |
| TRAJ-04 | Resolved within prototype scope | Turn-aware waypoint retention implemented; 16 tests passed. Physical route safety remains unverified. |
| TRAJ-05 | Backend resolved | GPS startup absence and in-mission loss distinguished. Dashboard integration pending. |
| TRAJ-06 | Backend mitigated | Current-evidence route reassessment implemented. Dashboard expiry handling remains pending. |

GPS alignment, recorded IMU translation, independent spatial coverage and recorded rescue localization remain P1 limitations. Existing experimental navigation defaults are unchanged.

EVAL-02 remains open for Day 5 performance optimization. Integrated route assessment reached a maximum latency of 110.09 ms; dashboard assessment should be throttled independently of navigation updates.

All 483 unit tests and 23 integrated synthetic evaluation checks passed. Eight recorded experiments processed 836 navigation ticks without unsupported route clearance.

See [MISSION_NAVIGATION_COMPARISON_35F.md](MISSION_NAVIGATION_COMPARISON_35F.md).

## Step 36A mission runtime findings

| ID | Subsystem | Description | Priority | Status | Revisit |
|---|---|---|---|---|---|
| RUNTIME-01 | Assessment identity | A valid envelope previously admitted a stale or foreign Step 35 report. The runtime now checks reports that declare current-tick status. Adapters must validate the raw report before wrapping it. | P1 | Runtime fixed, adapter enforcement pending | Step 36B |
| RUNTIME-02 | Perception clock | Distinct perception observations can share a timestamp, including after conversion to integer nanoseconds. The runtime requires strictly advancing decision ticks. | P2 | Open | Step 36B: group equal-time evidence with original timestamps and identities, or report an explicit source error. |
| RUNTIME-03 | Snapshot and assessment cost | Tick admission and snapshot return each serialize and parse the payload. Explicit repeated same-tick assessments rerun source work. The independent review measured roughly 1.96 ms median per poll and 0.96 ms per snapshot for a synthetic 500 KiB payload before the corrections. | P2 | Open | Day 5 performance review: profile realistic adapter payloads and assessment cadence alongside EVAL-02. |

Step 36A also verifies interrupt propagation, cleanup uncertainty and nested JSON key rejection. [Runtime contract](MISSION_RUNTIME_36A.md)

### Step 36B.1 recorded fire follow-up

- `RUNTIME-01` is covered at the fire adapter boundary. Both the tracker snapshot and priority report must match the live mission, clock and timestamp. Other adapter boundaries remain to be verified.
- `RUNTIME-02` is covered for recorded fire. The bounded group preserves every equal-time observation and its original source identity. Controlled tests cover true and nanosecond-rounded ties. The short recorded run had no ties.
- `RUNTIME-03` remains open. The opening 165-tick recorded replay measured 25.903 ms median and 390.150 ms P95 for runtime polls, plus 2.085 ms median per payload normalization call. This run did not establish sustained performance or dashboard cadence. [Recorded smoke measurements](RECORDED_FIRE_RUNTIME_36B1.md)

### Step 36B.2 recorded navigation follow-up

- `RUNTIME-01` is covered at both recorded adapter boundaries. Navigation also checks epochs on route validation payloads and rejects stale reports before wrapping. Any future source must enforce its own raw report contract.
- `RUNTIME-03` remains open. The two short navigation replays exercised report serialization and bounded display payloads. Assessment latency varied with route and map work, so sustained load and cadence still need measurement.
- `TRAJ-05` and `TRAJ-06` retain their dashboard integration work. Runtime telemetry distinguishes GPS startup absence and in-mission loss. Pending controls invalidate the preceding assessment, and each new assessment uses current evidence.

The smoke replay issued no preferred return candidates. Recorded GPS alignment, recorded IMU translation initialization, independently supported scene coverage and operational route clearance remain open. [Recorded navigation runtime](RECORDED_NAVIGATION_RUNTIME_36B2.md)

### Step 36C playback follow-up

- `RUNTIME-03` remains open for sustained playback and dashboard load review. The controlled scheduler reports achieved speed and release lag, and assessment work has a separate cadence. Short recorded checks reached 0.915× at requested 1× and 1.654× at requested 4×. [Playback smoke measurements](MISSION_PLAYBACK_36C.md)
- `TRAJ-06` remains open for dashboard integration. Playback status supplies the published tick and assessment revision as invalidation keys. Exact epoch nanoseconds have a decimal-string transport helper for future browser integration.

### Step 36D integration evaluation follow-up

- `RUNTIME-01` and `TRAJ-06` were checked on both recorded navigation missions. Assessment while a tick is staged was blocked, restart changed the clock, stale reports were rejected, and cancellation removed route and validation data. Dashboard-side invalidation remains pending.
- `RUNTIME-03` and `EVAL-02` remain open for **Step 42**. Full fire replay achieved 0.428× in unpaced mode, with 326.47 ms P95 polling, peak assessment payload near 944 kB and peak working set of 2,079 MiB. Navigation assessment P95 reached 147.93 ms in the original replay. Profile detector work, payload projection, transport and assessment cadence independently under sustained load.
- The three recorded runs exited cleanly with matching input and output observation digests. Recorded GPS alignment, IMU translation and independent spatial coverage retain their existing issue entries. [Unified runtime evaluation](MISSION_RUNTIME_EVALUATION_36D.md)

### Step 37A simulation fidelity

| ID | Area | Finding | Priority | Status | Revisit |
|---|---|---|---|---|---|
| SIM-01 | Simulation fidelity | Axis-aligned obstacles, point-vehicle motion and scripted hazard states approximate the industrial scene. Current truth provides a repeatable test oracle. | P2 | Open | Step 37B sensor modelling and Step 42 evaluation |

Keep the truth interface inside the simulation boundary. Forecasting hazards or interpreting traversability requires independent evidence and an appropriate physical model. [Industrial simulation environment](INDUSTRIAL_SIMULATION_37A.md)

### Step 37B synthetic sensor follow-up

- `SIM-01` remains open for Step 42. The sensor layer adds independent sampled evidence with first-return occlusion. Its optical and acoustic cues approximate perception, and the default mission stays outside the gas and temperature volumes. Controlled tests exercise local exposure.
- For Step 37C, verify simulated sensor health and identity extrinsics against the adapter contract. The default 180-beam LiDAR fan yields fewer returns than recorded scans, and the perception cues carry explicit simulation provenance. [Simulated sensor contracts](SIMULATED_SENSORS_37B.md)

### Step 37C.2 simulated perception follow-up

| ID | Area | Finding | Priority | Status | Revisit |
|---|---|---|---|---|---|
| SIM-02 | Proxy health | Simulation uses explicit delivery status and structural validation; no rendered image/audio signal is available for independent fault detection. Cue scores and apparent-temperature thresholds are demonstration heuristics. | P2 | Open | Step 37D / Day 6: retain explicit labels and distinguish from recorded AI evidence. |
| SIM-03 | Demonstration coverage | The default mission did not enter gas/temperature volumes or produce a thermal hazard cue in the local Step 37C.2 replay. Controlled fixtures verify these components separately. | P2 | Open | Step 37D: evaluate a justified demonstration scenario or preserve separate explicit fixtures. |

SIM-01 remains open. The simulated perception bridge does not provide target positions or hazard extent. RESCUE-01 and TRAJ-02 remain open. The local extracted-source check passed 99 tests (15 new); full project verification is pending. See [SIMULATED_PERCEPTION_37C2.md](SIMULATED_PERCEPTION_37C2.md).

### Step 37C.3 simulated navigation follow-up

| ID | Area | Finding | Priority | Status | Revisit |
|---|---|---|---|---|---|
| SIM-04 | Sparse simulated navigation | Sparse beam geometry and provisional 30-point health/ICP gates may cause registration drift, segment changes or unavailable localization. No trajectory-accuracy claim follows from controlled adapter tests. | P2 | Open | Step 37D: assess actual ICP behavior against evaluation-only truth, preserve frame boundaries and report failures. |

The simulated IMU anchor now uses an explicit configurable sensor identity rather than the recorded-only hardcoded ID. The default recorded identity is unchanged. Explicit noise/freeze/dropout gates are simulation inputs rather than physical fault detection (SIM-02). GPS alignment remains opt-in and IMU translation remains uninitialized unless supported by causal evidence. TRAJ-02, NAV-FUSION-02 and IMU-MOTION-01 remain open. [Simulation navigation bridge](SIMULATED_NAVIGATION_37C3.md)

### Step 37C.4 simulated rescue spatial integration

| ID | Area | Finding | Priority | Status | Revisit |
|---|---|---|---|---|---|
| SIM-05 | Simulated target geometry | Nominal RGB supports an explicit synthetic optical range/bearing proxy for visible people/fire, but pose uncertainty is heuristic, no hazard extent or independent coverage is supplied, and local LiDAR frames do not establish facility-world alignment. | P2 | Open | Step 37D / Day 6: evaluate local target error with evaluation-only truth, label frames, preserve unlocalized and unknown conditions. |
| SIM-06 | Integrated sensor cadence | The default perception timestamps align with LiDAR decisions; incompatible custom cadences fail closed rather than silently dropping perception evidence. | P2 | Open | Future asynchronous integration; keep default rates for the demo. |

SIM-03 remains open: the controlled full replay produced localized person events but no localized fire events. Use controlled fixtures or a justified revised scenario for fire, gas and temperature demonstrations. RESCUE-01 and TRAJ-02 remain open; simulated optical proxy geometry does not resolve recorded localization or independent coverage. See [SIMULATED_RESCUE_37C4.md](SIMULATED_RESCUE_37C4.md).

### Step 37C.5 simulated runtime follow-up

- SIM-03/04/05/06 remain open: default replay localized person observations, not fire; actual Step 37C.4 replay passed 6/6 checks (617 tests), but independent spatial and hazard coverage remain unavailable. No preferred return candidate was justified.
- RUNTIME-01 and TRAJ-06: simulated runtime enforces current raw and nested assessment identity, exact decision times and queued return controls. Dashboard-side invalidation remains pending.
- RUNTIME-03 and EVAL-02: controlled full simulator runtime produced a maximum 200,576-byte browser tick and 250,975-byte assessment. Profile payload projection, transport and pacing in Step 42. Actual ICP and browser load verification remain pending.
- SIM-06 retains the synchronized default rates. The runtime consumes all due times and rejects a per-decision poll budget overrun instead of skipping observations. Manual live sensor-failure controls are deferred to Step 41.

### Step 37D actual demonstration evaluation

| ID | Priority | Updated status | Follow-up |
|---|---|---|---|
| SIM-03 | P2 | Mitigated | Revised scenario demonstrates fire/person localization, gas warnings and critical temperature. |
| SIM-04 | P1 | Open — elevated | Position RMSE 6.588 m, maximum error 9.281 m and orientation unavailable on 329/501 ticks. Investigate simulation-specific navigation improvements before Step 40. |
| SIM-05 | P1 | Open — elevated | Target localization depends on uncalibrated navigation pose accuracy. Preserve frame separation and uncertainty. |
| TRAJ-03 | P1 | Partially mitigated | Controlled detour fixture passes; integrated demonstration produces no supported alternative. |
| RUNTIME-03 | P1 | Open — elevated | Maximum assessment payload 1,311,451 bytes. Optimize during Step 42. |

All 634 regression tests, 14 integrated demonstration checks and 23 controlled route checks passed. These do not establish navigation or target-position accuracy. No independent hazard volumes or volumetric clearance evidence were supplied.

### Step 38.3 dashboard follow-up

- The query-string static routing regression is fixed for both console entry points. Tests verify same-origin controls and reject traversal and unexpected asset paths.
- `TRAJ-06` remains open for spatial route rendering. The React console invalidates assessment metadata when the published mission, clock, timestamp or revision changes. Route overlays and their revalidation are pending.
- `RUNTIME-03` and `EVAL-02` retain the Step 42 payload and latency work. The typed client uses the existing full response envelopes, and the server remains single-owner. Verify sustained rendering and operator responsiveness during browser replay. [React dashboard verification](REACT_DASHBOARD_38_3.md)

### Step 39A camera performance follow-up

- The operator reported that both recorded panels alternated between footage and “Loading published frame.” The token-keyed image element unmounted the decoded frame at each token change, before the browser decoded the next JPEG. A single-token server cache could also expire a request queued behind a poll. The corrected panels use two stable image slots, retain and label the compatible decoded frame until replacement, and discard invalidated completions. The server retains one briefly valid compatible token. Regression tests cover continuous replacement, slow and rapid updates, late responses, failure transitions and token expiry.
- `RUNTIME-03` and `EVAL-02` remain open for Step 42. Recorded JPEG encoding reached 6.928 ms P95 under the 5 FPS cap, with maximum image sizes of 58,432 bytes for RGB and 60,602 bytes for thermal. The short recorded runs reached 428.984 ms P95 HTTP polling with camera requests. Compare matched warm runs and profile camera rendering, image delivery, and operator response alongside inference and telemetry costs. [Recorded camera measurements](RECORDED_CAMERAS_39A.md)
- Operator playback reached approximately 0.23–0.26× with lag up to 72.717 s. In a warmed, 60-tick recorded API comparison, playback reached 0.582× without cameras and 0.379× with both cameras. With cameras, poll P95 was 358.373 ms, JPEG GET P95 was 25.328 ms and encoding P95 was 6.973 ms. These short sequential runs show measurable media overhead while leaving most poll latency outside JPEG delivery. Browser rendering time and full-mission lag remain Step 42 measurements.
- Verification passed all 656 Python tests, all 14 frontend tests, TypeScript validation and the production build. Recorded API smoke decoded both streams and checked pause, single-step, status refresh, resume, restart and token invalidation. The corrected visual transition has automated state coverage. Interactive post-fix confirmation remains pending.

### Step 39A.5 processing and native playback follow-up

- `RUNTIME-03` and `EVAL-02` remain open. Native Range requests run independently of the mission owner and eliminate JPEG encoding in raw preview mode. FireWatch CPU inference reached 417–438 ms P95 in the two 75-tick passes. Step 39A.6 should investigate inference scheduling and backend options before changing model settings. Retain separate measurements for snapshot serialization, rescue assessments and throughput. Device-wide GPU samples do not identify model utilization.
- Browser-presented FPS, live inter-player drift and buffer recovery remain browser verification items. The recorded API comparison verified source cadence, estimated pairing residual and Range delivery. [Native video and processing profile](NATIVE_RECORDED_VIDEO_39A5.md)

### Step 39A.6B FireWatch CUDA candidate

- `RUNTIME-03` and `EVAL-02` remain open. The opt-in candidate ran the pinned FireWatch model with TF32 disabled and recorded 239 CUDA node events in the provider profile. Original Conda users continue to use OpenCV CPU by default. Candidate smoke exercised FireWatch, YOLO, AST, YAMNet and faster-whisper. Sustained paced playback with the browser and mission assessment workload remains a separate acceptance gate. [CUDA installation, parity and measurements](FIREWATCH_CUDA_39A6B.md)

### Step 39A.6 final throughput verification

- `RUNTIME-03` and `EVAL-02` remain open for Step 42. The full batched CUDA replay reached 0.840650× unpaced and 0.754970× paced. The paced response-level evidence lag was 57.130 s P95. The short 600-decision run reached 1.237435×. Review acquisition, sensor health and synchronous inference under sustained load. A bounded batch cannot preempt an active inference.
- Positive fire-class parity remains open. The four saved full CUDA detection streams matched across 371 successful FireWatch executions and contained no accepted fire-class output. The full CPU replay lacks per-frame detections. [Throughput results and parity scope](RECORDED_THROUGHPUT_39A6D.md)

### Steps 39B–39D visual intelligence follow-up

- `RUNTIME-03` and `EVAL-02` remain open for Step 42. The short CPU API comparison measured 0.840× compact-only and 0.812× with visualization. JPEG evidence measured 0.672× in the first passes. A second set under workstation contention measured 0.601×, 0.595× and 0.539× respectively. The second set produced a matched smoke overlay and P95 recorded visualization bodies near 12.1 kB before adding control or camera metadata. Profile sustained browser frame timing, chart interaction under load and active evidence lag.
- Interactive playback and fullscreen overlay checks remain open. Edge rendered and connected, then the Windows computer-use helper could not verify the active URL for input. The recorded smoke did not contain a positive YOLO person box, thermal candidate or FireWatch fire-class box. Regression fixtures exercise geometry, thermal timing, frame binding and invalidation. Positive fire-class CPU/CUDA parity remains open.
- The dashboard uses runtime recovery records. The current runtime sources publish no recalibration report. Earlier incident reports remain accessible with an explicit report timestamp and historical label. Missing evidence never produces a resolved state in the dashboard. [Visual intelligence measurements](VISUAL_INTELLIGENCE_39BCD.md)

### Steps 40A and 40B spatial follow-up

- `SIM-04` remains open for broader validation. Dense, guarded point-to-plane ICP reduced synthetic position RMSE to 0.805 m on the same 420 poses and increased orientation availability from 172 to 263 decisions. Orientation RMSE increased on the matched subset. A second noise seed reproduced the position gain using the same route. Controlled GPS alignment did not meet the existing gates, and recorded defaults are unchanged.
- `SIM-05` remains open. Paired target error improved for person and fire optical proxies. Full candidate-only coverage includes later, harder views and had higher aggregate errors. No operational target accuracy, hazard extent, independent coverage or recorded fire localization was established.
- `RUNTIME-03` and `EVAL-02` remain open for Step 42. Spatial HTTP assessments reached approximately 36–46 kB P95 in short replays. The renderer is demand-driven and lazy-loaded. Edge verified 2D and WebGL orbit in a paused replay. Sustained browser playback, scene frame timing and rendering memory attribution remain open.

- `DASH-ASSESS-01` · Resolved for the scheduled simulator. An early paced poll processed a future LiDAR decision before publication. Pausing kept the visible time but the controller rejected assessment against the internally newer source. The API returned null without an explanation. The simulator now waits before acquisition using its exact LiDAR delivery schedule. Sources without a schedule still stage safely and return explicit operator guidance when an assessment is unavailable. At 36.300 s the verified assessment rejected the return candidate for position uncertainty, withheld a world-frame scan for orientation uncertainty, and exposed the 583 eligible returns in sensor coordinates. No navigation gate changed.

### Step 41 interactive failure controls follow-up

- `SIM-06` · The previously deferred operator controls now apply at the next unacquired decision. The simulator retained its 5,001-poll and 501-decision schedule in the existing runtime regression. Atomic dropout, restoration and upstream evidence withholding passed the loopback scenarios. The remaining Step 40 manual outage, recovery and continuity checks and both recorded navigation visualization checks are assigned to Step 44.
- `DASH-ASSESS-01` · Resolved status preserved. A queued sensor command leaves the currently published decision and assessment revision intact. The 36.300 s reproduction passed again.
- `RUNTIME-03` and `EVAL-02` remain open for Step 42. The Step 41 loopback comparison measured a 176-byte median compact-poll increase and a 75.73 kB P95 compact assessment packet with incident detail. The 910.44 kB lazy 3D bundle warning also remains Step 42 work.
- `DASH-FAULT-01` · P2 · Open for Step 42. A recorded-fire startup under workstation load exceeded the 30 s HTTP client deadline while detectors initialized. The same mission completed the optimized loopback fault evaluation with an extended evaluator deadline. Revisit cold-start responsiveness and operator feedback alongside recorded playback performance. [Step 41 evidence](INTERACTIVE_FAILURE_CONTROLS_41.md)

### Step 42 mission dashboard follow-up

- `DASH-FAULT-01` · P2 · React startup uses a ticket with real progress while model initialization runs on the mission owner. Cold and warm CPU and CUDA startup were timed. The controlled deadline reproduction, retry and read-only reconciliation are described in the Step 42 evidence. Classic keeps its original synchronous contract. A stuck native loader still requires runtime recovery. [Step 42 startup](DASHBOARD_42.md)
- `RUNTIME-03` · P1 · Open. The full paced CUDA pass reached 111.00 ms P95 polling with the compact workload and 1,340 bytes P95 responses. The old single 910.44 kB map chunk warning is resolved. Final Step 42 UI stabilization resolved playback panel shifting, map remounting across segment transitions, `Map2D` `ResizeObserver` churn, Rescue group-key collapse on assessment ticks, and stalled native fullscreen API fallback. Sustained browser compositor timing, resource attribution and cross-browser native `:fullscreen` verification remain open for Step 44. [Step 42 measurements](DASHBOARD_42.md)
- `EVAL-02` · P1 · Open. Matched full Step 42 CUDA workload reached 0.958× unpaced and 0.782× paced. Preserve the verified schedule. Revisit sustained inference, workload isolation, and event-coverage validation for alternate rates in future performance work. Positive fire-class CUDA parity still needs a suitable labeled recording. [Step 42 measurements](DASHBOARD_42.md)
- `DASH-ASSESS-01` · Resolved status preserved. The paused Step 40 replay still assesses the exact 36.300 s tick. Browser rescue assessment applied at the exact 7.400 s tick without moving the mission clock.
- `SIM-06` · Preserve the four Step 44 manual checks for complete navigation outage, recovery and continuity segment transitions, original recorded navigation visualization and extended recorded navigation visualization.
### Step 42 playback dock verification

- `RUNTIME-03` remains open. The uncommitted dock refinement passed automated checks, but its layout, native and maximized fullscreen controls, Escape and focus restoration were not verified in a browser because the browser access host was unavailable. Earlier browser results apply to the committed baseline. The four Step 44 navigation checks remain deferred. [Step 42 notes](DASHBOARD_42.md)
### Step 43 integration pending

- `IGNITE-INTERACTIVE` · The operator sequence passed through the dashboard service. Visual interaction and fullscreen checks remain open. Numeric prediction recalibration is unavailable for the IGNITE channels. Shared reliability recovery and eligibility reassessment are demonstrated instead. [Verification matrix](IGNITE_43.md#interactive-demonstration)

- `IGNITE-01` · Open for browser verification, RGB smoothness and detection validation against independent annotations. The final replay preserved two time-stamped historical images and the blocked verdict after completion. The separate return fixture verified acceptance, distinct tracks and terminal status. The location gate and coordinate-free observation timeline passed automated checks. [Implementation and results](IGNITE_43.md)
- `IGNITE-01` · Representative flame and person detections now reach the published decisions. The sampled 18 s flame and 73–74 s person are still missed. The crop excludes reviewed aircraft edges and the automated run retained helipad suppression. Range delivery for synchronized browser-decoded RGB passed loopback checks. Browser presentation and independent detection accuracy remain open. The higher inference workload coincided with slower decision throughput. [Detection review and performance](IGNITE_43.md#detection-windows-and-synchronized-rgb-presentation)
- `IGNITE-01` · Native RGB reached an early spot reading of 11.0 fps at 0.17 s lag in Edge. Sustained frame timing, compositor stability over the full fault schedule and GPU memory attribution remain open. The retained 3D renderer passed orbit and forward-seek checks in Edge. The four deferred Step 44 checks remain open.
- `IGNITE-SEEK-01` · Seeking replays the required decisions. Long seeks are computationally expensive. Manual controls lock seeking until an explicit restart, and active return is outside the seek range. [Seek measurements and checklist](IGNITE_43.md#state-aware-seeking-and-emergency-return-refinement)
- `IGNITE-RETURN-01` · Emergency playback terminates with a blocked route when mission-start continuity and eligible LiDAR clearance evidence are missing. The surveyed validation fixture exercises accepted execution with separate controlled coverage. Monocular motion is approximate and gave no verified hover interval. [Motion and return limitations](IGNITE_43.md#footage-driven-simulated-navigation)

- `IGNITE-RETURN-01` · In the submission scenario, the autonomous assessment remains blocked by uncertainty and a missing or degenerate eligible route. A separately labeled reference journey ends at 105.2 s. Independent acceptance remains supported by the surveyed-corridor fixture.
- `IGNITE-01` · Cached replay retained recognition and passed paired modality availability checks. Edge measured approximately 30 fps over representative steady windows and 26.2 fps in a recovery window. Full sensor-to-render latency and continuous compositor timing remain open. [Final submission](IGNITE_43.md#final-submission)
- `IMPORT-01` · Local RGB-only MP4 import verified for validation, persistence, actual inference and RGB dropout. Multisensor imports remain outside this milestone.
