import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { api, duration, modalities } from './api.ts';
import type { Modality, Playback, SensorAction, SensorOperation, Visualization } from './api.ts';
import { sensorNames } from './SensorPanels';

const names = { ...sensorNames, audio: 'Microphone', temperature: 'Temperature' };
const human = (value: string) => value.replaceAll('_', ' ');
const actionStatus: Record<SensorAction['status'], string> = {
  pending: 'Awaiting decision', applied: 'Applied', superseded: 'Superseded',
  no_change: 'Already requested', not_applied: 'Ended before application',
};

export function ActionHistory({ identity, version }: { identity: NonNullable<Playback['runtime']['mission']>; version: number }) {
  const [open, setOpen] = useState(false);
  const [history, setHistory] = useState<Awaited<ReturnType<typeof api.sensorHistory>> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { clock_id, mission_id } = identity;
  useEffect(() => {
    if (!open) return;
    let active = true;
    void api.sensorHistory().then(result => {
      if (!active) return;
      if (result.mission?.clock_id !== clock_id || result.mission.mission_id !== mission_id) {
        setError('The mission changed. Refresh the dashboard status.');
        return;
      }
      setError(null);
      setHistory(result);
    }).catch(() => { if (active) setError('Could not read operator action history. Reopen to retry.'); });
    return () => { active = false; };
  }, [open, clock_id, mission_id, version]);
  return <details className="fault-history" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Operator action history</summary>
    {open && (error ? <p role="alert">{error}</p> : !history ? <p role="status">Loading history…</p>
      : history.actions.length === 0 ? <p>No operator commands in this mission run.</p>
        : <ol className="technical-list" aria-label="Recent operator commands">
          {history.actions.map(action => <li key={action.revision}>
            <strong>{action.operation.startsWith('disable') ? 'Inject failure' : 'Restore delivery'}</strong>
            {' · '}{action.sensors.map(sensor => names[sensor]).join(', ')}
            <div>{actionStatus[action.status]} · Accepted {action.accepted_relative_ns === null
              ? 'before the first decision' : 'at ' + duration(action.accepted_relative_ns)}
              {action.effective_relative_ns !== null && ' · Applied at ' + duration(action.effective_relative_ns)}</div>
            {action.superseded_sensors.length > 0 &&
              <div>Replaced by a later request for {action.superseded_sensors.map(sensor => names[sensor]).join(', ')}</div>}
          </li>)}
        </ol>)}
  </details>;
}

export function FaultPanel({ playback, visual, disabled, feedback, onCommand, details, compact = false }: {
  playback: Playback | null; visual: Visualization | null; disabled: boolean;
  feedback: { state: string; message: string } | null;
  onCommand: (operation: SensorOperation, sensors?: Modality[]) => void;
  details?: (modality: Modality) => ReactNode;
  compact?: boolean;
}) {
  const [confirm, setConfirm] = useState(false);
  const controls = playback?.sensor_controls;
  const identity = playback?.runtime.mission;
  if (!controls || !identity) return <p className="intel-body intel-muted">Start a mission to configure simulation or replay faults.</p>;
  const requested = new Set(controls.requested);
  const effective = new Set(controls.effective);
  return <div className="intel-body">
    <p className="intel-muted">Commands interrupt sensor delivery on the next eligible decision. While paused, use Single step to apply them.</p>
    <div className="fault-toolbar">
      {!compact && <button disabled={disabled || controls.supported.length === requested.size || confirm}
        onClick={() => setConfirm(true)}>Inject all supported failures</button>}
      <button disabled={disabled || !requested.size} onClick={() => { setConfirm(false); onCommand('restore_all'); }}>
        {compact ? 'Restore all operator inputs' : 'Clear all operator overrides'}
      </button>
    </div>
    {confirm && <div className="fault-confirm" role="group" aria-label="Confirm bulk sensor failure">
      <p>Inject dropouts for all {controls.supported.length} supported sensors?</p>
      <button disabled={disabled} onClick={() => {
        setConfirm(false);
        onCommand('disable_all');
      }}>Confirm bulk failure</button>
      <button onClick={() => setConfirm(false)}>Cancel</button>
    </div>}
    {feedback && <p className={feedback.state === 'error' ? 'error' : 'intel-muted'}
      role={feedback.state === 'error' ? 'alert' : 'status'}>{feedback.message}</p>}
    <div className="fault-grid">
      {(compact ? modalities.filter(modality => controls.supported.includes(modality)) : modalities).map(modality => {
        const supported = controls.supported.includes(modality);
        const wantsFailure = requested.has(modality);
        const failed = effective.has(modality);
        const scheduled = controls.scheduled[modality];
        const row = visual?.sensors.find(sensor => sensor.modality === modality);
        const recovery = row?.recovery;
        const working = row?.health === 'healthy';
        const state = failed ? (scheduled ? 'Scheduled + operator failure' : 'Operator failure effective')
          : scheduled ? 'Scheduled failure'
            : recovery === 'recovering' || recovery === 'unavailable' || row?.health === 'recovering' ? 'Recovery pending'
              : recovery === 'restored' ? 'Recovered' : 'Delivery enabled';
        return <article className="sensor-card fault-card" key={modality} aria-label={names[modality]}>
          <h3>{names[modality]}</h3>
          {!details && <div className="intel-muted">{supported ? 'Sensor health · ' + (row?.health ?? 'Awaiting decision') : 'Absent from this mission source'}</div>}
          {compact && <small>{row?.source === 'recorded' ? 'Recorded IGNITE' : row?.source === 'simulated' ? 'Simulated' : 'Awaiting evidence'}
            {' · '}Reliability {row?.reliability?.toFixed(2) ?? 'unknown'} · {row?.eligibility ?? 'eligibility unknown'}</small>}
          <div className="intel-badges">
            <span className="tag" data-state={failed || scheduled ? 'failed' : state === 'Recovery pending' ? 'recovering' : working ? 'healthy' : undefined}>
              {supported ? state : 'Unsupported'}
            </span>
            {supported && scheduled && <span className="tag">{human(scheduled)}</span>}
            {supported && wantsFailure !== failed &&
              <span className="tag inferred">{wantsFailure ? 'Operator failure requested' : 'Restoration requested'}</span>}
          </div>
          <button disabled={disabled || !supported}
            aria-label={(wantsFailure ? 'Restore' : 'Inject failure for') + ' ' + names[modality]}
            onClick={() => onCommand(wantsFailure ? 'restore' : 'disable', [modality])}>
            {wantsFailure ? 'Restore' : 'Inject failure'}
          </button>
          {supported && details?.(modality)}
          {!supported && <small className="intel-muted">Absent from this mission source</small>}
        </article>;
      })}
    </div>
  </div>;
}
