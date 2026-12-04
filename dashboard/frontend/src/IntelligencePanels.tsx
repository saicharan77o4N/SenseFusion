import { memo, useState } from 'react';
import type { ReactNode } from 'react';
import { duration } from './api.ts';
import type { Assessment, Visualization } from './api.ts';
import { metricNames } from './SensorPanels';

const kinds = ['observed', 'inferred', 'unknown'] as const;
const human = (value: string) => value.replaceAll('_', ' ');
const score = (value: number | null) => value === null ? 'Unavailable' : value.toFixed(2);

function EvidenceDetails({ title, children }: { title: string; children: () => ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{title}</summary>
    {open && children()}
  </details>;
}

export const FusionPanel = memo(function FusionPanel({ visual }: { visual: Visualization | null }) {
  if (!visual || (!visual.fusion.length && !visual.missing.length))
    return <p className="intel-muted">No fusion or reconstruction report for this published decision.</p>;
  return <div className="intel-body">
    <div className="intel-badges"><span className="tag">{visual.mode === 'synthetic' ? 'Synthetic evidence' : 'Recorded video and simulated auxiliary inputs'}</span>
      <span className="tag">Heuristic support</span></div>
    <div className="fusion-grid">{visual.fusion.map(row => <article className="sensor-card" key={row.task}>
      <h3>{human(row.task)}</h3>
      <div>Support <strong>{score(row.support)}</strong> · Coverage {score(row.coverage)}</div>
      {row.disagreement.length > 0 && <div className="inferred">Conflicting evidence · {row.disagreement.map(human).join(' · ')}</div>}
      <div className="intel-badges">{[...new Set(row.contributions.filter(item => item.eligible).map(item => item.modality))]
        .map(modality => <span className="tag" key={modality}>{modality}</span>)}</div>
      {row.reasons.length > 0 && <small className="intel-muted">{row.reasons.map(human).join(' · ')}</small>}
      {row.contributions.length > 0 && <EvidenceDetails title="Contributions and model scores">{() => <>
        <ul className="technical-list">{row.contributions.map((item, index) => <li key={index}>
          <strong>{human(item.detector)} · {item.sensor_id}</strong>
          <div>{item.polarity} · {item.eligible ? 'Eligible' : 'Withheld'} · {item.cached ? 'Cached' : 'Current evidence'} · {item.timestamp} ns</div>
          <div>Weight {score(item.weight)} · Reliability {score(item.reliability)} · Model score {score(item.confidence)}</div>
          {item.reasons.map(reason => <div key={reason}>{human(reason)}</div>)}
        </li>)}</ul>
        {row.uncertainty.map(reason => <div key={reason}>{reason}</div>)}
      </>}</EvidenceDetails>}
    </article>)}</div>
    <h3>Missing-sensor interpretation</h3>
    <div className="interpretations">{kinds.map(kind => {
      const rows = visual.missing.filter(row => row.kind === kind);
      return <section className="sensor-card" key={kind} aria-label={kind}>
        <h3 className={kind}>{human(kind)}</h3>
        {rows.length === 0 && <small className="intel-muted">No entries at this decision</small>}
        {rows.map(row => <details className="estimate" key={`${row.category}-${row.key}`}>
          <summary><strong>{metricNames[row.key] ?? human(row.key)}</strong>
            {row.value === null ? ' · Abstained' : ` · ${row.units ? '' : 'support '}${row.value.toFixed(2)} ${row.units ?? ''}`}</summary>
          {row.method && <div>Method · {human(row.method)}</div>}
          {row.interval && <div>Heuristic range · {row.interval.map(value => value.toFixed(2)).join(' to ')} {row.units}</div>}
          {row.confidence !== null && <div>Confidence weight · {score(row.confidence)}</div>}
          {[...row.reasons, ...row.uncertainty].map((reason, index) => <div key={index}>{human(reason)}</div>)}
          {row.sources.map((source, index) => <div key={index}>{source.sensor_id} · {source.detector ?? 'measurement'} · {source.timestamp} ns</div>)}
          {row.provenance.map(([key, field]) => <div key={key}>{key} · {field}</div>)}
        </details>)}
      </section>;
    })}</div>
    <div className="intel-muted">Recalibration · {visual.recalibration ?? 'No recalibration report published. See per-sensor recovery above.'}</div>
  </div>;
});

type IncidentView = NonNullable<Assessment['incidents']>['rows'][number];
const incidentLabels: Record<string, string> = { person: 'Person', fire: 'Fire', smoke: 'Smoke',
  thermal_hazard: 'Thermal hazard', hazardous_gas: 'Hazardous gas', temperature_alert: 'Temperature alert',
  distress: 'Acoustic distress', explosion_like: 'Explosion-like sound' };

function IncidentCard({ row, asOf }: { row: IncidentView; asOf: string }) {
  const age = row.last_seen_ns === null ? null : duration(String(BigInt(asOf) - BigInt(row.last_seen_ns)));
  return <article className="sensor-card">
    <h3>{incidentLabels[row.kind] ?? human(row.kind)}</h3>
    <div className="intel-badges"><span className="tag" data-state={row.severity}>{row.severity}</span>
      <span className="tag" data-state={row.state}>{row.state}</span>
      <span className={`tag ${row.information_kind}`}>{row.information_kind}</span></div>
    <small>{human(row.semantic)} · {human(row.evidence_status)}</small>
    <small>{row.track === null ? 'No track identity' : `Track ${row.track}`} · {age === null ? 'No last-seen time' : `Last seen ${age} before report`}</small>
    <small>Priority {score(row.priority)} · Reliability {score(row.reliability)}</small>
    {row.review && <strong className="inferred">Stale high-severity alert · operator review</strong>}
    <div className="intel-muted">{row.location
      ? `Localized in ${row.location.coordinate_frame} · ±${row.location.uncertainty.toFixed(2)} m`
      : `Unlocalized · ${human(row.localization_reason)}`}</div>
    <EvidenceDetails title="Incident provenance">{() => <>
      {row.first_seen_ns && <div>First seen {row.first_seen_ns} ns</div>}
      {row.last_seen_ns && <div>Last seen {row.last_seen_ns} ns</div>}
      {row.location && <div>{row.location.position.map(value => value.toFixed(2)).join(', ')} m · {row.location.position_origin}
        {row.location.segment !== null ? ` · segment ${row.location.segment}` : ''} · {human(row.location.method)}
        · {row.location.timestamp} ns · {row.location.provenance}</div>}
      <ul className="technical-list">{row.evidence.map((source, index) => <li key={index}>
        <strong>{source.sensor_id} · {human(source.detector)}</strong>
        <div>{source.modality} · {source.timestamp} ns{source.cached ? ' · Cached' : ''} · Model score {score(source.confidence)}</div>
        {source.provenance.map(([key, value]) => <div key={key}>{key} · {value}</div>)}
      </li>)}</ul>
      {[...row.reasons, ...row.uncertainty].map((reason, index) => <div key={index}>{human(reason)}</div>)}
    </>}</EvidenceDetails>
  </article>;
}

export const IncidentPanel = memo(function IncidentPanel({ report, current, synthetic }: {
  report: Assessment | null; current: boolean; synthetic: boolean;
}) {
  if (!report?.incidents) return <p className="intel-muted">No verified incident assessment for this mission.</p>;
  const { rows, total } = report.incidents;
  return <div className="intel-body">
    <div className="intel-badges">
      <span className={`tag ${current ? 'observed' : 'inferred'}`}>{current ? 'Current assessment' : 'Earlier assessment'}</span>
      {synthetic && <span className="tag">Synthetic evidence</span>}
    </div>
    <div className="intel-muted">As of {report.timestamp_ns} ns · Priority ranks operator attention.</div>
    {rows.length === 0 && <div className="intel-muted">No incidents in this assessment.</div>}
    {total > rows.length && <div className="intel-muted">Showing {rows.length} of {total} report entries.</div>}
    {([true, false] as const).map(localized => {
      const group = rows.filter(row => Boolean(row.location) === localized);
      return group.length > 0 && <section key={String(localized)} className="incident-group">
        <h3>{localized ? 'Localized incidents' : 'Unlocalized observations and warnings'}</h3>
        <div className="fusion-grid">{group.map(row => <IncidentCard key={row.id} row={row} asOf={report.timestamp_ns} />)}</div>
      </section>;
    })}
  </div>;
});
