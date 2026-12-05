import { lazy, Suspense, useDeferredValue } from 'react';
import type { Modality, Visualization } from './api.ts';
import type { History } from './chartHistory.ts';
import { VisualizationFrame } from './VisualizationFrame';

const SensorChart = lazy(() => import('./SensorChart'));
export const sensorNames = {
  rgb: 'RGB', thermal: 'Thermal', audio: 'Audio', gas: 'Gas', temperature: 'Environmental temperature',
  gps: 'GPS', lidar: 'LiDAR', imu: 'IMU',
};

export const metricNames: Record<string, string> = {
  co_ppm: 'Carbon monoxide', h2s_ppm: 'Hydrogen sulfide', oxygen_percent: 'Oxygen', temperature_c: 'Temperature',
  speed_m_s: 'GPS-derived speed', point_count: 'LiDAR returns', valid_ratio: 'LiDAR valid return ratio',
  sample_count: 'IMU samples', max_acceleration_m_s2: 'IMU max acceleration',
  max_angular_velocity_rad_s: 'IMU max angular velocity',
};

export function SensorDetails({ modality, visual }: { modality: Modality; visual: Visualization | null }) {
  const row = visual?.sensors.find(sensor => sensor.modality === modality);
  const values = visual?.measurements.filter(entry => entry.modality === modality && entry.value !== null) ?? [];
  return <>
    <div className="intel-badges"><span className="tag" data-state={row?.health}>{row?.health ?? 'unknown'}</span>
      {row?.source === 'simulated' && <span className="tag">Simulated source</span>}
      {row?.delivery && <span className="tag">{row.delivery}</span>}</div>
    <dl className="intel-list">
      <div><dt>Availability</dt><dd>{row?.availability ?? 'Unknown'}</dd></div>
      <div><dt>Freshness</dt><dd>{row?.freshness ?? 'Unknown'}{row?.age_seconds != null ? ` · ${row.age_seconds.toFixed(2)} s` : ''}</dd></div>
      <div><dt>Reliability</dt><dd>{row?.reliability == null ? 'Unavailable' : row.reliability.toFixed(2)}</dd></div>
      {row?.recovery && <div><dt>Recovery</dt><dd>{row.recovery}{row.recovery_factor == null ? '' : ` · factor ${row.recovery_factor.toFixed(2)}`}</dd></div>}
    </dl>
    {values.length ? <ul className="intel-measurements">{values.map(value => <li key={value.key} className={value.kind}>
      {metricNames[value.key] ?? value.key} <strong>{value.value!.toLocaleString(undefined, { maximumFractionDigits: 3 })} {value.units}</strong>
      <small>{value.kind === 'inferred' ? `Inferred${row?.source === 'simulated' ? ' · simulated source' : ''}`
        : row?.source === 'simulated' ? 'Simulated measurement' : 'Recorded evidence'}</small>
    </li>)}</ul> : <small className="intel-muted">{row?.sensor_id ? 'No eligible numeric reading' : 'No published sensor evidence'}</small>}
    {row && (row.sensor_id || row.reasons.length > 0) && <details><summary>Source and health details</summary>
      {row.sensor_id && <div>{row.sensor_id}</div>}
      {row.source_timestamp_ns && <div>{row.source_timestamp_ns} ns</div>}
      {row.reasons.map(reason => <div key={reason}>{reason}</div>)}
      {values.flatMap(value => value.provenance.map(([key, field]) =>
        <div key={`${value.key}-${key}`}>{metricNames[value.key] ?? value.key} · {key} · {field}</div>))}
    </details>}
  </>;
}

export function SensorTrends({ visual, history }: { visual: Visualization | null; history: History | null }) {
  const data = useDeferredValue(history);
  const series: Record<string, { units: string; synthetic: boolean }> = {};
  for (const row of visual?.measurements ?? []) series[row.key] = { units: row.units,
    synthetic: visual!.sensors.some(sensor => sensor.modality === row.modality && sensor.source === 'simulated') };
  for (const sensor of visual?.sensors ?? []) series['reliability_' + sensor.modality] = {
    units: '', synthetic: sensor.source === 'simulated' };
  return <VisualizationFrame title="Sensor and reliability trends" className="trend-visual">
    <Suspense fallback={<p className="intel-muted">Loading sensor chart…</p>}>
      {data ? <SensorChart points={data.points} series={series} /> : <p className="intel-muted">Awaiting sensor history.</p>}
    </Suspense>
  </VisualizationFrame>;
}
