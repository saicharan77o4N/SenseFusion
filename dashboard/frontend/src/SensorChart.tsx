import { useId, useMemo } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { History } from './chartHistory.ts';
import { metricNames, sensorNames } from './SensorPanels';
import type { Modality } from './api.ts';
import { usePresentation } from './presentation.ts';

export default function SensorChart({ points, series }: {
  points: History['points']; series: Record<string, { units: string; synthetic: boolean }>;
}) {
  const selectionId = useId();
  const [selection, setSelection] = usePresentation('chart-series', '');
  const [range, setRange] = usePresentation('chart-range', 'all');
  const [kinds, setKinds] = usePresentation('chart-kinds', { observed: true, inferred: true });
  const available = useMemo(() => [...new Set(points.flatMap(point => Object.keys(point.readings)))], [points]);
  const metric = available.includes(selection) ? selection : available[0];
  const { units = '', synthetic = false } = series[metric] ?? {};
  const label = (key: string) => key.startsWith('reliability_')
    ? `${sensorNames[key.slice(12) as Modality]} reliability` : metricNames[key] ?? key;
  const data = useMemo(() => points.filter(point => range === 'all' ||
    point.elapsed >= (points.at(-1)?.elapsed ?? 0) - Number(range)).map(point => {
    const value = point.readings[metric];
    return { seconds: point.elapsed, timestamp: point.timestamp, source: value?.source,
      observed: value?.kind === 'observed' ? value.value : null,
      inferred: value?.kind === 'inferred' ? value.value : null };
  }), [points, metric, range]);
  if (!metric) return <p className="intel-muted">Awaiting an eligible reading or reliability score for charting.</p>;
  return <section className="sensor-chart" aria-label="Sensor trends">
    <div className="chart-toolbar"><label htmlFor={selectionId}>Trend</label>
      <select id={selectionId} value={metric} onChange={event => setSelection(event.target.value)}>
        {available.map(key => <option key={key} value={key}>{label(key)}</option>)}
      </select>
      <label>Time range <select value={range} onChange={event => setRange(event.target.value)}>
        <option value="all">Retained history</option><option value="30">Latest 30 s</option>
        <option value="10">Latest 10 s</option><option value="3">Latest 3 s</option>
      </select></label>
      <button onClick={() => setRange('all')} disabled={range === 'all'}>Reset zoom</button>
      <label className="observed"><input type="checkbox" checked={kinds.observed}
        onChange={event => setKinds({ ...kinds, observed: event.target.checked })} />{metric.startsWith('reliability_') ? 'Published score' : synthetic ? 'Simulated measurement' : 'Observed'}</label>
      <label className="inferred"><input type="checkbox" checked={kinds.inferred}
        onChange={event => setKinds({ ...kinds, inferred: event.target.checked })} />Inferred</label>
      <small>Gaps indicate unavailable evidence</small>
    </div>
    <div className="trend-chart-area"><ResponsiveContainer width="100%" height="100%" debounce={100}>
      <LineChart data={data} margin={{ left: 6, right: 22, top: 15, bottom: 10 }} accessibilityLayer>
        <CartesianGrid stroke="#344447" strokeDasharray="3 5" />
        <XAxis dataKey="seconds" type="number" domain={['dataMin', 'dataMax']} unit=" s" tick={{ fill: '#b8c7c7' }} />
        <YAxis unit={units ? ` ${units}` : ''} tick={{ fill: '#b8c7c7' }} width={78} />
        <Tooltip content={({ active, payload }) => {
          const point = payload?.[0]?.payload as (typeof data)[number] | undefined;
          return active && point ? <div className="chart-tooltip">{point.seconds.toFixed(3)} s · {point.timestamp} ns
            {point.source && <div>Source {point.source} ns</div>}
            <div>{payload?.map(entry => `${entry.name} ${typeof entry.value === 'number'
              ? Number(entry.value.toFixed(3)) : entry.value}${units ? ` ${units}` : ''}`).join(' · ')}</div></div> : null;
        }} />
        <Line hide={!kinds.observed} dataKey="observed" name={metric.startsWith('reliability_') ? 'Published score' : synthetic ? 'Simulated' : 'Observed'} stroke="#86e4c1" strokeWidth={2}
          isAnimationActive={false} connectNulls={false} dot={data.length < 5} />
        <Line hide={!kinds.inferred} dataKey="inferred" name="Inferred" stroke="#f5c180" strokeWidth={2} strokeDasharray="6 4"
          isAnimationActive={false} connectNulls={false} dot={data.length < 5} />
      </LineChart>
    </ResponsiveContainer></div>
  </section>;
}
