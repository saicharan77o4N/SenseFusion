# Missing-sensor synthetic evaluation

Run `.conda-env\python.exe scripts/evaluate_missing_sensor.py`. Twelve short synthetic series combine four random seeds with constant, linear and noisy patterns. Each metric has eight observed samples followed by a four-second simultaneous outage. Held-out values are kept outside perception, fusion and reconstruction, and compared only after each prediction. This small, dependent synthetic exercise is not a real sensor or rescue-domain validation.

Both methods produced 12/12 estimates per metric at each of 1, 2 and 3 seconds and abstained on all 12 at 4 seconds. Default persistence was selected because its combined 1–3 second error was lower than two-point trend extrapolation for every metric in this synthetic set:

| Metric | Persistence MAE / RMSE | Trend MAE / RMSE | Units |
|---|---:|---:|---|
| CO | 0.369 / 0.532 | 0.719 / 1.382 | ppm |
| H2S | 0.144 / 0.213 | 0.247 / 0.546 | ppm |
| Oxygen | 0.0345 / 0.0489 | 0.0729 / 0.1413 | percentage points |
| Temperature | 0.165 / 0.217 | 0.184 / 0.383 | °C |

Persistence MAE at 1 / 2 / 3 seconds was CO 0.307 / 0.373 / 0.428 ppm; H2S 0.114 / 0.134 / 0.184 ppm; oxygen 0.0238 / 0.0358 / 0.0441 percentage points; and temperature 0.119 / 0.187 / 0.188 °C. The evaluator prints RMSE and availability at each horizon for both methods. Persistence may perform poorly on unrepresented rapid changes; trend remains configurable, not assumed superior.

After the focused correction, the inference-only repeated-report benchmark measured 0.0591 ms median and 0.0791 ms p95 over 5,000 calls on the test machine; this excludes perception, health and fusion processing. Synthetic scream, fire-crackle, RGB fire and smoke cues each yielded 0.4 provisional support under the demonstration inputs. When local Step 20 staged-speech results were available, three of seven staged clips contained successful positive phrase cues and each yielded a possible-human inference in a synthetic missing-RGB context. The other four produced no positive cue. Only stored detector outputs were used; evaluation labels and intended text were not passed to inference. The clips are staged text-to-speech, not independent real rescue audio.

The default three-second horizon, three-sample minimum, ten-second history age and two-second maximum sample gap are provisional. Metric-specific floor/growth values are CO 0.5/0.3 ppm, H2S 0.1/0.1 ppm, oxygen 0.05/0.05 percentage points and temperature 0.2/0.15 °C, with growth per second. Intervals are heuristic residual-and-age bands, not calibrated prediction intervals; none establishes safety or replaces physical readings. Holdout errors and availability were unchanged by this correction for the regularly sampled synthetic series.
