# Step 28 comparative evaluation

This is an engineering demonstration on one unlabeled FLAME 2 video mission, not a rescue accuracy study. RGB and thermal are recorded video; gas, temperature and mission audio are simulated. Their capture alignment is unverified. The default speech detector is disabled in the complete mission run. Results, individual horizons, settings and failure intervals are in [STEP28_RESULTS.json](STEP28_RESULTS.json); the separate first-20-second clean run is in [STEP28_CLEAN.json](STEP28_CLEAN.json).

Run from the repository root using the existing environment:

```powershell
.\.conda-env\python.exe scripts/evaluate_comparative.py --output docs/STEP28_RESULTS.json
.\.conda-env\python.exe scripts/evaluate_comparative.py --end-seconds 20 --output docs/STEP28_CLEAN.json
.\.conda-env\python.exe scripts/evaluate_detector_revisions.py
.\.conda-env\python.exe scripts/evaluate_schedule_slice.py
.\.conda-env\python.exe -m unittest discover -s tests
.\.conda-env\python.exe -m pip check
```

The mission uses `config/missions/fire_scene_01.json`, `config/perception_pipeline.json`, `config/fusion.json`, `config/missing_sensor.json`, and `config/recovery.json`; model thresholds and default rates are unchanged. One perception pass delivers identical measurements, model outputs and decision timestamps to all arms. The fixed arm assigns eligible physical sensors weight 1; the adaptive arm uses the existing reliability scores; the complete arm adds recovery, missing-sensor inference and recalibration. All use the same availability, freshness, validity, detector-execution, signal-usability and cache checks, detector scores, fusion formula and two-second fusion lifetime. Known failure labels are used only by the playback injector and evaluator; fusion and inference receive no schedule or annotations. The clean run is before the first injection. The full run covers RGB blackout and disconnection, audio clipping, thermal disconnection, all modalities disconnected, invalid gas, simultaneous gas/temperature disconnection, repeated RGB interruptions and restoration. Explicit acquisition unavailability is not evidence of independently diagnosed hardware failure.

## Comparison

The full run processed 5,568 observations, or 55,680 task assessments per arm. Coverage is mean effective execution coverage over all ten tasks; support availability is the fraction of task assessments with direct positive support, and abstention is the complement. Neither is detection accuracy or a probability. Empty detections are not negative evidence.

| Configuration | Mean coverage | Direct support available | Abstentions | Invalid eligible contributions |
|---|---:|---:|---:|---:|
| Fixed | 0.6780 | 13,035 | 42,645 | 0 |
| Adaptive | 0.6757 | 13,035 | 42,645 | 0 |
| Complete | 0.6646 | 12,990 | 42,690 | 0 |

The invalid-contribution audit checks eligible contributions against the corresponding current reliability gate; it is not an independent validation of the health assessments. No inferred-origin eligible contribution was recorded as direct evidence. The complete arm separately emitted 20,272 observed, 657 inferred and 1,343 unknown numerical reports, and 30 observed, 3,759 inferred and 18,483 unknown cross-modal reports. Counts are per decision and not independent events. In the clean first 604 observations, fixed/adaptive coverage was 0.7250 versus 0.6923 complete, with 483 direct-support assessments in each. Startup recovery contributes to the difference. Complete SenseFusion does not outperform the baseline on direct availability or coverage in this run.

During complete disconnection, all arms had zero direct coverage and abstained on all 1,500 task assessments. During audio clipping, fixed/adaptive/complete mean coverage was 0.7160/0.6384/0.5222 respectively. All scheduled failures produced the corresponding health warning in this run: elapsed mission time to warning was about 0.007–0.033 s for disconnections, blackout and injected invalid gas, and 0.546 s for clipping. This is sampled replay timing, not proof of physical fault detection. No scheduled warning was missed in these intervals; actual fire, people and acoustic-event recall and unsupported event rates cannot be determined without independent labels. The evaluator reports unknown separately and does not infer a missed real event from absent detections.

After complete disconnection ended, RGB/thermal reached restored in 0.419 s and audio/gas/temperature in 2.020 s. Individual RGB disconnection took 0.402 s; gas invalidity 2.040 s; repeated RGB interruptions 0.410 and 0.415 s. Blackout was classified as signal degradation without a hard recovery transition; its first normal report after the interval is not a measured recovery ramp. Audio context withholding and cadence affect these durations. Over the full run 657 unique numerical predictions were issued and **zero** matched a later eligible same-sensor observation at exactly the target timestamp, so the practical match rate was 0/657. CAL-01 remains open.

## Withheld simulated environmental measurements

For each metric, the evaluator selects four windows from the existing simulated mission CSV: lowest total variation, greatest rise, greatest fall and greatest total variation over four seconds. The selection uses withheld values only in the evaluation driver, after which eight prior observations are supplied to each method and all four outage values are withheld from perception and inference. Selection is deliberately illustrative and biased toward extremes; rapid and falling windows can be the same. Each method predicts at horizons 1–3 s and abstains at 4 s (12 of 16 opportunities per metric). The table aggregates those four selected windows; the JSON retains each prediction, horizon, withheld value and range-coverage result.

| Metric (unit) | Persistence MAE / RMSE / range coverage | Trend MAE / RMSE / range coverage |
|---|---:|---:|
| CO (ppm) | 5.2972 / 6.6593 / 50% | 0.4886 / 0.5490 / 100% |
| H2S (ppm) | 0.4758 / 0.5966 / 50% | 0.0716 / 0.0954 / 100% |
| Oxygen (percentage points) | 0.1096 / 0.1350 / 100% | 0.0148 / 0.0161 / 100% |
| Temperature (°C) | 1.6715 / 2.0836 / 50% | 0.1536 / 0.1828 / 100% |

Trend was better on the aggregate selected windows, while persistence was better in each selected stable window. These small, overlapping, extreme-selected simulated samples do not justify changing the persistence default. The ranges are heuristic, and these coverage fractions are not calibrated interval coverage.

## Latency and detector transitions

The complete shared-pass comparison took 225.30 s including 4.38 s initialization for 185.60 s of mission time; this includes running all three fusion arms, so it is not single-configuration production throughput. Perception read latency was 11.62 ms median / 279.13 ms p95. The per-observation sum of perception read, recovery, complete-arm fusion, inference and recalibration was 13.50 / 280.84 ms; this composed latency excludes comparison bookkeeping and the other two arms, and is not a separate single-arm wall-clock measurement. Health alone was 6.17 / 7.63 ms; reliability scoring 0.201 / 0.317 ms; adaptive fusion 1.47 / 2.04 ms; recovery 0.090 / 0.140 ms; missing-sensor inference 0.110 / 0.199 ms; and recalibration 0.040 / 0.155 ms. These are per observation and measured within the shared run. Fire inference was the largest individual inference cost, median 274.32 ms / p95 303.74 ms; AST was 119.01 / 191.11 ms. Process working set was 2.00 GB, lifetime peak 2.20 GB, and GPU allocator peak 0.414 GB; CUDA reported 6.85 GB free of 8.55 GB at the final measurement.

The separate first-20-second perception-only scheduling experiment is in [STEP28_SCHEDULING.json](STEP28_SCHEDULING.json). Default rates ran at 0.85× mission speed excluding initialization; reducing only person 5→2.5 Hz and fire 2→1 Hz ran at 1.24× on that slice. This is a short sequential throughput experiment, with default first and the reduced-rate run second; runtime and device warm-up may affect the comparison. There were 101→51 person and 41→21 fire inferences; missed-event effects were not measured. It does not justify changing the default.

The real-backend probe in [STEP28_DETECTOR_REVISIONS.json](STEP28_DETECTOR_REVISIONS.json) ran RGB, YAMNet, AST and Whisper on actual model artifacts. Revisions of the same physical input returned skipped/repeated with no old boxes, scores or speech segments; an unavailable input returned unavailable and a later new input was processed. In a separate speech-enabled simulated-audio replay, YAMNet and AST reported unavailable throughout the disconnection and in-flight Whisper results were superseded at clipping restoration and disconnection. The two completed no-speech results had mission-time ages of 0.038 and 0.047 s; two superseded results had ages of 0.507 and 0.508 s. This is not exhaustive verification of every same-timestamp manual transition, backend, in-flight timing or content revision. DET-REV-01 remains open. Fusion uses a 2 s evidence lifetime while the speech worker permits results up to 5 s; two no-speech completions are insufficient to select a new lifetime or validate recall, so both settings remain unchanged.
