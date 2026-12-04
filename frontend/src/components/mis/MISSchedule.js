import React, { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { CalendarClock, CheckCircle2, Mail, Send, XCircle } from 'lucide-react';
import { misReports } from '../../lib/api';

const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const KINDS = [
  ['daily', 'Daily report', 'Every morning — covers yesterday'],
  ['weekly', 'Weekly report', 'Once a week — covers last Monday to Sunday'],
  ['monthly', 'Monthly report', 'Once a month — covers the month just ended'],
];

/** Admin: switch the daily / weekly / monthly e-mail on, choose who gets it, send one now. */
export default function MISSchedule() {
  const [data, setData] = useState(null);
  const [s, setS] = useState(null);
  const [rec, setRec] = useState('');
  const [cc, setCc] = useState('');
  const [busy, setBusy] = useState('');

  const load = useCallback(() => misReports.getSchedule().then(r => {
    setData(r.data); setS(r.data.schedule); setRec((r.data.schedule.recipients || []).join(', ')); setCc((r.data.schedule.cc || []).join(', '));
  }).catch(e => toast.error(e?.response?.data?.detail || 'Could not load the schedule')), []);
  useEffect(() => { load(); }, [load]);

  if (!s) return <div className="p-10 text-center text-[var(--text-muted)]">Loading…</div>;
  const split = v => v.split(/[,;\s]+/).map(x => x.trim()).filter(Boolean);
  const body = () => ({ ...s, recipients: split(rec), cc: split(cc) });
  const save = async (quiet) => {
    setBusy('save');
    try { const r = await misReports.saveSchedule(body()); setS(r.data.schedule); if (!quiet) toast.success('Schedule saved'); return true; }
    catch (e) { toast.error(e?.response?.data?.detail || 'Could not save'); return false; }
    finally { setBusy(''); }
  };
  const sendNow = async (kind) => {
    if (!window.confirm(`Send the ${kind} report now to: ${body().recipients.join(', ') || '(no recipients)'} ?`)) return;
    if (!(await save(true))) return;
    setBusy(kind);
    try { const r = await misReports.sendNow(kind); toast.success(`Sent: ${r.data.subject}`); load(); }
    catch (e) { toast.error(e?.response?.data?.detail || 'Could not send'); load(); }
    finally { setBusy(''); }
  };
  const setK = (kind, patch) => setS(v => ({ ...v, [kind]: { ...v[kind], ...patch } }));
  const toggleReport = (kind, key) => setS(v => {
    const cur = v[kind].reports || [];
    return { ...v, [kind]: { ...v[kind], reports: cur.includes(key) ? cur.filter(k => k !== key) : [...cur, key] } };
  });
  const extra = (data?.reports || []).filter(r => r.key !== 'business_summary');
  const inp = 'h-9 px-2 rounded-lg text-sm bg-[var(--bg-primary)] border border-[var(--border-color)] text-[var(--text-primary)]';
  const card = 'rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] p-4';

  return (
    <div className="space-y-3 max-w-4xl" data-testid="mis-schedule">
      {!data.email_ready && (
        <div className="rounded-lg border border-amber-400/60 bg-amber-400/10 px-3 py-2 text-sm text-[var(--text-primary)]">
          E-mail sending is not set up yet (App Settings → Email). Reports cannot be mailed until it is.
        </div>
      )}
      <div className={card}>
        <div className="flex items-center gap-2 mb-2"><Mail className="h-4 w-4 text-[#e94560]" /><b className="text-[var(--text-primary)]">Who gets the reports</b></div>
        <input className={`${inp} w-full`} value={rec} onChange={e => setRec(e.target.value)} placeholder="owner@company.com, manager@company.com" data-testid="mis-recipients" />
        <p className="text-xs text-[var(--text-muted)] mt-1">Separate e-mail addresses with a comma. Nothing is sent until an address is here and a schedule below is switched on.</p>
        <label className="block text-xs font-medium text-[var(--text-secondary)] mt-3 mb-1">Copy (Cc) — they get the same mail as a copy</label>
        <input className={`${inp} w-full`} value={cc} onChange={e => setCc(e.target.value)} placeholder="accounts@company.com" data-testid="mis-cc" />
      </div>

      <div className="grid md:grid-cols-3 gap-3">
        {KINDS.map(([kind, title, hint]) => (
          <div key={kind} className={`${card} ${s[kind].enabled ? 'border-emerald-500/60' : ''}`}>
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" className="accent-[#e94560] h-4 w-4" checked={!!s[kind].enabled} onChange={e => setK(kind, { enabled: e.target.checked })} data-testid={`mis-on-${kind}`} />
              <b className="text-[var(--text-primary)]">{title}</b>
            </label>
            <p className="text-xs text-[var(--text-muted)] mt-1 mb-2">{hint}</p>
            <div className="flex flex-wrap items-center gap-2 text-sm text-[var(--text-secondary)]">
              {kind === 'weekly' && (
                <select className={inp} value={s.weekly.weekday} onChange={e => setK('weekly', { weekday: Number(e.target.value) })}>
                  {DAYS.map((n, i) => <option key={n} value={i}>{n}</option>)}
                </select>
              )}
              {kind === 'monthly' && (
                <span className="inline-flex items-center gap-1">day
                  <input type="number" min={1} max={28} className={`${inp} w-16`} value={s.monthly.day} onChange={e => setK('monthly', { day: Number(e.target.value) })} />
                </span>
              )}
              <span>at</span>
              <input type="time" className={inp} value={s[kind].time} onChange={e => setK(kind, { time: e.target.value })} />
            </div>
            <p className="text-[11px] font-semibold text-[var(--text-secondary)] mt-3 mb-1">Attach these reports (PDF + Excel):</p>
            <div className="flex flex-wrap gap-1.5" data-testid={`mis-reports-${kind}`}>
              {extra.map(r => {
                const on = (s[kind].reports || []).includes(r.key);
                return (
                  <button key={r.key} type="button" onClick={() => toggleReport(kind, r.key)}
                    className={`px-2 py-1 rounded-md border text-[11px] ${on ? 'border-[#e94560] text-[#e94560] bg-[#e94560]/5 font-medium' : 'border-[var(--border-color)] text-[var(--text-muted)]'}`}>
                    {on ? '✓ ' : ''}{r.title}
                  </button>
                );
              })}
            </div>
            <p className="text-[11px] text-[var(--text-muted)] mt-2">A report sent now would cover: <b>{data.next_period?.[kind]}</b></p>
            <button type="button" onClick={() => sendNow(kind)} disabled={!!busy}
              className="mt-2 inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-[var(--border-color)] text-sm text-[var(--text-secondary)] hover:border-[#e94560] disabled:opacity-50">
              <Send className="h-3.5 w-3.5" /> {busy === kind ? 'Sending…' : 'Send one now'}
            </button>
          </div>
        ))}
      </div>

      <p className="text-xs text-[var(--text-muted)]">The Business Summary is always included — in the e-mail itself and as a PDF.</p>

      <button type="button" onClick={() => save(false)} disabled={!!busy} data-testid="mis-schedule-save"
        className="inline-flex items-center gap-1.5 h-10 px-5 rounded-lg bg-[#e94560] text-white font-semibold disabled:opacity-50">
        <CalendarClock className="h-4 w-4" /> {busy === 'save' ? 'Saving…' : 'Save schedule'}
      </button>

      <div className={card}>
        <b className="text-[var(--text-primary)]">Recent sends</b>
        {(data.runs || []).length === 0 && <p className="text-sm text-[var(--text-muted)] mt-1">Nothing has been sent yet.</p>}
        <div className="mt-1 divide-y divide-[var(--border-color)]">
          {(data.runs || []).map((r, i) => (
            <div key={i} className="py-1.5 flex flex-wrap items-center gap-2 text-sm">
              {r.ok ? <CheckCircle2 className="h-4 w-4 text-emerald-600" /> : <XCircle className="h-4 w-4 text-red-500" />}
              <span className="font-medium text-[var(--text-primary)] capitalize">{r.kind}</span>
              <span className="text-[var(--text-muted)]">{String(r.at || '').replace('T', ' ').slice(0, 16)}</span>
              <span className="text-[var(--text-secondary)]">{r.ok ? `to ${(r.recipients || []).join(', ')}${(r.cc || []).length ? ` · cc ${r.cc.join(', ')}` : ''}` : r.error}</span>
              <span className="ml-auto text-[11px] text-[var(--text-muted)]">{r.by === 'schedule' ? 'automatic' : `by ${r.by}`}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
