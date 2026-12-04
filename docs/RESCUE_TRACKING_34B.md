# Step 34B rescue event tracking and hazard map aggregation

Create a `RescueTracker(mission, config)` for each `MissionIdentity`. Feed it Step 34A events with `update(now_ns, events)`. Use an empty update to advance the same mission clock during a sensor outage. Each batch is checked for mission and clock identity and causal timestamps before the tracker consumes it. Use `snapshot()` for JSON-compatible data or `to_json()` for serialization.

## Association and alert counts

Tracks associate events of the same kind, semantic, information kind and inference method from a shared physical source. New source timestamps must fall within the association time window. Localized matches require the same spatial reference, which includes mission, clock, frame, physical origin and segment. The tracker checks distance and both fixes' position uncertainty, then prefers the closest eligible track. The latest accepted fix represents the track's position. Unlocalized image tracks instead use bounding-box intersection over union on the same imager. Source-level gas, thermal, temperature and acoustic incidents and qualitative inferences can associate without boxes when their source and event semantics match. These associations are provisional, especially with nearby or crossing targets and across occlusion. The snapshot contains observation counts per track.

The tracker uses recent event IDs, source evidence IDs and physical measurement keys to suppress repeated or overlapping evidence. Same-time, strongly overlapping image detections from the same physical source can also be suppressed. Distinct same-frame boxes can open separate tracks. Cached-only events, unknown observations and expired source evidence do not create or refresh tracks. An independent eligible 3D fix for the latest unlocalized observation can attach to that observation using the same event identity without increasing its count or changing its source time.

## Lifetime and bounds

Active tracks become stale when their most recent accepted source measurement reaches the stale threshold. Further eligible observations can reactivate a stale track within the association window. Resolution requires `resolve(track_id, now_ns, provenance=...)` with an explicit caller-supplied confirmation. Sensor outages and the passage of time only age tracks. A new observation after a resolved track's closure can start a new track.

Defaults retain up to 256 tracks, 16 observations per track and 4,096 deduplication keys. Deduplication applies within that bounded history and is further constrained by source freshness. When the track limit is reached, the tracker evicts resolved records first, then stale records, then the oldest active record. The snapshot includes the eviction total. Lifetime count and first-seen time remain available for surviving tracks when older observations leave their histories. `TrackingConfig` also controls source freshness (2 s), association time (3 s), staleness (5 s), spatial distance (1.5 m), spatial uncertainty (2 m), image overlap (0.3) and duplicate image overlap (0.9).

## Map and incident feed

Each spatial layer contains localized hazards and other localized tracks that share a spatial reference. Inferred incidents remain in the separate unlocalized incident feed under the Step 34A geometry contract. Both feeds retain track state, first and last source timestamps, observation count, severity history, and recent evidence with reliability, uncertainty and provenance. Stale and resolved locations are historical. Synthetic provenance is retained at mission and fix level.

Localized hazard tracks are point observations with uncertainty. Hazard volume and coverage require independent evidence. Incident and track counts describe associations in this tracker. Estimates of unique people require separate identity validation. Recorded fire and navigation missions continue to use separate identities, so the current fire replay contributes unlocalized incidents. Rescue prioritization and route-planner integration are scheduled for Step 34C. [Step 34A event model](RESCUE_EVENTS_34A.md)
