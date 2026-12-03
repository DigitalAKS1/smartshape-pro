import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { BarChart3, Download, FileSpreadsheet, FileText, RefreshCw, Search } from 'lucide-react';
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import AdminLayout from '../../components/layouts/AdminLayout';
import { misReports } from '../../lib/api';

const COLORS = ['#e94560', '#3b82f6', '#10b981', '#f59e0b', '#8b5cf6', '#64748b', '#06b6d4'];
const iso = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);

// Date presets a manager actually asks for. Financial year = April to March.
function preset(id) {
  const t = new Date();
  const y = t.getFullYear(), m = t.getMonth();
  const fy = m >= 3 ? y : y - 1;
  const dow = (t.getDay() + 6) % 7;                       // Monday = 0
  switch (id) {
    case 'today': return [iso(t), iso(t)];
    case 'yesterday': { const d = new Date(y, m, t.getDate() - 1); return [iso(d), iso(d)]; }
    case 'week': return [iso(new Date(y, m, t.getDate() - dow)), iso(t)];
    case 'last_month': return [iso(new Date(y, m - 1, 1)), iso(new Date(y, m, 0))];
    case 'quarter': return [iso(new Date(y, Math.floor(m / 3) * 3, 1)), iso(t)];
    case 'fy': return [iso(new Date(fy, 3, 1)), iso(t)];
    case 'last_fy': return [iso(new Date(fy - 1, 3, 1)), iso(new Date(fy, 2, 31))];
    default: return [iso(new Date(y, m, 1)), iso(t)];      // this month
  }
}
const PRESETS = [['month', 'This month'], ['today', 'Today'], ['yesterday', 'Yesterday'], ['week', 'This week'],
  ['last_month', 'Last month'], ['quarter', 'This quarter'], ['fy', 'This financial year'], ['last_fy', 'Last financial year'], ['custom', 'Custom dates']];

const fmt = (v, type) => {
  if (v === null || v === undefined || v === '') return '';
  if (type === 'money') return `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
  if (type === 'pct') return `${Number(v).toFixed(1)}%`;
  if (type === 'num') return Number(v).toLocaleString('en-IN', { maximumFractionDigits: 1 });
  return String(v);
};
const short = (v) => (Math.abs(v) >= 1e7 ? `${(v / 1e7).toFixed(1)}Cr` : Math.abs(v) >= 1e5 ? `${(v / 1e5).toFixed(1)}L` : Math.abs(v) >= 1e3 ? `${(v / 1e3).toFixed(0)}k` : v);

function ReportChart({ chart }) {
  if (!chart || !(chart.data || []).length) return null;
  const { type, x, series, data, stacked } = chart;
  const axis = { fontSize: 11, fill: 'var(--text-muted)' };
  return (
    <div className="h-64 w-full" data-testid="mis-chart">
      <ResponsiveContainer width="100%" height="100%">
        {type === 'pie' ? (
          <PieChart>
            <Pie data={data} dataKey={series[0].key} nameKey={x} outerRadius={90} label={(e) => `${e[x]} (${e[series[0].key]})`}>
              {data.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
            </Pie>
            <Tooltip />
          </PieChart>
        ) : type === 'line' ? (
          <LineChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--border-color)" />
            <XAxis dataKey={x} tick={axis} /><YAxis tick={axis} tickFormatter={short} allowDecimals={false} />
            <Tooltip /><Legend />
            {series.map((s, i) => <Line key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={COLORS[i % COLORS.length]} strokeWidth={2} dot={{ r: 3 }} />)}
          </LineChart>
        ) : (
          <BarChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--border-color)" />
            <XAxis dataKey={x} tick={axis} interval={0} angle={data.length > 6 ? -20 : 0} textAnchor={data.length > 6 ? 'end' : 'middle'} height={data.length > 6 ? 60 : 30} />
            <YAxis tick={axis} tickFormatter={short} />
            <Tooltip formatter={(v) => Number(v).toLocaleString('en-IN')} /><Legend />
            {series.map((s, i) => <Bar key={s.key} dataKey={s.key} name={s.label} fill={COLORS[i % COLORS.length]} stackId={stacked ? 'a' : undefined} radius={stacked ? 0 : [4, 4, 0, 0]} />)}
          </BarChart>
        )}
      </ResponsiveContainer>
    </div>
  );
}

export default function MISReports() {
  const [cat, setCat] = useState({ reports: [], agents: [], own_only: false });
  const [key, setKey] = useState('');
  const [range, setRange] = useState('month');
  const [[from, to], setDates] = useState(preset('month'));
  const [agent, setAgent] = useState('');
  const [rep, setRep] = useState(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState('');
  const [q, setQ] = useState('');
  const [sort, setSort] = useState({ key: '', dir: 1 });
  const [limit, setLimit] = useState(200);

  useEffect(() => {
    misReports.catalogue().then(r => { setCat(r.data); if (r.data.reports?.length) setKey(k => k || r.data.reports[0].key); })
      .catch(() => toast.error('Could not load reports'));
  }, []);

  const params = useMemo(() => ({ date_from: from, date_to: to, agent }), [from, to, agent]);
  const load = useCallback(() => {
    if (!key) return;
    setLoading(true);
    misReports.run(key, params).then(r => { setRep(r.data); setSort({ key: '', dir: 1 }); setLimit(200); })
      .catch(e => { setRep(null); toast.error(e?.response?.data?.detail || 'Could not run the report'); })
      .finally(() => setLoading(false));
  }, [key, params]);
  useEffect(() => { load(); }, [load]);

  const pick = (id) => { setRange(id); if (id !== 'custom') setDates(preset(id)); };
  const download = async (format) => {
    setBusy(format);
    try { await misReports.download(key, { ...params, format }); }
    catch { toast.error('Download failed'); }
    finally { setBusy(''); }
  };

  const groups = useMemo(() => {
    const g = {};
    (cat.reports || []).forEach(r => { (g[r.category] = g[r.category] || []).push(r); });
    return Object.entries(g);
  }, [cat.reports]);
  const meta = (cat.reports || []).find(r => r.key === key);

  const rows = useMemo(() => {
    let out = rep?.rows || [];
    const n = q.trim().toLowerCase();
    if (n) out = out.filter(r => Object.values(r).some(v => String(v ?? '').toLowerCase().includes(n)));
    if (sort.key) {
      out = [...out].sort((a, b) => {
        const x = a[sort.key], y = b[sort.key];
        return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x ?? '').localeCompare(String(y ?? ''))) * sort.dir;
      });
    }
    return out;
  }, [rep, q, sort]);

  const inp = 'h-9 px-2 rounded-lg text-sm bg-[var(--bg-primary)] border border-[var(--border-color)] text-[var(--text-primary)]';
  const btn = 'inline-flex items-center gap-1.5 h-9 px-3 rounded-lg text-sm font-medium disabled:opacity-50';

  return (
    <AdminLayout>
      <div className="space-y-3" data-testid="mis-reports-page">
        <div className="flex items-center gap-2">
          <BarChart3 className="h-6 w-6 text-[#e94560]" />
          <div>
            <h1 className="text-xl font-semibold text-[var(--text-primary)] leading-tight">MIS Reports</h1>
            <p className="text-xs text-[var(--text-muted)]">{cat.can_download ? 'Pick a report, choose the dates, then download it as Excel or PDF — with the chart.' : 'Pick a report and choose the dates. Downloading is for the admin only.'}</p>
          </div>
        </div>

        <div className="grid lg:grid-cols-[250px_1fr] gap-3 items-start">
          {/* Report list */}
          <aside className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] p-2 lg:sticky lg:top-3">
            {groups.length === 0 && <p className="p-3 text-sm text-[var(--text-muted)]">No reports are available for your account.</p>}
            {groups.map(([name, list]) => (
              <div key={name} className="mb-2">
                <p className="px-2 pt-2 pb-1 text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--text-muted)]">{name}</p>
                {list.map(r => (
                  <button key={r.key} type="button" onClick={() => { setKey(r.key); setQ(''); }} title={r.description} data-testid={`mis-pick-${r.key}`}
                    className={`w-full text-left px-2.5 py-2 rounded-lg text-sm transition-colors ${key === r.key ? 'bg-[#e94560] text-white font-semibold' : 'text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]'}`}>
                    {r.title}
                  </button>
                ))}
              </div>
            ))}
          </aside>

          <section className="space-y-3 min-w-0">
            {/* Filters + downloads */}
            <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] p-3 flex flex-wrap items-end gap-2">
              <div className="mr-auto min-w-[180px]">
                <h2 className="text-lg font-semibold text-[var(--text-primary)] leading-tight">{meta?.title || 'Report'}</h2>
                <p className="text-xs text-[var(--text-muted)]">{meta?.description}</p>
              </div>
              {meta?.uses_dates && (
                <>
                  <select className={inp} value={range} onChange={e => pick(e.target.value)} data-testid="mis-range">
                    {PRESETS.map(([id, l]) => <option key={id} value={id}>{l}</option>)}
                  </select>
                  <input type="date" className={inp} value={from} onChange={e => { setRange('custom'); setDates([e.target.value, to]); }} />
                  <span className="text-[var(--text-muted)] text-sm pb-2">to</span>
                  <input type="date" className={inp} value={to} onChange={e => { setRange('custom'); setDates([from, e.target.value]); }} />
                </>
              )}
              {meta?.uses_agent && !cat.own_only && (
                <select className={inp} value={agent} onChange={e => setAgent(e.target.value)} data-testid="mis-agent">
                  <option value="">All agents</option>
                  {(cat.agents || []).map(a => <option key={a.email} value={a.email}>{a.name}</option>)}
                </select>
              )}
              <button type="button" onClick={load} className={`${btn} border border-[var(--border-color)] text-[var(--text-secondary)]`} title="Refresh">
                <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
              </button>
              {cat.can_download && (<>
              <button type="button" onClick={() => download('xlsx')} disabled={!rep || !!busy} className={`${btn} bg-emerald-600 text-white`} data-testid="mis-xlsx">
                <FileSpreadsheet className="h-4 w-4" /> {busy === 'xlsx' ? 'Preparing…' : 'Excel'}
              </button>
              <button type="button" onClick={() => download('pdf')} disabled={!rep || !!busy} className={`${btn} bg-[#e94560] text-white`} data-testid="mis-pdf">
                <FileText className="h-4 w-4" /> {busy === 'pdf' ? 'Preparing…' : 'PDF'}
              </button>
              </>)}
            </div>
            {cat.own_only && <p className="text-xs text-amber-600">You are seeing your own records only.</p>}

            {loading && !rep && <div className="p-10 text-center text-[var(--text-muted)]">Loading report…</div>}
            {rep && (
              <>
                {/* Headline numbers */}
                <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-2">
                  {(rep.summary || []).map(s => (
                    <div key={s.label} className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] px-3 py-2.5">
                      <div className="text-[11px] text-[var(--text-muted)]">{s.label}</div>
                      <div className="text-xl font-bold text-[var(--text-primary)]">{fmt(s.value, s.type)}</div>
                    </div>
                  ))}
                </div>

                {rep.chart?.data?.length > 0 && (
                  <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] p-3">
                    <ReportChart chart={rep.chart} />
                  </div>
                )}

                {/* Table */}
                <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)]">
                  <div className="flex flex-wrap items-center gap-2 px-3 py-2 border-b border-[var(--border-color)]">
                    <span className="text-sm text-[var(--text-secondary)]"><b>{rows.length}</b> row{rows.length === 1 ? '' : 's'}{q && rep.rows.length !== rows.length ? ` of ${rep.rows.length}` : ''}</span>
                    <span className="text-xs text-[var(--text-muted)]">Click a column heading to sort.</span>
                    <div className="relative ml-auto">
                      <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                      <input className={`${inp} pl-7 w-56`} placeholder="Search in this report…" value={q} onChange={e => setQ(e.target.value)} />
                    </div>
                  </div>
                  <div className="overflow-auto max-h-[60vh]">
                    <table className="w-full text-sm">
                      <thead className="sticky top-0 z-10">
                        <tr>{rep.columns.map(c => (
                          <th key={c.key} onClick={() => setSort(s => ({ key: c.key, dir: s.key === c.key ? -s.dir : (['num', 'money', 'pct'].includes(c.type) ? -1 : 1) }))}
                            className={`px-3 py-2 text-xs font-semibold uppercase tracking-wide whitespace-nowrap cursor-pointer select-none bg-[var(--bg-primary)] text-[var(--text-muted)] border-b border-[var(--border-color)] ${['num', 'money', 'pct'].includes(c.type) ? 'text-right' : 'text-left'}`}>
                            {c.label}{sort.key === c.key ? (sort.dir > 0 ? ' ▲' : ' ▼') : ''}
                          </th>
                        ))}</tr>
                      </thead>
                      <tbody>
                        {rows.slice(0, limit).map((r, i) => (
                          <tr key={i} className="border-b border-[var(--border-color)] hover:bg-[var(--bg-hover)]">
                            {rep.columns.map(c => (
                              <td key={c.key} className={`px-3 py-2 text-[var(--text-primary)] ${['num', 'money', 'pct'].includes(c.type) ? 'text-right tabular-nums whitespace-nowrap' : ''} ${['date'].includes(c.type) ? 'whitespace-nowrap' : ''}`}>
                                {fmt(r[c.key], c.type)}
                              </td>
                            ))}
                          </tr>
                        ))}
                        {rows.length === 0 && <tr><td colSpan={rep.columns.length} className="px-3 py-10 text-center text-[var(--text-muted)]">No records for these filters.</td></tr>}
                      </tbody>
                    </table>
                  </div>
                  {rows.length > limit && (
                    <div className="px-3 py-2 text-center border-t border-[var(--border-color)]">
                      <button type="button" onClick={() => setLimit(l => l + 500)} className="text-sm text-[#e94560] font-medium inline-flex items-center gap-1">
                        <Download className="h-3.5 w-3.5 rotate-180" /> Showing {limit} of {rows.length} — show more (Excel has all rows)
                      </button>
                    </div>
                  )}
                </div>
                {rep.note && <p className="text-xs text-[var(--text-muted)]">Note: {rep.note}</p>}
                <p className="text-[11px] text-[var(--text-muted)]">Generated {rep.generated_at}</p>
              </>
            )}
          </section>
        </div>
      </div>
    </AdminLayout>
  );
}
