# Step 34A rescue events and spatial evidence

`events_from_fusion(fused, mission, missing=None)` consumes one `FusedObservation` and, optionally, its matching `MissingSensorReport`. Bind the `MissionIdentity` to the configured input at the replay boundary. Use the mission ID from its configuration and a clock ID unique to the replay and time basis. Upstream perception reports use mission-relative seconds, which the adapter converts to integer nanoseconds. Spatial producers must express their timestamps on that same clock. Navigation's recorded epoch timestamps require an independently established time relationship before comparison.

## Event records

The model covers person, fire, smoke, thermal hazard, distress, explosion-like sound, hazardous gas and temperature alerts. Eligible positive evidence produces an observed candidate per source detection. A candidate retains sensor reliability and model score separately from task-level fusion support. Source timestamps, detector and measurement identities, cached status, bounding boxes and provenance remain available. The adapter carries current environmental severity and rule identity when the underlying metric matches the evidence. Alert severity is unknown when the source supplies none.

The missing-sensor report can contribute inferred person, fire and thermal candidates. Inferred numeric reconstructions retain units, uncertainty ranges, source measurements and method as `measurement_estimate` records with unknown severity. A general combustion-environment inference makes no gas or temperature alert. Missing or ambiguous task evidence can produce an unknown event. Explicit negative support alone produces no positive event.

Event IDs identify evidence snapshots within a mission and clock. Cached detections retain their evidence IDs and original measurement times. This can help consumers recognize repeated evidence across ticks. Tracking and map aggregation are scheduled for Step 34B.

## Localization contract

Each event starts unlocalized. `event.with_spatial_evidence(observation, reference)` returns a new snapshot. The observation must supply a target 3D fix, uncertainty in metres, an independent measurement ID and a provenance description. Supported spatial methods describe surveyed fixes, range with bearing, triangulation, or synthetic truth. The producer is responsible for the target association, geometry, calibration and synchronization. A navigation decision can supply the expected frame, physical origin and segment through `SpatialReference.from_navigation`. That method supplies frame identity only. The target coordinates always come from the spatial observation.

The observation must identify the event's specific observed positive source evidence and its exact source timestamp. The event, spatial observation and destination reference must agree on mission and clock identity. Frame, physical-origin convention and segment must match exactly. Both spatial and target measurements must be causal and fresh relative to the event decision. The default age limit is one second and the default synchronization tolerance is zero. A producer can supply a nonzero tolerance when it has a justified synchronization bound. Missing, stale, unsynchronized and incompatible evidence leaves the event unlocalized with a reason. Inferred and unknown events remain unlocalized.

The fire recording and the navigation recordings use separate mission identities. Equal elapsed times or matching frame names cannot establish a relationship between them. The simulator supplies its own mission and clock and sets `synthetic=True`. Synthetic truth fixes require that flag and retain their method and provenance in the serialized record.

## Consumer interface

`to_dict()` and `to_json()` emit schema version 1 with the mission and clock, information kind, detection evidence, confidence and uncertainty fields, explicit localization status, and the spatial observation or `null`. A localized point and its uncertainty can support a map marker. Route validation also requires independently supported hazard extent and current evidence eligibility. A point event supplies neither an observed hazard volume nor a coverage claim. The current recorded datasets supply no verified target-level spatial association across perception and navigation.
