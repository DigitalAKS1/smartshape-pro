import React, { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { ArrowDownRight, ArrowRight, ArrowUpRight, Minus, RefreshCw } from 'lucide-react';
import { misReports } from '../../lib/api';
import ReportChart, { fmt } from './ReportChart';

const MONEY = /value|money/i;

/**
 * The single dashboard: every headline number against the period before it, then
 * one small chart per report. Each card opens its full report.
 */
export default function MISDashboard({ params, periodLabel, onOpen }) {
  const [d, setD] = useState(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    misReports.dashboard(params).then(r => setD(r.data))
      .catch(e => toast.error(e?.response?.data?.detail || 'Could not load the dashboard'))
      .finally(() => setLoading(false));
  }, [params]);
  useEffect(() => { load(); }, [load]);

  if (!d) return <div className="p-10 text-center text-[var(--text-muted)]">{loading ? 'Loading dashboard…' : 'No data'}</div>;
  const card = 'rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)]';

  return (
    <div className="space-y-3" data-testid="mis-dashboard">
      <div className="flex flex-wrap items-center gap-2 text-sm text-[var(--text-secondary)]">
        <span><b className="text-[var(--text-primary)]">{periodLabel}</b> · compared with the {d.previous?.date_from === d.previous?.date_to ? 'day' : 'period'} before ({d.previous?.date_from} to {d.previous?.date_to})</span>
        <button type="button" onClick={load} className="ml-auto inline-flex items-center gap-1 text-xs text-[var(--text-muted)] hover:text-[#e94560]">
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
        </button>
      </div>

      {/* Headline numbers with change */}
      {d.kpis?.length > 0 && (
        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2">
          {d.kpis.map(k => {
            const up = k.change > 0, down = k.change < 0;
            const Icon = up ? ArrowUpRight : down ? ArrowDownRight : Minus;
            return (
              <div key={k.metric} className={`${card} px-3 py-2.5`}>
                <div className="text-[11px] text-[var(--text-muted)] truncate">{k.metric}</div>
                <div className="text-xl font-bold text-[var(--text-primary)] leading-tight">{fmt(k.current, MONEY.test(k.metric) ? 'money' : 'num')}</div>
                <div className={`mt-0.5 inline-flex items-center gap-0.5 text-[11px] font-medium ${up ? 'text-emerald-600' : down ? 'text-red-500' : 'text-[var(--text-muted)]'}`}>
                  <Icon className="h-3 w-3" />
                  {k.change === 0 ? 'same' : `${up ? '+' : ''}${fmt(k.change, MONEY.test(k.metric) ? 'money' : 'num')}`}
                  <span className="text-[var(--text-muted)] font-normal ml-1">was {fmt(k.previous, MONEY.test(k.metric) ? 'money' : 'num')}</span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Things that need attention today */}
      {d.alerts?.length > 0 && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
          {d.alerts.map(a => (
            <button key={a.label} type="button" onClick={() => onOpen(a.report)}
              className={`${card} px-3 py-2.5 text-left hover:border-[#e94560] ${a.value > 0 ? 'border-amber-400/60 bg-amber-400/5' : ''}`}>
              <div className="text-[11px] text-[var(--text-muted)]">{a.label}</div>
              <div className={`text-xl font-bold ${a.value > 0 ? 'text-amber-600' : 'text-emerald-600'}`}>{fmt(a.value, a.type)}</div>
              <div className="text-[11px] text-[#e94560] inline-flex items-center gap-0.5">See list <ArrowRight className="h-3 w-3" /></div>
            </button>
          ))}
        </div>
      )}

      {/* One card per report */}
      <div className="grid md:grid-cols-2 2xl:grid-cols-3 gap-3">
        {(d.cards || []).map(c => (
          <div key={c.key} className={`${card} p-3 flex flex-col`}>
            <div className="flex items-start gap-2">
              <div className="min-w-0">
                <div className="font-semibold text-[var(--text-primary)] leading-tight">{c.title}</div>
                <div className="text-[11px] text-[var(--text-muted)] truncate">
                  {(c.summary || []).slice(0, 3).map(s => `${s.label}: ${fmt(s.value, s.type)}`).join('  ·  ')}
                </div>
              </div>
              <button type="button" onClick={() => onOpen(c.key)} data-testid={`dash-open-${c.key}`}
                className="ml-auto shrink-0 inline-flex items-center gap-0.5 text-xs text-[#e94560] font-medium hover:underline">
                Full report <ArrowRight className="h-3 w-3" />
              </button>
            </div>
            <div className="mt-2 flex-1"><ReportChart chart={c.chart} height={200} compact /></div>
          </div>
        ))}
      </div>
      <p className="text-[11px] text-[var(--text-muted)]">Generated {d.generated_at}. Stock, pipeline, outstanding and "need attention" numbers are as of now; the rest follow the chosen dates.</p>
    </div>
  );
}
