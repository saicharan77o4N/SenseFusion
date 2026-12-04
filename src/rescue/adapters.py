"""Translate eligible fusion evidence and causal inference into rescue events."""

from dataclasses import replace
from hashlib import sha256
import json

from src.fusion.models import EvidencePolarity
from src.fusion.missing import InformationKind, MissingSensorEngine

from .models import EventEvidence, EventKind, RescueEvent, _finite


TASKS = {
    "person": EventKind.PERSON,
    "fire": EventKind.FIRE,
    "smoke": EventKind.SMOKE,
    "thermal_hazard": EventKind.THERMAL_HAZARD,
    "distress": EventKind.DISTRESS,
    "explosion_like": EventKind.EXPLOSION,
    "gas_co": EventKind.HAZARDOUS_GAS,
    "gas_h2s": EventKind.HAZARDOUS_GAS,
    "gas_oxygen": EventKind.HAZARDOUS_GAS,
    "temperature_hazard": EventKind.TEMPERATURE_ALERT,
}
INFERENCE_TASKS = {
    "human_presence": "person", "combustion_activity": "fire", "thermal_hazard": "thermal_hazard",
}


def _id(*parts):
    return sha256(json.dumps(parts, separators=(",", ":")).encode("utf-8")).hexdigest()


def _ns(seconds):
    if not _finite(seconds) or seconds < 0:
        raise ValueError("Expected finite nonnegative mission seconds")
    return round(seconds * 1_000_000_000)


def _evidence(raw, *, reliability=None, cached=False, reasons=()):
    stamp = _ns(raw.source_timestamp_seconds)
    return EventEvidence(
        _id(raw.task, raw.sensor_id, raw.detector, raw.measurement_id, raw.content_revision,
            raw.semantic, raw.detection_id, stamp),
        stamp, raw.sensor_id, raw.modality, raw.detector, raw.semantic,
        measurement_id=raw.measurement_id, content_revision=raw.content_revision, detection_id=raw.detection_id,
        reliability=reliability, model_score=raw.model_score, measurement=raw.measurement, units=raw.units,
        bbox_xyxy=raw.bbox_xyxy, spatial_scope=raw.spatial_scope, polarity=raw.polarity.value,
        measurement_status=raw.measurement_status, origin=raw.origin, cached=cached,
        provenance={"model": dict(raw.model_provenance or {}), "sensor": dict(raw.sensor_provenance or {})},
        reasons=tuple(dict.fromkeys((*raw.reasons, *reasons))),
    )


def _metric_context(perception, raw):
    component = perception.components.get(raw.detector)
    metrics = getattr(component, "evidence", None)
    metric = metrics.get(raw.semantic) if isinstance(metrics, dict) else None
    if (metric is None or metric.sensor_id != raw.sensor_id or metric.state != "current"
            or metric.timestamp_seconds != raw.source_timestamp_seconds or metric.measurement != raw.measurement):
        return "unknown", (), {}
    return metric.severity, metric.uncertainty, {
        "rule_ids": [rule.rule_id for rule in metric.triggered_rules],
        "rule_basis": [rule.basis for rule in metric.triggered_rules],
    }


def events_from_fusion(fused, mission, *, missing=None) -> tuple[RescueEvent, ...]:
    """Adapt one tick from a mission's fusion pipeline and optional missing report."""
    perception, report = fused.perception, fused.fusion
    now = perception.timestamp_seconds
    stamp = _ns(now)
    if report.timestamp_seconds != now or (missing is not None and missing.timestamp_seconds != now):
        raise ValueError("Rescue inputs must share the perception decision timestamp")
    mission_key = (mission.mission_id, mission.clock_id, mission.synthetic)
    events = []
    inferences = {} if missing is None else {
        INFERENCE_TASKS[i.target]: i for i in missing.inferences if i.target in INFERENCE_TASKS
    }
    source_contributions = {} if not inferences else {
        id(c.evidence): c for assessment in report.assessments for c in assessment.contributions
    }
    for assessment in report.assessments:
        task = assessment.task
        if task not in TASKS:
            continue
        uncertainty = (*assessment.uncertainty, *assessment.disagreement)
        positives = [
            c for c in assessment.contributions
            if c.eligible and c.weight > 0 and c.evidence.task == task and c.evidence.origin == "observed"
            and c.evidence.polarity is EvidencePolarity.POSITIVE
            and 0 <= c.evidence.source_timestamp_seconds <= now
            and (c.evidence.measurement is None or c.evidence.measurement_status == "current")
        ]
        if positives:
            for contribution in positives:
                raw = contribution.evidence
                evidence = _evidence(raw, reliability=contribution.sensor_reliability,
                                     cached=contribution.cached, reasons=contribution.reasons)
                severity, metric_uncertainty, provenance = _metric_context(perception, raw)
                events.append(RescueEvent(
                    _id(mission_key, task, evidence.evidence_id), mission, TASKS[task], raw.semantic or task,
                    InformationKind.OBSERVED, stamp, (evidence,), assessment.support, severity,
                    (*uncertainty, *metric_uncertainty), assessment.reasons, provenance=provenance,
                ))
            continue

        inference = inferences.get(task)
        if inference is not None and inference.kind is InformationKind.INFERRED:
            sources = []
            for source in inference.sources:
                if not 0 <= source.source_timestamp_seconds <= now:
                    continue
                evidence = _evidence(source)
                contribution = source_contributions.get(id(source))
                if contribution is not None:
                    evidence = replace(evidence, reliability=contribution.sensor_reliability,
                                       cached=contribution.cached)
                sources.append(evidence)
            if inference.timestamp_seconds == now and sources and len(sources) == len(inference.sources):
                events.append(RescueEvent(
                    _id(mission_key, task, stamp, inference.rule_id), mission, TASKS[task], inference.target,
                    InformationKind.INFERRED, stamp, tuple(sources), inference.support,
                    uncertainty=(*uncertainty, *inference.uncertainty), reasons=inference.assumptions,
                    inference_method=inference.rule_id,
                ))
                continue

        # Zero support from eligible negative evidence makes no positive event.
        if assessment.support != 0:
            details = () if inference is None else inference.uncertainty
            events.append(RescueEvent(
                _id(mission_key, task, stamp), mission, TASKS[task], task, InformationKind.UNKNOWN,
                stamp, uncertainty=(*uncertainty, *details), reasons=assessment.reasons,
            ))

    if missing is not None:
        for estimate in missing.reconstructions:
            if estimate.kind is not InformationKind.INFERRED or estimate.timestamp_seconds != now:
                continue
            task, modality, _ = MissingSensorEngine.METRICS[estimate.metric]
            sources = tuple(EventEvidence(
                _id(source.sensor_id, estimate.metric, _ns(source.timestamp_seconds)),
                _ns(source.timestamp_seconds), source.sensor_id, modality, "environment_history",
                estimate.metric, reliability=source.reliability, measurement=source.value,
                units=estimate.units, provenance=dict(source.provenance),
            ) for source in estimate.sources if 0 <= source.timestamp_seconds <= now)
            if not sources or len(sources) != len(estimate.sources):
                continue
            events.append(RescueEvent(
                _id(mission_key, estimate.metric, stamp, estimate.method), mission, TASKS[task],
                "measurement_estimate", InformationKind.INFERRED, stamp, sources,
                reasons=estimate.reasons, inference_method=estimate.method, estimate=estimate.value,
                estimate_units=estimate.units, estimate_range=estimate.uncertainty_range,
                estimate_confidence_weight=estimate.confidence_weight,
                provenance={"metric": estimate.metric, **estimate.provenance},
            ))
    return tuple(events)
