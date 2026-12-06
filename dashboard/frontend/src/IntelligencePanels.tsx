import { memo, useState } from 'react';
import type { ReactNode } from 'react';
import { api, duration } from './api.ts';
import type { Assessment, Visualization } from './api.ts';
import { metricNames, sensorNames } from './SensorPanels';
import { captions, conditionInference, evidenceState, missionConditions } from './intelligence.ts';
import { missionTimestamp } from './missionControls.ts';
import { allIncidents, consolidateIncidents, historical, incidentLabels, presentIncidents } from './incidents';
import type { IncidentFilters, IncidentView } from './incidents';
import { usePresentation } from './presentation.ts';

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

export const FusionPanel = memo(function FusionPanel({ visual, includeInterpretation = true }: {
  visual: Visualization | null; includeInterpretation?: boolean;
}) {
  if (!visual || (!visual.fusion.length && !visual.missing.length)) return <p className="intel-muted">Awaiting evidence from this mission.</p>;
  const { relevant, other } = missionConditions(visual);
  return <div className="intel-body">
    <small className="intel-muted">Evidence strength and input coverage use a 0–1 scale. Evidence strength is a heuristic.</small>
    <div className="fusion-grid">{relevant.map(row => {
      const inference = conditionInference(visual, row.task);
      const evidence = row.contributions.filter(item => item.eligible && (item.weight ?? 0) > 0);
      const status = evidenceState(row, !!inference);
      const sources = [...new Set(evidence.map(item => (sensorNames as Record<string, string>)[item.modality] ?? item.modality))];
      const confidence = evidence.filter(item => item.confidence !== null).map(item => item.confidence!);
      const state = status === 'Observed' ? 'Observed evidence' : status === 'Inferred separately'
        ? 'Estimated from other sensors' : status === 'Insufficient evidence' ? 'Unable to assess' : status;
      const expected = row.reasons.filter(reason => reason.includes(':'));
      const missing = expected.filter(reason => !reason.endsWith(':eligible_coverage'));
      return <article className="sensor-card" key={row.task}>
        <h3>{captions[row.task] ?? human(row.task)}</h3>
        <div><strong>{state}</strong>{row.disagreement.length > 0 && ' ? Conflicting evidence'}</div>
        <div>Evidence strength {score(row.support)} ? Input coverage {score(row.coverage)}</div>
        <small>{sources.length ? sources.join(', ') : inference?.sources.map(source => source.sensor_id).join(', ') || 'No supporting source'}</small>
        {confidence.length > 0 && <small>Highest model confidence {Math.max(...confidence).toFixed(2)}</small>}
        {row.uncertainty.includes('no_verified_cross_modal_registration') && <small>Sensor views have no verified spatial alignment</small>}
        {inference?.interval && <small>Estimated range {inference.interval.map(value => value.toFixed(2)).join('?')} {inference.units}</small>}
        {missing.length > 0 && <small>Waiting for usable input from {missing.map(reason => reason.split(':')[0].toUpperCase()).join(', ')}</small>}
        <EvidenceDetails title="Advanced details">{() => <>
          <div>Expected inputs {expected.length} ? Usable inputs {expected.length - missing.length}</div>
          <p>Evidence strength averages the strongest weighted positive support per expected input. Input coverage is the usable fraction. Both are heuristic scores.</p>
          <ul className="technical-list">{row.contributions.map((item, index) => <li key={index}>
            <strong>{human(item.detector)} ? {item.sensor_id}</strong>
            <div>{item.polarity} ? {item.eligible ? 'Eligible' : 'Withheld'} ? {item.cached ? 'Earlier evidence' : 'Current evidence'} ? {item.timestamp} ns</div>
            <div>Weight {score(item.weight)} ? Reliability {score(item.reliability)} ? Model confidence {score(item.confidence)}</div>
            {item.reasons.map(reason => <div key={reason}>{human(reason)}</div>)}
          </li>)}</ul>
          {[...row.uncertainty, ...row.reasons].map(reason => <div key={reason}>{human(reason)}</div>)}
        </>}</EvidenceDetails>
      </article>;
    })}</div>
    {other.length > 0 && <details><summary>Not part of this mission</summary>
      <p>{visual.mission_id.startsWith('import_') ? 'Only RGB is configured.' : 'Microphone, gas and air temperature sensors are unconfigured.'}</p>
      <ul>{other.map(row => <li key={row.task}>{captions[row.task] ?? human(row.task)}</li>)}</ul>
    </details>}
    {includeInterpretation && <details><summary>Advanced details ? Reconstruction</summary>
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
    </details>}
  </div>;
});

function IncidentCard({ row, asOf, current, origin }: { row: IncidentView; asOf: string; current: boolean; origin: bigint }) {
  const age = row.last_seen_ns === null ? null : duration(String(BigInt(asOf) - BigInt(row.last_seen_ns)));
  return <article className="sensor-card">
    <h3>{incidentLabels[row.kind] ?? human(row.kind)}</h3>
    <div className="intel-badges"><span className="tag" data-state={row.severity}>{row.severity}</span>
      <span className="tag" data-state={row.state}>{row.state}</span>
      <span className={`tag ${row.information_kind}`}>{row.information_kind === 'inferred' ? 'Estimated from other sensors' : row.information_kind === 'unknown' ? 'Unable to assess' : historical(row, current) ? 'Previously detected' : 'Current evidence'}</span></div>
    <small>{human(row.semantic)} · {row.evidence.some(source => source.sensor_id === 'ignite_rgb')
      ? 'Unconfirmed camera candidate' : human(row.evidence_status)}</small>
    <small>{row.track === null ? 'No track identity' : `Track ${row.track}`} · {age === null ? 'No last-seen time' : `Last seen ${age} before report`}</small>
    <small>Priority {score(row.priority)} · Reliability {score(row.reliability)}</small>
    {row.review && <strong className="inferred">Stale high-severity alert · operator review</strong>}
    <div className="intel-muted">{row.location
      ? `Position estimated in ${row.location.coordinate_frame} · ±${row.location.uncertainty.toFixed(2)} m`
      : `Location unknown · ${human(row.localization_reason)}`}</div>
    <EvidenceDetails title="Incident evidence and priority">{() => <>
      <div>Incident ID · {row.id}</div>
      {row.eventId && <div>Latest event ID · {row.eventId}</div>}
      {row.eventTime !== null && <div>Event at {missionTimestamp(row.eventTime, origin)}</div>}
      {row.first_seen_ns && <div>First seen {missionTimestamp(row.first_seen_ns, origin)}</div>}
      {row.last_seen_ns && <div>Last seen {missionTimestamp(row.last_seen_ns, origin)}</div>}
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

export const IncidentPanel = memo(function IncidentPanel({ report, current, synthetic, origin }: {
  report: Assessment | null; current: boolean; synthetic: boolean; origin: bigint;
}) {
  const [filters, setFilters] = usePresentation<IncidentFilters>('incident-filters', allIncidents);
  const [grouped, setGrouped] = usePresentation('incident-groups', true);
  const [additional, setAdditional] = useState<{ key: string; rows: IncidentView[]; offset: number; loading: boolean; error: string | null } | null>(null);
  if (!report?.incidents) return <p className="intel-muted">No verified incident assessment for this mission.</p>;
  const key = JSON.stringify([report.mission.clock_id, report.timestamp_ns, report.assessment_revision]);
  const page = additional?.key === key ? additional : { key, rows: [], offset: 24, loading: false, error: null };
  const { total } = report.incidents;
  const rows = [...report.incidents.rows, ...page.rows];
  const load = async () => {
    setAdditional({ ...page, loading: true, error: null });
    try {
      const packet = await api.incidentPage(report, page.offset);
      setAdditional(value => value?.key === key ? { ...page, rows: [...page.rows, ...packet.rows],
        offset: page.offset + 24 } : value);
    } catch (error) {
      setAdditional(value => value?.key === key ? { ...page, error: error instanceof Error ? error.message : 'Incident details unavailable.' }
        : value);
    }
  };
  const { groups, count } = presentIncidents(rows, filters, current, grouped);
  const { categories, uncertain } = consolidateIncidents(groups, current);
  const options = {
    kind: Object.keys(incidentLabels), severity: ['unknown', 'low', 'medium', 'warning', 'high', 'critical'],
    state: ['active', 'stale', 'resolved', 'unknown'], information: [...kinds, 'historical'],
  };
  const entries = (items: typeof groups) => items.map(({ key, members }) => members.length === 1
    ? <IncidentCard key={key} row={members[0]} asOf={report.timestamp_ns} current={current} origin={origin} />
    : <article className="sensor-card incident-group" key={key}>
      <h3>{incidentLabels[members[0].kind] ?? human(members[0].kind)} reports</h3>
      <div className="intel-muted">Location unknown · {members.length} evidence records</div>
      <EvidenceDetails title="Inspect individual entries">{() => <>
        {members.map(row => <IncidentCard key={row.id} row={row} asOf={report.timestamp_ns} current={current} origin={origin} />)}
      </>}</EvidenceDetails>
    </article>);
  return <div className="intel-body">
    <div className="intel-badges">
      <span className={`tag ${current ? 'observed' : 'inferred'}`}>{current ? 'Current assessment' : 'Earlier assessment'}</span>
      {synthetic && <span className="tag">Synthetic evidence</span>}
    </div>
    <div className="intel-muted">Assessment at {missionTimestamp(report.timestamp_ns, origin)}</div>
    <div className="incident-filters">
      {([['kind', 'Type'], ['severity', 'Severity'], ['state', 'Lifecycle'], ['information', 'Information kind']] as const)
        .map(([key, label]) => <label key={key}>{label}
          <select value={filters[key]} onChange={event => setFilters({ ...filters, [key]: event.target.value })}>
            <option value="">All</option>
            {options[key].map(value => <option key={value} value={value}>{incidentLabels[value] ??
              (key === 'information' ? { observed: 'Current evidence', inferred: 'Estimated from other sensors',
                unknown: 'Unable to assess', historical: 'Previously detected' }[value] : human(value))}</option>)}
          </select>
        </label>)}
      <label className="incident-group-toggle"><input type="checkbox" checked={grouped}
        onChange={event => setGrouped(event.target.checked)} /> Group similar reports with unknown location</label>
    </div>
    <p className="intel-muted">{count} of {rows.length} displayed evidence records match.
      {total > rows.length && ' This view filters the highest-ranked ' + rows.length + ' of ' + total + ' assessment entries.'}</p>
    {page.offset < total && <button className="detail-link" disabled={page.loading}
      onClick={() => void load()}>{page.loading ? 'Loading evidence records…' : 'Load more evidence records'}</button>}
    {page.error && <p role="alert" className="error">{page.error}</p>}
    {count === 0 && <p className="intel-muted">{rows.length ? 'No incidents match the filters.' : 'No incidents in this assessment.'}</p>}
    {categories.map(category => <section className="incident-category" key={category.title}>
      <header><h3>{category.title}</h3><span>{category.reports} evidence records · {category.tracks} track records</span></header>
      <p className="intel-muted">{category.current} current evidence · {category.earlier} previously detected · {category.inferred} estimated from other sensors ·
        {' '}{category.localized} with estimated position · {category.reports - category.localized} with unknown location</p>
      <EvidenceDetails title="Inspect category evidence">{() => <div className="fusion-grid">{entries(category.groups)}</div>}</EvidenceDetails>
    </section>)}
    {categories.length > 0 && <small className="intel-muted">Report entries and track records describe available evidence. Physical entity counts are unverified.</small>}
    {uncertain.length > 0 && <section className="incident-category uncertainty-area">
      <header><h3>Unable to assess</h3><span>{uncertain.length} evidence records</span></header>
      <p className="intel-muted">Evidence was insufficient for these conditions.</p>
      <EvidenceDetails title="Inspect unknown evidence">{() => <div className="fusion-grid">{entries(uncertain)}</div>}</EvidenceDetails>
    </section>}
  </div>;
});
