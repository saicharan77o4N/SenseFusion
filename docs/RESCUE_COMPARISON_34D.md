# Step 34D — Rescue intelligence comparative evaluation

## Reproduction

Run `python scripts/evaluate_rescue_intelligence.py --synthetic-only` for the controlled checks and `python scripts/evaluate_rescue_intelligence.py` for the full recorded replay. Results and plots are written to `outputs/rescue_step34d.json`, `outputs/rescue_recorded.png` and `outputs/rescue_synthetic.png`. The recorded arm uses one shared perception/fusion stream with the Step 28 failure schedule. Four negative synchronization pre-roll ticks are processed upstream but excluded from both rescue comparison arms. Recorded fire imagery, simulated environmental readings and audio are not spatially aligned with the independent navigation recordings.

## Recorded comparison

| Metric | Result |
| --- | ---: |
| Processed ticks | 5564 |
| Observed alert occurrences | 13514 |
| Inferred estimate occurrences | 657 |
| Unknown conditions | 42650 |
| Raw alert occurrences (observed + inferred) | 14171 |
| Repeated event IDs | 12916 |
| Cached-only alert occurrences | 12917 |
| Unique alert event IDs | 1255 |
| Accepted tracker observations | 602 |
| Tracks created / evicted | 43 / 0 |
| Raw occurrences minus accepted observations | 13569 (95.75%) |
| Localized events | 0 |

The reduction includes cached, duplicate, expired and other unadmitted observations; it is not a measured duplicate-detection accuracy. Track counts are not unique people or incidents verified against ground truth. Severity occurrence counts: unknown 47621, warning 5155, critical 4045. Unknown conditions are not positive alerts. No ground truth is available to quantify missed critical detections or association accuracy.

| Replay phase | Ticks | Observed | Inferred | Unknown |
| --- | ---: | ---: | ---: | ---: |
| Clean or restoration | 4336 | 11745 | 0 | 32124 |
| RGB blackout | 150 | 0 | 0 | 1500 |
| RGB disconnected | 149 | 0 | 0 | 1490 |
| Audio clipping | 150 | 239 | 0 | 1261 |
| Thermal disconnected | 150 | 525 | 0 | 975 |
| Complete failure | 150 | 0 | 240 | 1500 |
| Gas invalid | 149 | 313 | 177 | 1192 |
| Gas disconnected (also temperature outage) | 150 | 91 | 240 | 1409 |
| Repeated RGB 1 | 90 | 360 | 0 | 540 |
| Repeated RGB 2 | 90 | 241 | 0 | 659 |

Phase labels use the first matching scheduled interval. The complete outage emits no observed alerts; inferred numeric estimates are historical reconstructions, not sensor readings. Sampled lifecycle transitions: 43 new-to-active, 42 active-to-stale. No automatic resolution or eviction was reported. Reports are sampled approximately once per mission second.

## Controlled synthetic evaluation

All 15 checks passed: track count, accepted observations, moving-person association, fire escalation, incompatible and inferred fix rejection, outage aging, stale critical attention, recovery visibility, and six route cases (clear, obstacle, hazard, missing extent, missing coverage, obstacle plus hazard). Synthetic fixes, hazard extent and coverage are supplied by the fixture; no real spatial coverage or flight safety is established. Recovery visibility does not establish reidentification of a prior stale track.

## Performance

| Component | Samples | Median ms | P95 ms |
| --- | ---: | ---: | ---: |
| Adapter | 5564 | 0.14735 | 0.30997 |
| Tracker | 5564 | 0.0132 | 0.0449 |
| Snapshot | 187 | 25.6482 | 52.49966 |
| Priority | 187 | 0.7168 | 1.24754 |

Recorded loop wall time 213.75 s (excluding initial pipeline construction), approximately 0.87x playback for a roughly 185.6 s mission. Process lifetime peak 2193190912 bytes; GPU peak allocated 414492160 bytes. No model load or reader errors reported. Snapshot serialization is not suitable for unconditional camera-rate publication; decouple UI updates from inference and benchmark a compact summary payload. Memory is for the entire process, not isolated rescue tracking.

## Limitations and follow-up

- P1: recorded target localization requires independently synchronized target geometry; no fabricated map coordinates or hazard extents.
- P1: end-to-end real-time performance requires measured product integration and scheduling improvements.
- P2: snapshot cost and negative pre-roll contract need explicit handling in dashboard integration.
- P2: association/ranking validation requires annotated data. Default association window (3 s) is shorter than stale threshold (5 s); reactivation of a stale track by new evidence cannot normally occur with defaults. Recovery can create a new track. Review lifecycle semantics before claiming identity recovery. Bounded severity history and eviction can also remove prior critical evidence; ensure operator-facing retention policy is explicit.
- Existing navigation GPS, IMU, coverage and alternative-path issues remain open. No operational flight validation claimed.
