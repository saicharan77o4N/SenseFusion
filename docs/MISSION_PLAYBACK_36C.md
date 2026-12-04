# Step 36C mission playback pacing

`PlaybackController(runtime, speed=1, clock=time.monotonic_ns)` exclusively owns an idle runtime. Its caller serializes recurring work through the controller. The controller rejects concurrent or reentrant operations and creates no background workers. Recorded sources should use unpaced acquisition so that the controller is the only wall-clock pacer.

Use `start`, `pause`, `resume`, `step`, `stop`, `restart` and `set_speed` for controls. Speeds are 0.5, 1, 2 and 4, with `None` for unpaced evaluation. Each `poll()` reads or releases at most one decision. When the source returns a tick ahead of its release deadline, the controller holds that tick privately and returns the previous published snapshot with `wait_ns`. The caller may schedule its next poll after that interval. Polling again early uses the staged tick and performs no additional source read. Source timestamps remain exact. Single-step publishes one decision while paused, including an already staged decision if present.

Relative source time determines wall-clock spacing. Resume and speed changes establish a new anchor at the last published source tick. Each release starts the next interval from its actual wall-clock time. A slow read or a late wake-up therefore postpones later releases without building a catch-up queue. `achieved_speed` is published source time divided by wall time between the anchor and the latest release. `last_release_lag_ns` is the latest release's wall-clock lateness versus the ideal schedule at the requested speed since that anchor. This includes accumulated processing and caller delay. Unpaced playback has no target lag.

Call `assess()` independently, preferably just after publication when `assessment_due` is true. It delegates to the runtime's mission-time cadence. Automatic requests deduplicate a published tick. `force=True` or `invalidate_assessment()` permits a repeat. Assessment is unavailable while the runtime holds an unpublished tick or a navigation return control is pending. Navigation return requests and cancellations use their existing next-tick semantics. Queue them after publication, since a staged tick has already been computed. The status tracks assessment attempts and their total wall time without storing results.

A consumer can display an assessment only while its mission, clock, published timestamp and `assessment_revision` match an active visible snapshot. Paused displays should identify replay state. EOF, stop, failure or restart remove live data. Stopping with a staged tick discards that tick and preserves only timestamps and counts that were already published. Cleanup errors and interruptions follow the underlying runtime contract.

Python payloads keep integer nanoseconds. `browser_payload()` emits decimal strings for JSON fields named `*_ns`, including arrays within those fields, while preserving nulls. A browser should retain those strings for identity comparisons or parse them with `BigInt` for arithmetic. Dashboard transport and rendering are further integration work.

## Local recorded smoke checks

Each run started at the opening of the indicated recording. The driver slept for the reported wait interval, invoked assessment when due and verified strictly increasing published timestamps and matching assessment identities. The fire run used the same controller with its wall-clock deadline disabled.

| Recording | Ticks | Requested | Achieved | Peak release lag | Assessments | Median / max assessment wall time |
|---|---:|---:|---:|---:|---:|---:|
| Original navigation | 18 | 1× | 0.915× | 158.7 ms | 2 | 21.43 / 23.70 ms |
| Extended navigation | 24 | 4× | 1.654× | 815.9 ms | 3 | 15.95 / 20.01 ms |
| Fire perception | 24 | Unpaced | 0.647× | — | 1 | 2.71 / 2.71 ms |

These short runs include local inference and acquisition cost, assessment work, caller timing and Windows scheduling delay. They establish observed behavior for the sampled windows. The deterministic tests cover all four paced speeds and unpaced operation. Sustained benchmark results remain open under `RUNTIME-03`.
