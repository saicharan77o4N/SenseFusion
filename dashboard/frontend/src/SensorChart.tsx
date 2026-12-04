import { useMemo, useState } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { History } from './chartHistory.ts';
import { metricNames, sensorNames } from './SensorPanels';
import type { Modality } from './api.ts';

export default function SensorChart({ points, series }: {
  points: History['points']; series: Record<string, { units: string; synthetic: boolean }>;
}) {
  const [selection, setSelection] = useState('');
  const available = useMemo(() => [...new Set(points.flatMap(point => Object.keys(point.readings)))], [points]);
  const metric = available.includes(selection) ? selection : available[0];
  const { units = '', synthetic = false } = series[metric] ?? {};
  const label = (key: string) => key.startsWith('reliability_')
    ? `${sensorNames[key.slice(12) as Modality]} reliability` : metricNames[key] ?? key;
  const data = useMemo(() => points.map(point => {
    const value = point.readings[metric];
    return { seconds: point.elapsed, timestamp: point.timestamp, source: value?.source,
      observed: value?.kind === 'observed' ? value.value : null,
      inferred: value?.kind === 'inferred' ? value.value : null };
  }), [points, metric]);
  if (!metric) return <p className="intel-muted">Awaiting an eligible reading or reliability score for charting.</p>;
  return <section className="sensor-chart" aria-label="Sensor trends">
    <div className="chart-toolbar"><label htmlFor="sensor-metric">Trend</label>
      <select id="sensor-metric" value={metric} onChange={event => setSelection(event.target.value)}>
        {available.map(key => <option key={key} value={key}>{label(key)}</option>)}
      </select>
      <small><span className="observed">{synthetic ? 'Simulated evidence' : 'Observed evidence'}</span> · <span className="inferred">Inferred, dashed</span> · Gaps indicate unavailable data</small>
    </div>
    <ResponsiveContainer width="100%" height={210} debounce={100}>
      <LineChart data={data} margin={{ left: 6, right: 22, top: 15, bottom: 10 }} accessibilityLayer>
        <CartesianGrid stroke="#344447" strokeDasharray="3 5" />
        <XAxis dataKey="seconds" type="number" domain={['dataMin', 'dataMax']} unit=" s" tick={{ fill: '#b8c7c7' }} />
        <YAxis unit={units ? ` ${units}` : ''} tick={{ fill: '#b8c7c7' }} width={78} />
        <Tooltip content={({ active, payload }) => {
          const point = payload?.[0]?.payload as (typeof data)[number] | undefined;
          return active && point ? <div className="chart-tooltip">{point.seconds.toFixed(3)} s · {point.timestamp} ns
            {point.source && <div>Source {point.source} ns</div>}
            <div>{payload?.map(entry => `${entry.name} ${entry.value}`).join(' · ')}</div></div> : null;
        }} />
        <Line dataKey="observed" name={synthetic ? 'Simulated' : 'Observed'} stroke="#86e4c1" strokeWidth={2}
          isAnimationActive={false} connectNulls={false} dot={data.length < 5} />
        <Line dataKey="inferred" name="Inferred" stroke="#f5c180" strokeWidth={2} strokeDasharray="6 4"
          isAnimationActive={false} connectNulls={false} dot={data.length < 5} />
      </LineChart>
    </ResponsiveContainer>
  </section>;
}
