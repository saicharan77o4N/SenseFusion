# Step 36B.1 recorded fire mission adapter

`create_recorded_fire_runtime()` uses `config/missions/fire_scene_01.json`. It constructs new mission acquisition, perception and sensor health, recovery monitoring, adaptive fusion, missing-sensor inference and rescue tracking on every start. The factory accepts an alternative fire mission configuration and optional perception or scheduled failure-injection configuration. Start, pause, step, resume, assessment and cleanup use the existing runtime API.

All rescue events and reports use the runtime's mission and clock identity. Recorded fire alerts remain unlocalized. Simulated audio and environmental inputs retain their source provenance. The adapter uses the existing rescue event, tracker and prioritization logic.

## Causal publication and assessment

The full upstream pipeline processes each input once, including negative synchronization pre-roll. Negative decision ticks never enter rescue tracking or runtime publication. Signed source times can appear in upstream perception, fusion or inference diagnostics. The rescue event adapter filters negative cached detections and inference sources before creating observations. An estimate whose history includes invalid rescue source times stays in the upstream diagnostics.

The source buffers one prepared observation with a later timestamp to delimit each equal-time group. It compares rounded integer nanoseconds and preserves all group members in input order, including original decision times, source times and measurement identities. The tracker consumes the whole group once at the group's timestamp. Later buffered observations affect the upstream processing stack only. They are added to the tracker on their own published tick. Groups exceeding 32 observations by default, backward time and errors during lookahead fail explicitly. At EOF the last complete group can still be assessed before the following poll completes the runtime.

Per-tick data includes frame metadata, health, effective reliability and recovery, detector outputs, fusion support and evidence, missing-sensor estimates, and incident counts. Raw video, audio arrays, thermal masks and classification score arrays stay upstream. The assessment interface generates tracker histories and ranked incidents for the exact live sample. It checks the tracker's native identity and time before ranking, then validates the priority report before wrapping it. The runtime checks the wrapped report again. Stop or failure invalidates the live sample and clears the lookahead. Acquisition and perception owners attempt remaining reader closures after an interrupt and retain cleanup errors for the runtime to detect, including when cleanup began inside an EOF read.

## Recorded smoke replay

The default configuration processed 165 nonnegative ticks from 0 to 5.472 s and four upstream pre-roll observations. The run had zero timestamp ties. Seven assessments matched the live mission clock and timestamp. The adapter emitted 119 observed and 1,530 unknown rescue event occurrences, with one retained incident track and no localized events. Repeated event occurrences include cached evidence. The run exercised person, fire and thermal inference, nine YAMNet and one AST executions. Speech was disabled by the default configuration. It ended through a clean stop.

| Stage | Median (ms) | P95 (ms) |
| --- | ---: | ---: |
| Source advance, including upstream read and lookahead | 20.733 | 384.882 |
| Runtime poll | 25.903 | 390.150 |
| Runtime payload validation, encoding and parsing, per call | 2.085 | 3.959 |
| Separate compact JSON encoding of each returned tick | 0.584 | 1.273 |
| Source assessment | 1.778 | 2.517 |
| Runtime assessment | 3.173 | 4.483 |

Model and replay startup took 8.20 s. Tick JSON ranged from 42,894 to 63,971 bytes and assessment JSON from 12,915 to 42,738 bytes. The timings are from one local run. Source advance includes creating compact evidence summaries. Poll includes two runtime JSON normalization passes. Assessment timings come from seven requests. The smoke replay exercised real files and models but covered only the opening scene. Controlled regressions exercise tied timestamps, sensor loss, restart, EOF and interrupted cleanup. Performance review remains open under `RUNTIME-03`.
