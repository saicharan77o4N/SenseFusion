# Acquisition architecture

The mission configurations are separate entry points. Their timestamps and physical scenes must not be treated as a single synchronized mission.

`RGBDetector` accepts a `SensorFrame`, makes an inference-safe copy, and returns structured detections or explicit skipped/unavailable/error states. Inference is throttled by each sensor's estimated playback timestamps. CUDA allocator memory is reported as process-level allocated and cumulative peak values, not total device consumption. It is an initial person detector, not a survivor classifier; no detections do not establish absence.

`ThermalDetector` emits structured display-quality diagnostics and processing states. The supplied recording's palette and heat ordering are unverified, so the default mode withholds hotspot candidates and emits an empty diagnostic mask; an empty mask is not evidence of a cool scene. A caller may configure an ordered BGR lookup table, provenance and non-scene exclusion rectangles for experimental relative-intensity segmentation; that ordering is caller asserted, not verified. No absolute temperature, fire/survivor classification, or RGB spatial registration is inferred.

The independent FLAME 3 still-image path uses `read_radiometric_tiff` to retain single-channel float32 Celsius values, source identity, provenance and the caller-provided timestamp text. `RadiometricDetector` exposes disjoint valid, questionable and above-approximate-range masks, thresholded components and quality statistics. The questionable minimum-value flags and 500 °C approximate limit are configurable research assumptions, not verified calibration; above-range values may contribute to candidate geometry but are excluded from exact-temperature statistics. It does not alter the false-colour detector or combine datasets.

```text
Fire:       VideoSensor x2 -> ReplayEngine -> AcquisitionPipeline
            + NumericSensor gas/temperature -> EnvironmentPipeline
            + AudioSensor -> MissionPipeline -> MissionObservation

Navigation: LidarSensor + ImuSensor + optional GpsSensor
            -> NavigationPipeline -> NavigationObservation
```

`mission_config.load_config()` validates schema version 1 and resolves paths relative to the configuration's project root. `mission_loader.preflight()` checks metadata and streams CSV validation; `deep=True` decodes full videos/audio or loads and hashes all LiDAR scans. `build_pipeline()` runs preflight and returns an owned context manager. Relative LiDAR manifest paths are resolved against the configured project root.

## Fire mission

`SensorFrame` has a sensor ID, index, NumPy frame, and estimated playback time `index / FPS`. `ReplayEngine` uses the earliest pending adjusted timestamp as an observation time and consumes at most one pending frame per sensor within tolerance; unmatched sensors are `None`. It does not repeat frames. Offsets are added to timestamps.

Automatic video alignment computes grayscale, edge, and optical-flow motion features over multiple windows. Correlation and consensus checks are heuristics, not probabilities; zero offsets are the default. Cached results include pair identity, settings and algorithm version. `AcquisitionPipeline` applies a result only if marked reliable and no possible drift is flagged. `estimated`, `manual`, `uncertain`, and `disabled` are playback-alignment statuses, not verified capture synchronization. A false drift flag does not prove drift is absent. Optical-frame alignment and clock-drift correction are not implemented.

`EnvironmentalObservation` attaches causal sample-and-hold `SensorReading` objects, ages and states to each video observation. `AudioWindow` holds normalized mono samples, source and adjusted timestamps, provenance and a stable ID. Only complete windows ending by observation time are exposed; `new`, `previous`, `stale` and `unavailable` distinguish reuse and age. Staleness is not a failure diagnosis. Large jumps return the latest eligible audio window, not every skipped window. The audio event annotations are separate evaluation data and are never read by acquisition.

`EnvironmentDetector` evaluates CO, H₂S, oxygen and ambient temperature independently, retaining source timestamps, age and provenance. Explicit demonstration rules are separate from occupational exposure references; stale, unavailable or invalid inputs yield unknown severity. Bounded causal trend history uses unique sensor readings, not repeated video observations. A detector instance is scoped to one chronological replay. See [ENVIRONMENT_PERCEPTION.md](ENVIRONMENT_PERCEPTION.md) for rule and reference context.

`AudioDetector` independently accepts `AudioSelection`, checks 16 kHz mono float32 samples and selects the latest 15,600 samples from a completed window. A single LiteRT CPU interpreter provides 521 raw scores and configurable per-class predictions; duplicate IDs are not inferred again, and stale, unavailable, invalid and failed inputs remain distinct. Replay restart requires a new detector. The detector does not open event annotations; the separate evaluation script reads them only after all mission inference has finished. Audio event scores do not establish distress, identity, location, fire or structural collapse.

`ASTAudioDetector` provides a separate experimental backend using the same selection and evidence interfaces, a pinned local Safetensors AST model, and up to five seconds of causal context. It exposes 527 scores and per-class thresholds. On default one-second acquisition windows it receives only that one second and pads the remaining model input. The frontend warning and limited numerical reference check are documented in [AST_AUDIO_REVIEW.md](AST_AUDIO_REVIEW.md).

`AcousticPerception` accepts two independent `AudioSelection` streams: one-second YAMNet windows at the upstream cadence and five-second AST windows throttled to a configurable 1 Hz. Per-class rules retain each source score and model provenance, without averaging scores or requiring model agreement. Missing, stale, failed and insufficient-context states remain independent. Candidate event IDs merge same-class positive windows that overlap or occur within a two-second gap; this can still merge distinct events or split one event and does not count real events reliably. Simulated annotations are used only after inference by the separate evaluation script.

## Navigation experiment

`LidarScan` contains XYZ, identity, integer epoch and relative nanoseconds, original frame and quality statistics; the original range field supports zero-return counts for supported binary PCD layouts. One scan is loaded at a time. `ImuReading` preserves nanosecond timestamps and reports angular velocity in rad/s and acceleration in m/s². After an explicitly empty initialization observation, batches use `(previous_scan, current_scan]` without duplicate consumption. `GpsReading` is a simulated, reference-derived local position; its timestamp, coordinate frame, uncertainty and provenance are retained. Its causal selection has age and stable identity.

`NavigationPipeline` exposes calibration metadata but applies no transformation and does not read reference poses. The two coordinate frames and their relationship remain unverified for fusion. `simulate_gps` alone reads reference poses to create the simulated input; the original reference is evaluation-only.

## Ownership and limitations

Pipelines own their child readers and release them on close, exhaustion, initialization failure, or runtime failure. Use `with` or call `close()`. LiDAR, IMU, GPS, numeric and audio inputs are streamed; manifest entries and one LiDAR scan or observation batch remain in memory. CSV data is validated as read, unless preflight scans it first. Missing files and malformed readings raise errors; no zero replacement or interpolation of live measurements is performed. Replay pacing uses a monotonic clock. The OpenCV preview implements its own pacing with replay pacing disabled.

## Sensor health monitoring

Step 22.8 checks finite, causal, nondecreasing decision and source timestamps, nonnegative consistent ages, frame indices and audio window metadata; invalid timing does not advance content history. Thermal timestamps use the applied playback offset. Acquisition freshness states and per-stream maximum ages take precedence over the monitor's fallback age. Assessments are isolated per modality. A single cached result per sensor/modality reuses quality statistics for the latest measurement ID while freshness is recalculated on every poll. The cache assumes acquisition measurement IDs identify immutable contents; callers must create a new ID for changed data. Recovery is held on repeated polling until a distinct measurement arrives; this is not a reliability ramp.

Image quality statistics use a bounded 128-by-128 stride sample, which can miss small or periodic features and is sensitive to aliasing. Exact full-frame fingerprints on distinct frames avoid treating changes outside that sample as identical, at a measurable cost; identical frames in a static scene still do not establish hardware failure. Replay timestamp alignment is not verified physical synchronization.

`src/sensor_health` adds independent typed observations for availability, freshness, validity, signal quality, temporal stability and AI execution. Each keeps a sensor ID, decision timestamp, measurement age, provenance, metrics and explicit reasons. `PerceptionPipeline` attaches a `SensorHealthReport` to every `PerceptionObservation`; it is observational and does not change model weights, thresholds, scheduling or fusion.

RGB checks use provisional brightness, contrast and finite-difference blur proxies; thermal uses frame validity and contrast; audio checks finite mono samples, energy and clipping; gas and temperature check freshness, finite values and provisional ranges. Rolling content fingerprints have bounded causal history and only flag possible repeated frames/buffers as *data quality* degradation, never as physical failure. Quiet audio, repeated valid values, absent detections and skipped inference are explicitly not automatic failures. YAMNet, AST and Whisper are AI consumers of the one `audio` physical modality. GPS, LiDAR and IMU are intentionally left as extensible modality interfaces pending navigation integration. These statistics cannot reliably diagnose smoke, hardware failure, or real-world sensor health.
# Optional staged speech cues

## Streaming multimodal perception

`PerceptionPipeline` owns a fire `MissionPipeline`, the configured detectors, and additional bounded five-second causal audio readers for AST and optional speech. It emits the original mission observation plus separate component results with status, source playback time, monotonic processing time and age. Detector-specific evidence retains scores, provenance and uncertainty. RGB and thermal pairing may include a later frame within replay tolerance: the decision timestamp is advanced to the latest adjusted frame time, and never moves backward. Environmental evidence retains its original video grouping timestamp. Neither timestamp establishes capture synchronization or spatial registration.

Each model is initialized once per pipeline. Existing detector throttles remain in control; configured rate overrides use the detector's existing interval, with separate YAMNet and AST scheduling. A single speech worker admits at most one outstanding task; busy windows are dropped, late outputs become stale, and cleanup waits for the running task. A new pipeline is required for a new mission. The default thermal palette remains unverified and withholds hotspot candidates. FLAME 3 radiometric images and the Newer College navigation experiment are independent and are not included.

The coordinator returns separate `environment_gas` and `environment_temperature` components, with original reading timestamps and ages recalculated at decision time. An acoustic aggregate can be partial or failed; model-specific states remain available. The AST reader context comes from its model configuration and must satisfy the acoustic minimum. Reader failures are isolated. On replay exhaustion or explicit close, any outstanding speech task is collected in `final_speech_result` with its source time, mission-time age, processing monotonic time and status, including stale or error. Consumers must inspect this final property after `read()` returns `None`; it is not retroactively attached to an earlier observation. Cleanup attempts each owned resource independently.

`AcousticSpeechPerception` composes the existing acoustic classifiers with an independent CPU Whisper/VAD path. Causal speech windows are checked periodically even without a classifier speech hint. Results retain transcript segments, timing, confidence diagnostics and explicit uncertainty; phrase matches are experimental cues, never verified distress. Individual speech failures do not discard acoustic results. See [SPEECH_PERCEPTION.md](SPEECH_PERCEPTION.md).
