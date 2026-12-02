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

## Navigation experiment

`LidarScan` contains XYZ, identity, integer epoch and relative nanoseconds, original frame and quality statistics; the original range field supports zero-return counts for supported binary PCD layouts. One scan is loaded at a time. `ImuReading` preserves nanosecond timestamps and reports angular velocity in rad/s and acceleration in m/s². After an explicitly empty initialization observation, batches use `(previous_scan, current_scan]` without duplicate consumption. `GpsReading` is a simulated, reference-derived local position; its timestamp, coordinate frame, uncertainty and provenance are retained. Its causal selection has age and stable identity.

`NavigationPipeline` exposes calibration metadata but applies no transformation and does not read reference poses. The two coordinate frames and their relationship remain unverified for fusion. `simulate_gps` alone reads reference poses to create the simulated input; the original reference is evaluation-only.

## Ownership and limitations

Pipelines own their child readers and release them on close, exhaustion, initialization failure, or runtime failure. Use `with` or call `close()`. LiDAR, IMU, GPS, numeric and audio inputs are streamed; manifest entries and one LiDAR scan or observation batch remain in memory. CSV data is validated as read, unless preflight scans it first. Missing files and malformed readings raise errors; no zero replacement or interpolation of live measurements is performed. Replay pacing uses a monotonic clock. The OpenCV preview implements its own pacing with replay pacing disabled.
