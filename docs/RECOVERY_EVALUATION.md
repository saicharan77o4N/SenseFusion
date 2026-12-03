# Recovery and recalibration demonstration

Run `.conda-env\python.exe scripts/evaluate_recovery.py`. This is a synthetic controlled replay, not a full mission benchmark or independent validation.

An individual RGB outage at mission times 2–4 produced recovery factors 0 at the first returning sample at 4, 0.667 at 5, and 1.0 (`restored`) at 6. In the simultaneous-outage example, RGB/thermal, gas and temperature first returned at 4 with factor 0; at 5 their factors were 0.667, 0.5 and 0.5 respectively; all reached 1 at 6. Audio remained unavailable at 4 because the causal context overlapped the outage, then had factors 0, 0.667 and 1 at 5, 6 and 7. Replacing RGB at 8 restarted that stream at factor 0. Actual results depend on sampling cadence, quality and timing settings.

In the unstable numerical scenario, three successive outages interrupted recovery. Each first return had factor 0, repeated polls did not advance it, and subsequent stable samples reached 0.5 at 7, restored at 8 and normal at 9. Three deliberately delayed, timestamp-matched CO observations yielded predicted/observed pairs 1/3, 3/5 and 5/7 ppm. Signed errors were +2 ppm each, with MAE 2 ppm and RMSE 2 ppm; after three matches the configured uncertainty expansion was 2 ppm. These staged comparisons are illustrative, not a calibrated error estimate.

The evaluator measured recovery-only median/p95 0.0543/0.0992 ms and recalibration-only 0.0361/0.0657 ms over 1,000 repeated reports on the test machine. These timings exclude acquisition, perception, fusion and model inference.

Predictions target their issue timestamp; matching requires a later delivered eligible observation for the same sensor and the same source timestamp within tolerance. No interpolation or nearest-neighbour matching is performed. Consequently, ordinary differently sampled streams may yield few or no matches. Error histories, pending predictions and deduplication are bounded. Error bands and recovery factors are provisional engineering measures, not probabilities, calibrated prediction intervals or safety certification.

The complete recovery, fusion, missing-sensor and recalibration pipeline has a regression for the three compatible delayed CO observations described above. A separate ordinary restoration example issues a prediction at 4 seconds and receives the next measurement at 5 seconds; it produces no comparison because the timestamps differ. Delayed delivery of an observation at the prediction target is required for a match under the current rule.

The stored prediction record retains the adjusted uncertainty range actually issued; the original reconstruction remains unchanged. Calibration rejects inconsistent fusion, perception and missing-sensor decision timestamps. After the final Step 27 correction, the complete suite passed 225 tests and `pip check` reported no broken requirements.
