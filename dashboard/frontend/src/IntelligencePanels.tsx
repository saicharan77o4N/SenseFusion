import { memo, useState } from 'react';
import type { ReactNode } from 'react';
import { duration } from './api.ts';
import type { Assessment, Visualization } from './api.ts';
import { metricNames } from './SensorPanels';
import { allIncidents, historical, incidentLabels, presentIncidents } from './incidents';
import type { IncidentFilters, IncidentView } from './incidents';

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

function IncidentCard({ row, asOf, current }: { row: IncidentView; asOf: string; current: boolean }) {
  const age = row.last_seen_ns === null ? null : duration(String(BigInt(asOf) - BigInt(row.last_seen_ns)));
  return <article className="sensor-card">
    <h3>{incidentLabels[row.kind] ?? human(row.kind)}</h3>
    <div className="intel-badges"><span className="tag" data-state={row.severity}>{row.severity}</span>
      <span className="tag" data-state={row.state}>{row.state}</span>
      <span className={`tag ${row.information_kind}`}>{row.information_kind}</span>
      {historical(row, current) && <span className="tag">Historical evidence</span>}</div>
    <small>{human(row.semantic)} · {human(row.evidence_status)}</small>
    <small>{row.track === null ? 'No track identity' : `Track ${row.track}`} · {age === null ? 'No last-seen time' : `Last seen ${age} before report`}</small>
    <small>Priority {score(row.priority)} · Reliability {score(row.reliability)}</small>
    {row.review && <strong className="inferred">Stale high-severity alert · operator review</strong>}
    <div className="intel-muted">{row.location
      ? `Localized in ${row.location.coordinate_frame} · ±${row.location.uncertainty.toFixed(2)} m`
      : `Unlocalized · ${human(row.localization_reason)}`}</div>
    <EvidenceDetails title="Incident evidence and priority">{() => <>
      <div>Incident ID · {row.id}</div>
      {row.eventId && <div>Latest event ID · {row.eventId}</div>}
      {row.eventTime !== null && <div>Event decision {row.eventTime} ns</div>}
      {row.first_seen_ns && <div>First seen {row.first_seen_ns} ns</div>}
      {row.last_seen_ns && <div>Last seen {row.last_seen_ns} ns</div>}
      {row.location && <div>{row.location.position.map(value => value.toFixed(2)).join(', ')} m · {row.location.position_origin}
        {row.location.segment !== null ? ` · segment ${row.location.segment}` : ''} · {human(row.location.method)}
        · {row.location.timestamp} ns · {row.location.provenance}</div>}
      <ul className="technical-list">{row.evidence.map((source, index) => <li key={index}>
        <strong>{source.sensor_id} · {human(source.detector)}</strong>
        <div>{source.modality} · {source.timestamp} ns{source.cached ? ' · Cached' : ''} · Model score {score(source.confidence)}</div>
        {source.evidenceId && <div>Evidence · {source.evidenceId}</div>}
        {source.measurementId && <div>Measurement · {source.measurementId}</div>}
        {source.provenance.map(([key, value]) => <div key={key}>{key} · {value}</div>)}
      </li>)}</ul>
      {row.priorityComponents.length > 0 && <div className="intel-muted">
        Priority factors · {row.priorityComponents.map(([name, points]) => human(name) + ' ' + points.toFixed(1)).join(' · ')}
        {row.evidenceWeight !== null && ' · Evidence weight ' + row.evidenceWeight.toFixed(2)}
        {row.state === 'resolved' && ' · Resolved entries rank last'}
        {row.review && ' · Stale high-severity attention floor'}
      </div>}
      {[...row.reasons, ...row.uncertainty].map((reason, index) => <div key={index}>{human(reason)}</div>)}
    </>}</EvidenceDetails>
  </article>;
}

export const IncidentPanel = memo(function IncidentPanel({ report, current, synthetic }: {
  report: Assessment | null; current: boolean; synthetic: boolean;
}) {
  const [filters, setFilters] = useState<IncidentFilters>(allIncidents);
  const [grouped, setGrouped] = useState(true);
  if (!report?.incidents) return <p className="intel-muted">No verified incident assessment for this mission.</p>;
  const { rows, total } = report.incidents;
  const { groups, count } = presentIncidents(rows, filters, current, grouped);
  const options = {
    kind: Object.keys(incidentLabels), severity: ['unknown', 'low', 'medium', 'warning', 'high', 'critical'],
    state: ['active', 'stale', 'resolved', 'unknown'], information: [...kinds, 'historical'],
  };
  return <div className="intel-body">
    <div className="intel-badges">
      <span className={`tag ${current ? 'observed' : 'inferred'}`}>{current ? 'Current assessment' : 'Earlier assessment'}</span>
      {synthetic && <span className="tag">Synthetic evidence</span>}
    </div>
    <div className="intel-muted">As of {report.timestamp_ns} ns · Priority ranks operator attention.</div>
    <div className="incident-filters">
      {([['kind', 'Type'], ['severity', 'Severity'], ['state', 'Lifecycle'], ['information', 'Information kind']] as const)
        .map(([key, label]) => <label key={key}>{label}
          <select value={filters[key]} onChange={event => setFilters({ ...filters, [key]: event.target.value })}>
            <option value="">All</option>
            {options[key].map(value => <option key={value} value={value}>{incidentLabels[value] ?? human(value)}</option>)}
          </select>
        </label>)}
      <label className="incident-group-toggle"><input type="checkbox" checked={grouped}
        onChange={event => setGrouped(event.target.checked)} /> Group similar unlocalized reports</label>
    </div>
    <p className="intel-muted">{count} of {rows.length} displayed report entries match.
      {total > rows.length && ' This view filters the highest-ranked ' + rows.length + ' of ' + total + ' assessment entries.'}</p>
    {count === 0 && <p className="intel-muted">{rows.length ? 'No incidents match the filters.' : 'No incidents in this assessment.'}</p>}
    <div className="fusion-grid">
      {groups.map(({ key, members }) => members.length === 1
        ? <IncidentCard key={key} row={members[0]} asOf={report.timestamp_ns} current={current} />
        : <article className="sensor-card incident-group" key={key}>
          <h3>{incidentLabels[members[0].kind] ?? human(members[0].kind)} reports</h3>
          <div className="intel-muted">Unlocalized · {members.length} report entries · Highest priority {score(members[0].priority)}</div>
          <EvidenceDetails title="Inspect individual entries">{() => <>
            {members.map(row => <IncidentCard key={row.id} row={row} asOf={report.timestamp_ns} current={current} />)}
          </>}</EvidenceDetails>
        </article>)}
    </div>
  </div>;
});
