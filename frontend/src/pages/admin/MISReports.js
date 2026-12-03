import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { BarChart3, CalendarClock, ChevronDown, Download, FileSpreadsheet, FileText, Filter, LayoutDashboard, RefreshCw, Search, Table2, X } from 'lucide-react';
import AdminLayout from '../../components/layouts/AdminLayout';
import { misReports } from '../../lib/api';
import ReportChart, { fmt } from '../../components/mis/ReportChart';
import MISDashboard from '../../components/mis/MISDashboard';
import MISSchedule from '../../components/mis/MISSchedule';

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
    case 'last_week': return [iso(new Date(y, m, t.getDate() - dow - 7)), iso(new Date(y, m, t.getDate() - dow - 1))];
    case 'last_month': return [iso(new Date(y, m - 1, 1)), iso(new Date(y, m, 0))];
    case 'quarter': return [iso(new Date(y, Math.floor(m / 3) * 3, 1)), iso(t)];
    case 'fy': return [iso(new Date(fy, 3, 1)), iso(t)];
    case 'last_fy': return [iso(new Date(fy - 1, 3, 1)), iso(new Date(fy, 2, 31))];
    default: return [iso(new Date(y, m, 1)), iso(t)];      // this month
  }
}
const PRESETS = [['month', 'This month'], ['today', 'Today'], ['yesterday', 'Yesterday'], ['week', 'This week'], ['last_week', 'Last week'],
  ['last_month', 'Last month'], ['quarter', 'This quarter'], ['fy', 'This financial year'], ['last_fy', 'Last financial year'], ['custom', 'Custom dates']];
// The three review rhythms, one click each.
const RHYTHM = [['today', 'Today'], ['yesterday', 'Daily (yesterday)'], ['last_week', 'Weekly (last week)'], ['last_month', 'Monthly (last month)'], ['month', 'This month'], ['fy', 'This year (FY)']];

export default function MISReports() {
  const [cat, setCat] = useState({ reports: [], agents: [], own_only: false });
  const [view, setView] = useState('dashboard');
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
  // Column filters of the open report: tick-lists (Vendor, Status, Agent…) and one number range.
  const [sel, setSel] = useState({});
  const [numKey, setNumKey] = useState('');
  const [numMin, setNumMin] = useState('');
  const [numMax, setNumMax] = useState('');
  const [openFacet, setOpenFacet] = useState('');
  useEffect(() => { setSel({}); setNumKey(''); setNumMin(''); setNumMax(''); setOpenFacet(''); }, [key]);

  useEffect(() => {
    misReports.catalogue().then(r => { setCat(r.data); if (r.data.reports?.length) setKey(k => k || r.data.reports[0].key); })
      .catch(() => toast.error('Could not load reports'));
  }, []);

  const params = useMemo(() => ({ date_from: from, date_to: to, agent }), [from, to, agent]);
  const flt = useMemo(() => {
    const picked = Object.fromEntries(Object.entries(sel).filter(([, v]) => v.length));
    const num = numKey && (numMin !== '' || numMax !== '') ? { [numKey]: [numMin, numMax] } : {};
    return Object.keys(picked).length || Object.keys(num).length ? JSON.stringify({ sel: picked, num }) : '';
  }, [sel, numKey, numMin, numMax]);
  const runParams = useMemo(() => (flt ? { ...params, flt } : params), [params, flt]);
  const activeFilters = Object.values(sel).filter(v => v.length).length + (numKey && (numMin !== '' || numMax !== '') ? 1 : 0);
  const toggleSel = (col, value) => setSel(v => { const cur = v[col] || []; return { ...v, [col]: cur.includes(value) ? cur.filter(x => x !== value) : [...cur, value] }; });
  const clearFilters = () => { setSel({}); setNumMin(''); setNumMax(''); setOpenFacet(''); };
  const load = useCallback(() => {
    if (!key || view !== 'reports') return;
    setLoading(true);
    misReports.run(key, runParams).then(r => { setRep(r.data); setSort({ key: '', dir: 1 }); setLimit(200); })
      .catch(e => { setRep(null); toast.error(e?.response?.data?.detail || 'Could not run the report'); })
      .finally(() => setLoading(false));
  }, [key, runParams, view]);
  useEffect(() => { load(); }, [load]);

  const pick = (id) => { setRange(id); if (id !== 'custom') setDates(preset(id)); };
  const openReport = (k) => { setKey(k); setQ(''); setView('reports'); window.scrollTo({ top: 0 }); };
  const download = async (format) => {
    setBusy(format);
    try { await misReports.download(key, { ...runParams, format }); }
    catch { toast.error('Download failed'); }
    finally { setBusy(''); }
  };

  const groups = useMemo(() => {
    const g = {};
    (cat.reports || []).forEach(r => { (g[r.category] = g[r.category] || []).push(r); });
    return Object.entries(g);
  }, [cat.reports]);
  const meta = (cat.reports || []).find(r => r.key === key);
  const periodLabel = (PRESETS.find(p => p[0] === range) || [])[1] === 'Custom dates' || !PRESETS.find(p => p[0] === range)
    ? `${from} to ${to}` : `${(PRESETS.find(p => p[0] === range) || [])[1]} (${from === to ? from : `${from} to ${to}`})`;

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
  const tab = (id) => `inline-flex items-center gap-1.5 h-9 px-4 rounded-lg text-sm font-semibold transition-colors ${view === id ? 'bg-[#e94560] text-white' : 'text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]'}`;

  const DateFilters = (
    <>
      <select className={inp} value={range} onChange={e => pick(e.target.value)} data-testid="mis-range">
        {PRESETS.map(([id, l]) => <option key={id} value={id}>{l}</option>)}
      </select>
      <input type="date" className={inp} value={from} onChange={e => { setRange('custom'); setDates([e.target.value, to]); }} />
      <span className="text-[var(--text-muted)] text-sm">to</span>
      <input type="date" className={inp} value={to} onChange={e => { setRange('custom'); setDates([from, e.target.value]); }} />
    </>
  );
  const AgentFilter = !cat.own_only && (
    <select className={inp} value={agent} onChange={e => setAgent(e.target.value)} data-testid="mis-agent">
      <option value="">All agents</option>
      {(cat.agents || []).map(a => <option key={a.email} value={a.email}>{a.name}</option>)}
    </select>
  );

  return (
    <AdminLayout>
      <div className="space-y-3" data-testid="mis-reports-page">
        <div className="flex flex-wrap items-center gap-2">
          <BarChart3 className="h-6 w-6 text-[#e94560]" />
          <div className="mr-auto">
            <h1 className="text-xl font-semibold text-[var(--text-primary)] leading-tight">MIS — Dashboard &amp; Reports</h1>
            <p className="text-xs text-[var(--text-muted)]">One place to see the whole business, open any report, and get it by e-mail daily, weekly or monthly.</p>
          </div>
          <div className="inline-flex gap-1 p-1 rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)]">
            <button type="button" className={tab('dashboard')} onClick={() => setView('dashboard')} data-testid="mis-tab-dashboard"><LayoutDashboard className="h-4 w-4" /> Dashboard</button>
            <button type="button" className={tab('reports')} onClick={() => setView('reports')} data-testid="mis-tab-reports"><Table2 className="h-4 w-4" /> Reports</button>
            {cat.can_download && <button type="button" className={tab('schedule')} onClick={() => setView('schedule')} data-testid="mis-tab-schedule"><CalendarClock className="h-4 w-4" /> Daily / Weekly / Monthly e-mail</button>}
          </div>
        </div>
        {cat.own_only && <p className="text-xs text-amber-600">You are seeing your own records only.</p>}

        {view === 'schedule' && <MISSchedule />}

        {view === 'dashboard' && (
          <>
            <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] p-3 flex flex-wrap items-center gap-2">
              {RHYTHM.map(([id, l]) => (
                <button key={id} type="button" onClick={() => pick(id)} data-testid={`mis-rhythm-${id}`}
                  className={`h-8 px-3 rounded-full text-sm border ${range === id ? 'bg-[#e94560] text-white border-[#e94560] font-semibold' : 'border-[var(--border-color)] text-[var(--text-secondary)] hover:border-[#e94560]'}`}>{l}</button>
              ))}
              <span className="w-px h-6 bg-[var(--border-color)] mx-1" />
              <input type="date" className={inp} value={from} onChange={e => { setRange('custom'); setDates([e.target.value, to]); }} />
              <span className="text-[var(--text-muted)] text-sm">to</span>
              <input type="date" className={inp} value={to} onChange={e => { setRange('custom'); setDates([from, e.target.value]); }} />
              {AgentFilter}
            </div>
            <MISDashboard params={params} periodLabel={periodLabel} onOpen={openReport} />
          </>
        )}

        {view === 'reports' && (
          <div className="grid lg:grid-cols-[250px_1fr] gap-3 items-start">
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
              <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] p-3 flex flex-wrap items-end gap-2">
                <div className="mr-auto min-w-[180px]">
                  <h2 className="text-lg font-semibold text-[var(--text-primary)] leading-tight">{meta?.title || 'Report'}</h2>
                  <p className="text-xs text-[var(--text-muted)]">{meta?.description}</p>
                </div>
                {meta?.uses_dates && DateFilters}
                {meta?.uses_agent && AgentFilter}
                <button type="button" onClick={load} className={`${btn} border border-[var(--border-color)] text-[var(--text-secondary)]`} title="Refresh">
                  <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
                </button>
                {cat.can_download && (
                  <>
                    <button type="button" onClick={() => download('xlsx')} disabled={!rep || !!busy} className={`${btn} bg-emerald-600 text-white`} data-testid="mis-xlsx">
                      <FileSpreadsheet className="h-4 w-4" /> {busy === 'xlsx' ? 'Preparing…' : 'Excel'}
                    </button>
                    <button type="button" onClick={() => download('pdf')} disabled={!rep || !!busy} className={`${btn} bg-[#e94560] text-white`} data-testid="mis-pdf">
                      <FileText className="h-4 w-4" /> {busy === 'pdf' ? 'Preparing…' : 'PDF'}
                    </button>
                  </>
                )}
              </div>

              {/* Filters: every report offers its own, worked out from its columns */}
              {rep && ((rep.facets || []).length > 0 || (rep.number_filters || []).length > 0) && (
                <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] px-3 py-2 flex flex-wrap items-center gap-2" data-testid="mis-filters">
                  <span className="inline-flex items-center gap-1 text-sm font-semibold text-[var(--text-primary)]"><Filter className="h-4 w-4 text-[#e94560]" /> Filter</span>
                  {(rep.facets || []).map(fc => {
                    const picked = sel[fc.key] || [];
                    return (
                      <div key={fc.key} className="relative">
                        <button type="button" onClick={() => setOpenFacet(o => (o === fc.key ? '' : fc.key))} data-testid={`mis-facet-${fc.key}`}
                          className={`inline-flex items-center gap-1 h-8 px-2.5 rounded-lg border text-sm ${picked.length ? 'border-[#e94560] text-[#e94560] bg-[#e94560]/5 font-medium' : 'border-[var(--border-color)] text-[var(--text-secondary)]'}`}>
                          {fc.label}{picked.length ? ` (${picked.length})` : ''} <ChevronDown className="h-3.5 w-3.5" />
                        </button>
                        {openFacet === fc.key && (
                          <div className="absolute left-0 top-9 z-30 w-64 max-h-72 overflow-auto rounded-lg border border-[var(--border-color)] bg-[var(--bg-card)] shadow-xl p-1">
                            {fc.options.map(o => (
                              <label key={o.value} className="flex items-center gap-2 px-2 py-1.5 rounded-md text-sm cursor-pointer hover:bg-[var(--bg-hover)] text-[var(--text-primary)]">
                                <input type="checkbox" className="accent-[#e94560]" checked={picked.includes(o.value)} onChange={() => toggleSel(fc.key, o.value)} />
                                <span className="truncate">{o.value}</span>
                                <span className="ml-auto text-xs text-[var(--text-muted)]">{o.count}</span>
                              </label>
                            ))}
                            <button type="button" onClick={() => setOpenFacet('')} className="w-full mt-1 h-8 rounded-md bg-[#e94560] text-white text-sm font-medium">Done</button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {(rep.number_filters || []).length > 0 && (
                    <span className="inline-flex items-center gap-1">
                      <select className={inp + ' h-8'} value={numKey} onChange={e => setNumKey(e.target.value)} data-testid="mis-num-col">
                        <option value="">Number between…</option>
                        {rep.number_filters.map(n => <option key={n.key} value={n.key}>{n.label}</option>)}
                      </select>
                      {numKey && (
                        <>
                          <input type="number" className={inp + ' h-8 w-24'} placeholder="from" value={numMin} onChange={e => setNumMin(e.target.value)} />
                          <span className="text-[var(--text-muted)] text-sm">to</span>
                          <input type="number" className={inp + ' h-8 w-24'} placeholder="to" value={numMax} onChange={e => setNumMax(e.target.value)} />
                        </>
                      )}
                    </span>
                  )}
                  {activeFilters > 0 && (
                    <>
                      <button type="button" onClick={clearFilters} className="inline-flex items-center gap-1 h-8 px-2 text-sm text-[#e94560] hover:underline" data-testid="mis-clear-filters">
                        <X className="h-3.5 w-3.5" /> Clear filters
                      </button>
                      <span className="text-xs text-[var(--text-muted)]">Showing {rep.rows.length} of {rep.total_rows} rows — Excel and PDF download the same filtered view.</span>
                    </>
                  )}
                </div>
              )}

              {loading && !rep && <div className="p-10 text-center text-[var(--text-muted)]">Loading report…</div>}
              {rep && (
                <>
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

                  <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)]">
                    <div className="flex flex-wrap items-center gap-2 px-3 py-2 border-b border-[var(--border-color)]">
                      <span className="text-sm text-[var(--text-secondary)]"><b>{rows.length}</b> row{rows.length === 1 ? '' : 's'}{q && rep.rows.length !== rows.length ? ` of ${rep.rows.length}` : ''}</span>
                      <span className="text-xs text-[var(--text-muted)]">Click a column heading to sort.</span>
                      <div className="relative ml-auto">
                        <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                        <input className={`${inp} pl-7 w-56`} placeholder="Search in this report…" value={q} onChange={e => setQ(e.target.value)} />
                      </div>
                    </div>
                    <div className="overflow-auto max-h-[60vh]" data-nocopy>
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
                                <td key={c.key} className={`px-3 py-2 text-[var(--text-primary)] ${['num', 'money', 'pct'].includes(c.type) ? 'text-right tabular-nums whitespace-nowrap' : ''} ${c.type === 'date' ? 'whitespace-nowrap' : ''} ${c.key === 'trend' ? (String(r[c.key]).startsWith('▲') ? 'text-emerald-600 font-medium' : String(r[c.key]).startsWith('▼') ? 'text-red-500 font-medium' : '') : ''}`}>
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
                          <Download className="h-3.5 w-3.5 rotate-180" /> Showing {limit} of {rows.length} — show more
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
        )}
      </div>
    </AdminLayout>
  );
}
