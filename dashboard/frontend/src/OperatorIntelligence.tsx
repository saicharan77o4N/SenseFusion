import { ArrowUpRight } from 'lucide-react';
import { duration } from './api.ts';
import type { Visualization } from './api.ts';
import { affectedEstimates, captions, estimateText, evidenceState, human, nodesFor, recoveryStages, score } from './intelligence.ts';
import { usePresentation } from './presentation.ts';
import { metricNames, sensorNames } from './SensorPanels';
import { VisualizationFrame } from './VisualizationFrame';

const inferredTargets: Record<string, string> = { person: 'human_presence', thermal_hazard: 'thermal_hazard' };
const estimates = (visual: Visualization, task: string) => visual.missing.some(row =>
  row.kind === 'inferred' && row.key === inferredTargets[task]);

export function FusionOverview({ visual, onSensors }: { visual: Visualization | null; onSensors(): void }) {
  const [task, select] = usePresentation('fusion-category', 'person');
  const selected = visual?.fusion.find(row => row.task === task) ?? visual?.fusion[0];
  const nodes = selected && visual ? nodesFor(selected, visual.sensors) : [];
  const state = selected && visual ? evidenceState(selected, estimates(visual, selected.task)) : 'Insufficient evidence';
  return <VisualizationFrame title="Fusion contributions" className="fusion-visual"
    tools={<button onClick={onSensors}>Sensor controls <ArrowUpRight /></button>}>
    {selected && visual ? <div className="fusion-operator-layout">
      <div className="fusion-categories" role="group" aria-label="Evidence categories">
        {visual.fusion.map(row => <button key={row.task} aria-pressed={row === selected} onClick={() => select(row.task)}>
          <strong>{captions[row.task] ?? human(row.task)}</strong>
          <small>{evidenceState(row, estimates(visual, row.task))} · Coverage {score(row.coverage)}</small>
        </button>)}
      </div>
      <div className="fusion-focus">
        <div className="fusion-input-heading"><strong>Relevant sensor evidence</strong><small className="intel-muted">{nodes.filter(node => node.state === 'Contributing').length} contributing · {nodes.length} relevant sources</small></div>
        <div className="fusion-nodes" aria-label="Relevant sensor contributions">{nodes.map(({ sensor, state, contributions }) =>
          <details className="contribution-node" key={sensor.modality} data-contribution={state}>
            <summary><strong>{sensorNames[sensor.modality]}</strong><span className="tag">{state}</span>
              <small>{human(sensor.health)} · Reliability {score(sensor.reliability)}</small></summary>
            {contributions.length === 0 && <p>No contribution record for this sensor and category.</p>}
            {contributions.map((item, i) => <div key={i} className="contribution-detail">
              <strong>{human(item.detector)} · {human(item.polarity)}</strong>
              <div>{item.eligible ? 'Eligible' : 'Withheld'} · Weight {score(item.weight)} · Model score {score(item.confidence)}</div>
              <div>{item.sensor_id} · {item.timestamp} ns {item.cached && '· Earlier evidence'}</div>
              <small>{item.reasons.map(human).join(' · ')}</small>
            </div>)}
          </details>)}</div>
        <div className="fusion-evidence-link" aria-hidden="true">↓ &nbsp; Reliability-aware fusion &nbsp; ↓</div>
        <div className="conclusion">
          <span className="tag">{state}</span>
          <h3>{captions[selected.task] ?? human(selected.task)}</h3>
          <div className="result-metrics"><span>Support <strong>{score(selected.support)}</strong></span>
            <span>Coverage <strong>{score(selected.coverage)}</strong></span></div>
          <p>{state === 'Observed' ? 'An eligible sensor provided positive evidence.'
            : state.startsWith('Historical') ? 'Earlier evidence remains available under the current fusion gates.'
              : state === 'Supported negative' ? 'Eligible evidence explicitly supports a negative conclusion.'
                : state === 'Inferred separately' ? 'See the reconstruction below for the underlying sources and limitations.'
                  : 'The current evidence is insufficient to draw a conclusion.'}</p>
          <small className="intel-muted">Support and coverage are heuristic evidence scores. Coverage measures usable input.</small>
        </div>
        <details className="fusion-technical"><summary>Coverage and uncertainty details</summary>
          <ul className="technical-list">{selected.reasons.length + selected.uncertainty.length + selected.disagreement.length > 0
            ? [...selected.reasons, ...selected.uncertainty, ...selected.disagreement].map((reason, i) =>
                <li key={i}>{human(reason)}</li>)
            : <li className="intel-muted">No technical warnings or uncertainty notes reported.</li>}</ul>
        </details>
      </div>
    </div> : <p className="intel-muted">Awaiting fusion evidence for this mission.</p>}
  </VisualizationFrame>;
}

const explanations: Record<string, string> = {
  human_presence: 'Acoustic evidence suggests possible human presence.',
  thermal_hazard: 'Available optical or environmental evidence suggests a thermal hazard.',
  combustion_activity: 'Available acoustic or optical evidence suggests combustion activity.',
  combustion_environment: 'Available environmental evidence suggests conditions associated with combustion.',
};

export function Reconstruction({ visual, compact = false }: { visual: Visualization | null; compact?: boolean }) {
  const affected = visual ? affectedEstimates(visual) : [];
  const contents = !visual?.missing.length ? <p className="intel-muted">Awaiting reconstruction evidence for this mission.</p>
    : <>{!affected.length && <p className="intel-muted">Published evidence shows no active reconstruction need.</p>}
    <div className="reconstruction-grid">{(compact ? affected.slice(0, 3) : affected).map(({ row, affected: sensors }) => {
      const age = row.source_timestamp_ns && duration(String(BigInt(visual.decision_timestamp_ns) - BigInt(row.source_timestamp_ns)));
      return <article className="sensor-card" key={row.category + row.key}>
        <h3>{metricNames[row.key] ?? captions[row.key] ?? human(row.key)}</h3>
        <span className={row.kind === 'inferred' ? 'inferred' : 'intel-muted'}>{row.kind === 'inferred' ? 'Inferred · ' : ''}{estimateText(row)}</span>
        {sensors.length > 0 ? <small>Affected inputs · {sensors.map(sensor => sensorNames[sensor]).join(', ')}</small>
          : row.kind === 'inferred' && <small className="intel-muted">Inference reported independently of an identified sensor outage.</small>}
        {row.kind === 'inferred' && row.category === 'inferences' && <small>{explanations[row.key]}</small>}
        {row.sources.length > 0 && <small>Evidence sources · {[...new Set(row.sources.map(item => item.sensor_id))].join(', ')}</small>}
        {row.interval && <div>Reported range {row.interval.map(value => value.toFixed(2)).join(' to ')} {row.units}</div>}
        {row.kind === 'unknown' && <small>{human(row.reasons[0] ?? row.uncertainty[0] ?? 'insufficient evidence')}</small>}
        {!compact && <details><summary>Sources and validity</summary>
          {row.method && <div>Method · {human(row.method)}</div>}
          {age && <div>Newest supporting measurement age · {age}</div>}
          {row.confidence !== null && <div>Heuristic evidence weight · {score(row.confidence)}</div>}
          {row.sources.map((item, i) => <div key={i}>{item.sensor_id} · {item.detector ? human(item.detector) : 'measurement'} · {item.timestamp} ns</div>)}
          {[...row.reasons, ...row.uncertainty].map((item, i) => <div key={i}>{human(item)}</div>)}
          {row.provenance.map(([key, value]) => <div key={key}>{key} · {value}</div>)}
        </details>}
      </article>;
    })}</div>{compact && affected.length > 3 && <small className="intel-muted">{affected.length - 3} more entries in AI Intelligence.</small>}</>;
  return compact ? contents : <VisualizationFrame title="Missing-sensor reconstruction">{contents}</VisualizationFrame>;
}

export function RecoveryFlow({ visual }: { visual: Visualization | null }) {
  const sensors = visual?.sensors.filter(row => row.source !== 'unavailable' &&
    ['unavailable', 'recovering', 'restored'].includes(row.recovery ?? '')) ?? [];
  return <VisualizationFrame title="Sensor recovery">
    {sensors.length ? sensors.map(sensor => <section className="recovery-track" key={sensor.modality}>
      <h3>{sensorNames[sensor.modality]}</h3><ol>
        {recoveryStages(sensor, visual?.recalibration ?? null).map(stage =>
          <li key={stage.label} data-validated={['Available', 'Validated', 'Eligible'].includes(stage.value) ? 'yes' : undefined}><strong>{stage.label}</strong><span>{stage.value}</span></li>)}
      </ol></section>) : <p className="intel-muted">No active sensor recovery is reported.</p>}
  </VisualizationFrame>;
}
