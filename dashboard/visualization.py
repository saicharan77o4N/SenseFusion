"""Bounded dashboard views of published runtime evidence."""
from math import isfinite
from .spatial import project_navigation

MODALITIES = ("rgb", "thermal", "audio", "gas", "temperature", "gps", "lidar", "imu")
ENVIRONMENT = {"co_ppm": "gas", "h2s_ppm": "gas", "oxygen_percent": "gas", "temperature_c": "temperature"}
NAV_METRICS = {
    "gps": {"speed_m_s": "m/s"},
    "lidar": {"point_count": "points", "valid_ratio": "ratio"},
    "imu": {"sample_count": "samples", "max_acceleration_m_s2": "m/s²", "max_angular_velocity_rad_s": "rad/s"},
}


def number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def seconds_ns(value, now):
    value = number(value)
    if value is None or not 0 <= value <= now / 1e9 + 1.:
        return None
    stamp = round(value * 1e9)
    return stamp if stamp <= now else None


def source_ns(value, now):
    return value if type(value) is int and 0 <= value <= now else None


def labels(values, limit=6):
    return [value[:180] for value in (values or ())[:limit] if isinstance(value, str) and value]


def origin(provenance):
    return {key[:60]: value[:180] for key, value in list((provenance or {}).items())[:8]
            if isinstance(value, str) and value}


def _sensor_rows(current, latest, now):
    deliveries = current.get("sensor_deliveries", {})
    rows = {}
    for modality in MODALITIES:
        delivery = deliveries.get(modality, {})
        rows[modality] = dict(modality=modality, sensor_id=delivery.get("sensor_id"), availability="unknown",
                              health="unknown", freshness="unknown", delivery=delivery.get("status"),
                              reliability=None, eligibility=None, recovery=None, recovery_factor=None,
                              source_timestamp_ns=source_ns(delivery.get("source_timestamp_ns"), now),
                              age_seconds=None, reasons=[])
    report = latest.get("health") or {}
    health = [x for x in report.get("observations", ()) if x["domain"] != "ai_detector"]
    for item in health:
        row = rows.get(item["modality"])
        if row is None:
            continue
        row["sensor_id"] = item["sensor_id"]
        aspect, state = item["aspect"], item["state"]
        if aspect in ("availability", "freshness"):
            row[aspect] = state
        if aspect == "availability" or (aspect == "freshness" and state != "healthy") or (
                aspect in ("validity", "signal_quality", "temporal_stability")
                and state in ("failed", "invalid", "degraded") and row["health"] in ("healthy", "unknown", "degraded")):
            row["health"] = state
        if row["source_timestamp_ns"] is None:
            row["source_timestamp_ns"] = seconds_ns(item["measurement_timestamp_seconds"], now)
        row["age_seconds"] = number(item["measurement_age_seconds"])
        row["reasons"].extend(labels(item["reasons"]))
    for item in (latest.get("reliability") or {}).get("observations", ()):
        if item["domain"] == "physical_sensor" and item.get("metric") is None and item["modality"] in rows:
            row = rows[item["modality"]]
            row.update(reliability=number(item["score"]), eligibility=item["eligibility"])
            row["reasons"].extend(labels(item["reasons"]))
    for item in (latest.get("recovery") or {}).get("observations", ()):
        if item.get("metric") is None and item["modality"] in rows:
            row = rows[item["modality"]]
            row.update(recovery=item["state"], recovery_factor=number(item["recovery_factor"]),
                       reliability=number(item["effective_reliability"]))
            row["reasons"].extend(labels(item["reasons"]))
    for item in (current.get("health") or {}).get("sensors", ()):
        row = rows[item["modality"]]
        rel = item["reliability"]
        age = item["age_ns"]
        states = [item[key] for key in ("availability", "freshness", "validity", "signal_quality", "temporal_stability")]
        worst = next((state for state in ("failed", "invalid", "unavailable", "stale", "degraded") if state in states), states[0])
        row.update(sensor_id=item["sensor_id"], availability=item["availability"], freshness=item["freshness"],
                   health=worst, source_timestamp_ns=source_ns(item["measurement_timestamp_ns"], now),
                   age_seconds=None if age is None else age / 1e9, reliability=number(rel["effective_score"]),
                   eligibility=rel["eligibility"], recovery=rel["recovery_state"],
                   recovery_factor=number(rel["recovery_factor"]), reasons=labels(item["reasons"]))
    for row in rows.values():
        if row["delivery"] in ("frozen", "blackout", "unavailable"):
            if (row["sensor_id"] or "").startswith("ignite_"):
                row["reasons"].insert(0, f'Input delivery: {row["delivery"]}')
            else:
                row["health"] = {"frozen": "stale", "blackout": "invalid", "unavailable": "unavailable"}[row["delivery"]]
                row["reasons"].insert(0, f'Simulator delivery: {row["delivery"]}')
        if deliveries.get(row["modality"], {}).get("waiting_first"):
            row["reasons"].insert(0, "waiting_for_first_measurement")
        if row["source_timestamp_ns"] is not None:
            row["age_seconds"] = (now - row["source_timestamp_ns"]) / 1e9
        row["reasons"] = list(dict.fromkeys(row["reasons"]))[:6]
    return list(rows.values())


def _measurements(current, latest, sensors, now):
    result = []
    for component in ("environment_gas", "environment_temperature"):
        entry = (latest.get("perception") or {}).get(component) or {}
        metrics = entry.get("metrics") or entry.get("evidence") or {}
        for key, modality in ENVIRONMENT.items():
            if key not in metrics:
                continue
            item = metrics[key]
            stamp = seconds_ns(item["timestamp_seconds"], now)
            sensor = sensors[MODALITIES.index(modality)]
            value = number(item["measurement"]) if item["state"] == "current" and stamp is not None and (
                sensor["delivery"] not in ("unavailable", "blackout", "frozen")) else None
            result.append(dict(key=key, modality=modality, value=value, units=item["units"],
                               kind="unknown" if value is None else "observed", state=item["state"],
                               source_timestamp_ns=stamp, provenance=origin(item["provenance"])))
    for item in (current.get("health") or {}).get("sensors", ()):
        modality = item["modality"]
        stamp = source_ns(item["measurement_timestamp_ns"], now)
        eligible = item["freshness"] == "healthy" and item["validity"] == "healthy" and stamp is not None
        for key, units in NAV_METRICS.get(modality, {}).items():
            if key not in item["metrics"]:
                continue
            value = number(item["metrics"][key]) if eligible else None
            provenance = {field: value for field, value in item["provenance"].items()
                          if field in ("source", "dataset", "coordinate_frame")}
            result.append(dict(key=key, modality=modality, value=value, units=units,
                               kind="observed" if value is not None else "unknown", state=item["freshness"],
                               source_timestamp_ns=stamp, provenance=origin(provenance)))
    return result


def project_tick(current, now, mode):
    observations = current.get("observations") or ()
    latest = observations[-1] if observations else {}
    sensors = _sensor_rows(current, latest, now)
    for sensor in sensors:
        modality = sensor["modality"]
        if current.get('configured_modalities') is not None:
            sensor['source'] = 'recorded' if modality in current['configured_modalities'] else 'unavailable'
            if sensor['source'] == 'unavailable':
                sensor.update(health='unknown', reasons=['not_configured'])
        elif (mode == "synthetic" or (mode == "hybrid" and modality in ("lidar", "imu", "gps")) or (mode == "recorded_perception" and modality in ("audio", "gas", "temperature"))
                or (mode == "recorded_navigation" and modality == "gps" and current.get("gps_configured"))):
            sensor["source"] = "simulated"
        elif (mode in ("recorded_perception", "hybrid") and modality in ("rgb", "thermal")) or (
                mode == "recorded_navigation" and modality in ("lidar", "imu")):
            sensor["source"] = "recorded"
        else:
            sensor["source"] = "unavailable"
    measurements = _measurements(current, latest, sensors, now)
    missing = _missing(latest.get("missing") or {}, now)
    by_key = {row["key"]: row for row in measurements}
    for row in missing:
        key = row["key"]
        if key in ENVIRONMENT and row["kind"] == "inferred" and by_key.get(key, {}).get("value") is None:
            by_key[key] = dict(key=key, modality=ENVIRONMENT[key], value=row["value"], units=row["units"],
                               kind="inferred", state="reconstructed", source_timestamp_ns=row["source_timestamp_ns"],
                               provenance=row["provenance"])
    hybrid = {key: current.get(key) for key in ('return_verdict', 'image_motion', 'reference_journey', 'inference_cache_hits')} if mode == 'hybrid' else {}
    if 'return_execution' in current:
        hybrid['return_execution'] = current['return_execution']
    return dict(schema_version=1, mode=mode, sensors=sensors, measurements=list(by_key.values()), **hybrid,
                fusion=_fusion(latest.get("fusion") or {}, now), missing=missing,
                recalibration=None, navigation=project_navigation(current, now))


def _fusion(report, now):
    result = []
    for row in report.get("assessments", ())[:16]:
        contributions = []
        for item in row["contributions"][:20]:
            evidence = item["evidence"]
            stamp = seconds_ns(evidence["source_timestamp_seconds"], now)
            if stamp is None:
                continue
            contributions.append(dict(modality=evidence["modality"], sensor_id=evidence["sensor_id"],
                detector=evidence["detector"], polarity=evidence["polarity"], cached=item["cached"],
                eligible=item["eligible"], weight=number(item["weight"]),
                reliability=number(item["sensor_reliability"]), confidence=number(evidence["model_score"]),
                source_timestamp_ns=stamp, reasons=labels(item["reasons"])))
        result.append(dict(task=row["task"], support=number(row["support"]), coverage=number(row["coverage"]),
                           disagreement=labels(row["disagreement"]), reasons=labels(row["reasons"]),
                           uncertainty=labels(row["uncertainty"]), contributions=contributions))
    return result


def _missing(report, now):
    rows = []
    for group, key_name in (("reconstructions", "metric"), ("inferences", "target")):
        for item in report.get(group, ())[:12]:
            if seconds_ns(item["timestamp_seconds"], now) is None:
                continue
            sources = []
            for source in item.get("sources", ())[:6]:
                stamp = seconds_ns(source.get("timestamp_seconds", source.get("source_timestamp_seconds")), now)
                if stamp is not None:
                    sources.append(dict(sensor_id=source["sensor_id"], source_timestamp_ns=stamp,
                                        detector=source.get("detector"), reliability=number(source.get("reliability"))))
            value = number(item.get("value", item.get("support")))
            kind = item["kind"] if value is not None or group == "inferences" else "unknown"
            if kind == "inferred" and not sources:
                kind, value = "unknown", None
            interval = item.get("uncertainty_range")
            rows.append(dict(key=item[key_name], category=group, kind=kind, value=value, units=item.get("units"),
                             method=item.get("method", item.get("rule_id")),
                             interval=interval, confidence=number(item.get("confidence_weight")),
                             source_timestamp_ns=max((source["source_timestamp_ns"] for source in sources), default=None),
                             provenance=origin(item.get("provenance")), sources=sources,
                             reasons=labels(item.get("reasons") or item.get("assumptions")),
                             uncertainty=labels(item.get("uncertainty"))))
    return rows


def project_incidents(data, now, *, offset=0):
    priority = data.get("priority", data)
    if "incidents" not in priority or priority.get("timestamp_ns") != now:
        return None
    rows = []
    for item in priority["incidents"][offset:offset + 24]:
        event = item["latest_event"]
        if source_ns(event["decision_timestamp_ns"], now) is None:
            continue
        location = event.get("location")
        if location is not None and source_ns(location["timestamp_ns"], now) is None:
            location = None
        evidence = []
        for source in event["evidence"][:6]:
            stamp = source_ns(source["source_timestamp_ns"], now)
            if stamp is not None:
                evidence.append(dict(sensor_id=source["sensor_id"], detector=source["detector"],
                    modality=source["modality"], source_timestamp_ns=stamp, cached=source["cached"],
                    confidence=number(source["model_score"]), provenance=origin(source["provenance"]),
                    evidence_id=source.get("evidence_id"), measurement_id=source.get("measurement_id")))
        track = item.get("track") or {}
        rows.append(dict(id=item["incident_id"], event_id=event.get("event_id"),
            event_timestamp_ns=event["decision_timestamp_ns"], track_id=item["track_id"], kind=item["kind"],
            semantic=item["semantic"], severity=item["severity"], state=item["state"],
            information_kind=item["information_kind"], evidence_status=item["evidence_status"],
            last_seen_ns=source_ns(item["last_seen_ns"], now), first_seen_ns=source_ns(track.get("first_seen_ns"), now),
            reliability=number(item["reliability"]), priority=number(item["priority_score"]),
            priority_components=item.get("priority_components", {}), evidence_weight=number(item.get("evidence_weight")),
            review=item["stale_high_severity_attention"], location=location,
            localization_reason=event["localization_reason"], evidence=evidence,
            uncertainty=labels(event["uncertainty"]), reasons=labels(event["reasons"])))
    return dict(total=len(priority["incidents"]), rows=rows)
