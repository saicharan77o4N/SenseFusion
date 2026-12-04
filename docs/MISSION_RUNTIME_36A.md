# Step 36A — Mission runtime lifecycle

The Day 5 runtime defines an interface for recorded fire perception, recorded navigation and a synthetic integrated mission. These are separate modes, not synchronized recordings of the same scene. `MissionDefinition` sets the dataset/mission ID and mode. Every `start()` or `restart()` generates a new `MissionIdentity` with a fresh clock ID; only the synthetic integrated mode has `synthetic=True`. The recorded fire mission still contains simulated audio/environment inputs and recorded navigation can contain simulated GPS; adapters must preserve that per-source provenance.

## Lifecycle and source contract

Construct `MissionRuntime(definition, factory)`. The factory receives the new `MissionIdentity` and constructs fresh acquisition, detectors, recovery/fusion state, tracking and navigation state as appropriate for the adapter. The factory must clean up any partially initialized resources if construction fails. It must not reuse an existing mission controller across runs.

A source exposes `advance() -> MissionSample | None`, `assess(sample) -> MissionSample`, and `close()`. `None` means normal EOF; source errors must raise. Each sample includes the exact run identity, nonnegative integer timestamp in nanoseconds and a JSON-compatible dictionary. Decision timestamps strictly advance. Perception adapters must process upstream synchronization pre-roll but exclude negative rescue/runtime ticks; navigation adapters retain recorded epoch nanoseconds. Do not compare raw timestamps across missions. Elapsed time in runtime snapshots is relative to the first admitted tick, not absolute mission time.

Step 36B adapters must handle timestamp ties explicitly, including ties introduced by converting perception seconds to integer nanoseconds. Group equal-time observations into one runtime decision while preserving each distinct source observation, its identity and original measurement time. Discarding an entry requires evidence that it repeats the same observation. If a source cannot represent the group faithfully, surface a source error. Keep the original timestamps and publish one decision per timestamp.

- `start(paused=False)`: open a fresh source without consuming a tick.
- `poll()`: one decision in running state; `pause()` stops consumption, `step()` consumes one decision while remaining paused, `resume()` resumes.
- `assess()`: separately produce a report for the exact current live sample; never retrieve a cached route result. `assessment_due` is a cadence hint (one second of mission time by default), not an automatic scheduler. The caller may assess sooner on a control or state transition.
- `stop()`: close active resources and invalidate live data. `restart()` closes the old source before constructing a new one. EOF, stop and error never present the old tick as current; the last timestamp/count remain historical metadata.

The runtime is cooperative and synchronous, with no thread, automatic pacing or wall-clock sleep. Serialize caller operations. Pausing does not advance the recorded mission clock or prove real-world evidence freshness. A dashboard should label paused/historical data accordingly.

## Failure and reporting contract

A failed open, read, sample validation or assessment transitions to `failed`, clears live data and attempts cleanup. Errors retain stage, type and message. A close error is recorded alongside any processing error. `KeyboardInterrupt` propagates after best-effort cleanup. If processing and cleanup are both interrupted, the processing interrupt remains primary and both are recorded. A failed or interrupted close sets `cleanup_uncertain` and blocks reopening this runtime. Interruption before a factory returns a source also sets `cleanup_uncertain` because the runtime cannot confirm release of resources acquired inside the factory. The factory retains responsibility for partial construction.

Source errors are distinguishable from normal EOF. `assess()` returns `None` on ordinary failure, and callers inspect `snapshot()` for details. Invalid lifecycle calls raise. Snapshot and report payloads are detached JSON values. All mapping keys must already be strings, including inside nested arrays or tuples, and numeric values must be finite. Default encoded limits are 512 KiB per tick and 16 MiB per assessment. The checks bound the returned payloads. Source memory and intermediate serialization allocations depend on the adapter and payload.

Step 36B adapters must call `validate_report_identity(report, mission=live_sample.mission, timestamp_ns=live_sample.timestamp_ns)` on the raw controller report before constructing its `MissionSample` envelope. The report must carry its own mission ID, clock ID, synthetic flag and exact integer decision timestamp. An envelope alone cannot establish the report's origin or freshness. The generic runtime also enforces this check on assessment payloads declaring `assessment_status='current_tick_only'`, including Step 35 reports. Generic payloads can retain their existing shape.

The dashboard must invalidate an old assessment on mission/clock change, decision advancement or terminal state. A report matches a current snapshot only by exact run identity and timestamp; no earlier route is retained as current. Keep integer epoch nanoseconds on the Python side; a future JavaScript transport must encode nanosecond identities as strings or otherwise preserve exact integer precision. Do not use rounded browser numbers to match evidence.

## Verification scope

The 34 runtime tests cover lifecycle, restart clock isolation, EOF, cleanup failures and interrupts, monotonic time, JSON and payload limits, snapshot isolation, and assessment cadence. Genuine Step 35 reports exercise both successful validation and rejection when a current envelope contains stale or foreign data. Real-model adapters and dashboard wiring are subsequent Day 5 work.

For performance review, `poll()` performs JSON serialization and parsing for both admission and the returned snapshot. The independent review measured about 1.96 ms median for `poll()` and 0.96 ms for `snapshot()` with a synthetic 500 KiB payload before the key-validation correction. Repeated `assess()` calls at the same tick rerun the source assessment. Measure both costs with real adapter payloads and dashboard request patterns. [Issue register](ISSUE_REGISTER.md)
