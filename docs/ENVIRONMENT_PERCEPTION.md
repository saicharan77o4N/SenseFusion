# Environmental perception and reference context

`EnvironmentDetector` consumes existing `EnvironmentalObservation` objects. Each gas or temperature metric retains the measurement, units, source timestamp, age and provenance, with an independent current, stale, unavailable or invalid state. Only current, finite values within the configured gross physical bounds are evaluated. `no_rule_triggered` is not a safety statement. Missing or stale readings are not replaced by zero and cannot establish current conditions. Acquisition's own CSV parser can still stop on malformed rows (ENV-05).

The configuration contains **experimental demonstration thresholds**, chosen for the simulated scenario. They are not occupational exposure limits, safety thresholds, validated alarms or instructions for real rescue decisions. Rules include their comparison, threshold, severity and experimental basis in each result:

| Metric | Warning | Critical |
|---|---|---|
| CO | >=25 ppm | >=100 ppm |
| H₂S | >=5 ppm | >=10 ppm |
| Oxygen | <=20% or >=23% | <=19% or >=25% |
| Ambient temperature | >=40 °C | >=60 °C |

The default rolling window is 10 seconds, at most 256 unique samples, with at least three samples spanning two seconds. Trend is the change between first and last samples in the window: positive/negative changes meeting each metric's configured delta are rising/falling, otherwise stable. Repeated video observations do not add samples; a stale selection does not add a trend sample. Trends are descriptive, not a dose or forecast. Recreate the detector for replay restart. Abrupt switches near thresholds may chatter; no hysteresis is implemented.

## Occupational references, not detector rules

* [NIOSH Pocket Guide: carbon monoxide](https://www.cdc.gov/NIOSH/NPG/npgd0105.html): recommended exposure limit (REL) time-weighted average (TWA) 35 ppm; REL ceiling 200 ppm; OSHA permissible exposure limit (PEL) TWA 50 ppm; NIOSH IDLH reference 1,200 ppm.
* [NIOSH Pocket Guide: hydrogen sulfide](https://www.cdc.gov/Niosh/npg/npgd0337.html): NIOSH REL ceiling 10 ppm, specified as a 10-minute value; OSHA PEL ceiling 20 ppm and a 50 ppm 10-minute maximum peak; NIOSH IDLH reference 100 ppm. OSHA's peak provision has additional conditions; consult the applicable standard.
* [OSHA 29 CFR 1910.146](https://www.osha.gov/laws-regs/regulations/standardnumber/1910/1910.146) defines oxygen below 19.5% or above 23.5% as a hazardous-atmosphere criterion in its permit-required confined-space context.

TWA values concern exposure over a defined period; ceilings and peak provisions have their own sampling and applicability conditions; IDLH values describe a different reference context. A single instantaneous sample does not establish a TWA or regulatory compliance. This module does not compute exposure dose, assess legal applicability, certify conditions safe, or predict a spatial hazard zone. Ambient temperature alone does not evaluate heat stress.

## Reproduce

From the project root in Windows CMD:

```cmd
.conda-env\python.exe -B scripts\evaluate_environment_detection.py
.conda-env\python.exe -B -m unittest discover -s tests
```

The evaluation reads all 186 simulated 1 Hz observations over 0–185 s and writes `outputs/environment_perception/results.json`. The CSV provenance is `simulated`: readings do not describe the actual fire footage and are not synchronized physical measurements.
