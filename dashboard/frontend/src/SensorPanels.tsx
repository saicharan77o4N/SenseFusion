import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { AudioLines, Camera, Compass, FlaskConical, LocateFixed, Radar, Thermometer, ThermometerSun } from 'lucide-react';
import type { Modality, Visualization } from './api.ts';
import { modalities } from './api.ts';
import { addPoint } from './chartHistory.ts';
import type { History } from './chartHistory.ts';

const SensorChart = lazy(() => import('./SensorChart'));
export const sensorNames = {
  rgb: 'RGB', thermal: 'Thermal', audio: 'Audio', gas: 'Gas', temperature: 'Environmental temperature',
  gps: 'GPS', lidar: 'LiDAR', imu: 'IMU',
};
const icons = { rgb: Camera, thermal: ThermometerSun, audio: AudioLines, gas: FlaskConical,
  temperature: Thermometer, gps: LocateFixed, lidar: Radar, imu: Compass };

export const metricNames: Record<string, string> = {
  co_ppm: 'Carbon monoxide', h2s_ppm: 'Hydrogen sulfide', oxygen_percent: 'Oxygen', temperature_c: 'Temperature',
  speed_m_s: 'GPS-derived speed', point_count: 'LiDAR returns', valid_ratio: 'LiDAR valid return ratio',
  sample_count: 'IMU samples', max_acceleration_m_s2: 'IMU max acceleration',
  max_angular_velocity_rad_s: 'IMU max angular velocity',
};

function SensorCard({ modality, visual }: { modality: Modality; visual: Visualization | null }) {
  const Icon = icons[modality];
  const row = visual?.sensors.find(sensor => sensor.modality === modality);
  const values = visual?.measurements.filter(entry => entry.modality === modality && entry.value !== null) ?? [];
  return <article className="sensor-card">
    <h3><Icon aria-hidden="true" />{sensorNames[modality]}</h3>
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
  </article>;
}

function ChartHistory({ visual, elapsed }: { visual: Visualization; elapsed: string }) {
  const latest = useRef<History | null>(null);
  const series = useRef<Record<string, { units: string; synthetic: boolean }>>({});
  const [history, setHistory] = useState<History | null>(null);
  useEffect(() => {
    latest.current = addPoint(latest.current, visual, elapsed);
    for (const row of visual.measurements) series.current[row.key] = { units: row.units,
      synthetic: visual.sensors.some(sensor => sensor.modality === row.modality && sensor.source === 'simulated') };
    for (const sensor of visual.sensors) series.current[`reliability_${sensor.modality}`] = {
      units: '', synthetic: sensor.source === 'simulated' };
    if (!history) setHistory(latest.current);
  }, [visual, elapsed, history]);
  useEffect(() => {
    const timer = window.setInterval(() => setHistory(latest.current), 250);
    return () => window.clearInterval(timer);
  }, []);
  return <Suspense fallback={<p className="intel-muted">Loading sensor chart…</p>}>
    {history && <SensorChart points={history.points} series={series.current} />}
  </Suspense>;
}

export function SensorPanels({ visual, elapsed }: { visual: Visualization | null; elapsed: string | null }) {
  return <div className="intel-body">
    {visual && <p className="intel-muted">{visual.mode === 'synthetic' ? 'Synthetic sensor evidence'
      : visual.mode === 'recorded_perception' ? 'Recorded video with simulated audio, gas and temperature'
      : 'Recorded navigation · GPS is simulated where configured'}</p>}
    <div className="sensor-grid">{modalities.map(modality => <SensorCard key={modality} modality={modality} visual={visual} />)}</div>
    {visual && elapsed !== null &&
      <ChartHistory key={JSON.stringify([visual.mission_id, visual.clock_id])} visual={visual} elapsed={elapsed} />}
  </div>;
}
