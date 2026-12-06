import { ArrowUpRight } from 'lucide-react';
import { duration } from './api.ts';
import type { Visualization } from './api.ts';
import { affectedEstimates, captions, estimateText, human, recoveryStages, score } from './intelligence.ts';
import { FusionPanel } from './IntelligencePanels';
import { metricNames, sensorNames } from './SensorPanels';
import { VisualizationFrame } from './VisualizationFrame';

export function FusionOverview({ visual, onSensors }: { visual: Visualization | null; onSensors(): void }) {
  return <VisualizationFrame title="Fusion contributions" className="fusion-visual"
    tools={<button onClick={onSensors}>Sensor controls <ArrowUpRight /></button>}>
    <FusionPanel visual={visual} includeInterpretation={false} />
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
        {compact && row.kind === 'inferred' && row.confidence !== null && <small>Heuristic evidence weight · {score(row.confidence)}</small>}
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
