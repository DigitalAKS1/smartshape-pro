import React from 'react';
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';

export const COLORS = ['#e94560', '#3b82f6', '#10b981', '#f59e0b', '#8b5cf6', '#64748b', '#06b6d4'];

export const fmt = (v, type) => {
  if (v === null || v === undefined || v === '') return '';
  if (type === 'money') return `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
  if (type === 'pct') return `${Number(v).toFixed(1)}%`;
  if (type === 'num') return Number(v).toLocaleString('en-IN', { maximumFractionDigits: 1 });
  return String(v);
};
export const short = (v) => (Math.abs(v) >= 1e7 ? `${(v / 1e7).toFixed(1)}Cr` : Math.abs(v) >= 1e5 ? `${(v / 1e5).toFixed(1)}L` : Math.abs(v) >= 1e3 ? `${(v / 1e3).toFixed(0)}k` : v);

/** One chart for a MIS report's `chart` object ({type, x, series, data, stacked}). */
export default function ReportChart({ chart, height = 256, compact = false }) {
  if (!chart || !(chart.data || []).length) return <div className="h-full min-h-[120px] flex items-center justify-center text-xs text-[var(--text-muted)]">No data for these dates</div>;
  const { type, x, series, data, stacked } = chart;
  const axis = { fontSize: compact ? 10 : 11, fill: 'var(--text-muted)' };
  const many = data.length > (compact ? 4 : 6);
  return (
    <div style={{ height }} className="w-full" data-testid="mis-chart">
      <ResponsiveContainer width="100%" height="100%">
        {type === 'pie' ? (
          <PieChart>
            <Pie data={data} dataKey={series[0].key} nameKey={x} outerRadius={compact ? 62 : 90} label={(e) => `${e[x]} (${e[series[0].key]})`} fontSize={compact ? 10 : 12}>
              {data.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
            </Pie>
            <Tooltip />
          </PieChart>
        ) : type === 'line' ? (
          <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--border-color)" />
            <XAxis dataKey={x} tick={axis} /><YAxis tick={axis} tickFormatter={short} allowDecimals={false} width={38} />
            <Tooltip />{!compact && <Legend />}
            {series.map((s, i) => <Line key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={COLORS[i % COLORS.length]} strokeWidth={2} dot={{ r: compact ? 2 : 3 }} />)}
          </LineChart>
        ) : (
          <BarChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--border-color)" />
            <XAxis dataKey={x} tick={axis} interval={0} angle={many ? -20 : 0} textAnchor={many ? 'end' : 'middle'} height={many ? 56 : 28} />
            <YAxis tick={axis} tickFormatter={short} width={42} />
            <Tooltip formatter={(v) => Number(v).toLocaleString('en-IN')} />{(!compact || series.length > 1) && <Legend wrapperStyle={{ fontSize: 11 }} />}
            {series.map((s, i) => <Bar key={s.key} dataKey={s.key} name={s.label} fill={COLORS[i % COLORS.length]} stackId={stacked ? 'a' : undefined} radius={stacked ? 0 : [4, 4, 0, 0]} />)}
          </BarChart>
        )}
      </ResponsiveContainer>
    </div>
  );
}
