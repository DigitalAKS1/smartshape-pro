import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import { toast } from 'sonner';
import { AlertTriangle, Camera, Copy, LifeBuoy, Link2, MessageCircle, PackageCheck, Plus, RefreshCw, Search, Settings2, ShieldCheck, Truck, Wrench, X } from 'lucide-react';
import AdminLayout from '../../components/layouts/AdminLayout';
import SchoolPicker from '../../components/crm/SchoolPicker';
import { dies as diesApi, schools as schoolsApi, service } from '../../lib/api';

const inp = 'h-9 px-2 rounded-lg text-sm bg-[var(--bg-primary)] border border-[var(--border-color)] text-[var(--text-primary)] w-full';
const lbl = 'block text-xs text-[var(--text-muted)] mb-1';
const card = 'rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)]';
const nice = (s) => String(s || '').replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
const STATUS_TINT = {
  open: 'bg-blue-500/15 text-blue-600', in_progress: 'bg-cyan-500/15 text-cyan-700', awaiting_customer: 'bg-amber-500/15 text-amber-700',
  awaiting_return: 'bg-orange-500/15 text-orange-700', in_repair: 'bg-purple-500/15 text-purple-700',
  resolved: 'bg-emerald-500/15 text-emerald-700', closed: 'bg-slate-500/15 text-slate-600', rejected: 'bg-red-500/15 text-red-600',
};
const PRIO_TINT = { high: 'text-red-600', medium: 'text-amber-600', low: 'text-slate-500' };
const WARRANTY = { in: ['In warranty', 'text-emerald-600'], out: ['Out of warranty', 'text-red-600'], none: ['No warranty', 'text-slate-500'], unknown: ['Warranty unknown', 'text-amber-600'] };
const VIEWS = [['open', 'Open'], ['overdue', 'Overdue'], ['returns', 'Returns pending'], ['all', 'All']];
const copy = (text) => navigator.clipboard?.writeText(text).then(() => toast.success('Link copied'), () => toast.error('Could not copy'));
const waLink = (text, phone) => {
  const d = String(phone || '').replace(/\D/g, '');
  const to = d.length === 10 ? `91${d}` : d.length >= 11 ? d.replace(/^0/, '91') : '';
  return `https://wa.me/${to}?text=${encodeURIComponent(text)}`;
};

/** Staff: the customer complaint link — general, or made for one school (school already filled in). */
function ShareLink({ onClose }) {
  const [links, setLinks] = useState(null);
  const [sid, setSid] = useState('');
  useEffect(() => { service.links(sid).then(r => setLinks(r.data)).catch(e => toast.error(e?.response?.data?.detail || 'Could not make the link')); }, [sid]);
  const url = links?.school || links?.general || '';
  const msg = `Facing a problem with your SmartShape machine, die or product? Register it here and get a complaint number: ${url}`;
  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-start justify-center p-4" onMouseDown={e => e.target === e.currentTarget && onClose()}>
      <div className={`${card} w-full max-w-lg p-4 space-y-3 mt-16`} data-testid="service-share">
        <div className="flex items-center gap-2"><Link2 className="h-5 w-5 text-[#e94560]" /><h2 className="font-semibold text-[var(--text-primary)] mr-auto">Complaint link for customers</h2>
          <button type="button" onClick={onClose} className="text-[var(--text-muted)]"><X className="h-5 w-5" /></button></div>
        <p className="text-xs text-[var(--text-muted)]">Customers open it on their phone — no login. They get a complaint number and a link to follow it; you see it here at once.</p>
        <div><span className={lbl}>Make it for one school (optional — the school is then filled in for them)</span><SchoolPicker value={sid} onChange={(id) => setSid(id)} inputCls={inp} /></div>
        <div className="flex gap-2"><input className={inp} readOnly value={url} onFocus={e => e.target.select()} data-testid="service-share-url" />
          <button type="button" onClick={() => copy(url)} className="h-9 px-3 rounded-lg border border-[var(--border-color)] text-[var(--text-secondary)]"><Copy className="h-4 w-4" /></button></div>
        <a href={waLink(msg)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 h-9 px-4 rounded-lg bg-emerald-600 text-white text-sm font-semibold"><MessageCircle className="h-4 w-4" /> Send on WhatsApp</a>
      </div>
    </div>
  );
}

function NewTicket({ meta, products, schoolId, onClose, onSaved }) {
  const [f, setF] = useState({ school_id: schoolId || '', channel: 'phone', item_type: 'die', qty: 1, priority: 'medium', category: meta.categories[0], return_required: false });
  const [orders, setOrders] = useState([]);
  const [busy, setBusy] = useState(false);
  const [pq, setPq] = useState('');
  const [known, setKnown] = useState([]);   // so the picker shows the school we came from
  const set = (k, v) => setF(x => ({ ...x, [k]: v }));
  useEffect(() => { if (schoolId) schoolsApi.getProfile(schoolId).then(r => { const s = r.data?.school; if (s) setKnown([s]); }).catch(() => {}); }, [schoolId]);
  useEffect(() => {
    if (!f.school_id) { setOrders([]); return; }
    service.schoolOrders(f.school_id).then(r => setOrders(r.data || [])).catch(() => setOrders([]));
  }, [f.school_id]);
  const list = useMemo(() => {
    const n = pq.trim().toLowerCase();
    const want = f.item_type === 'machine' ? /machine/i : null;
    return products.filter(p => (!want || want.test(`${p.product_type || ''} ${p.type || ''} ${p.name || ''}`) || f.item_type !== 'machine'))
      .filter(p => !n || `${p.code} ${p.name}`.toLowerCase().includes(n)).slice(0, 60);
  }, [products, pq, f.item_type]);
  const save = async () => {
    setBusy(true);
    try { const r = await service.create(f); toast.success(`Complaint ${r.data.ticket_no} registered`); onSaved(r.data); }
    catch (e) { toast.error(e?.response?.data?.detail || 'Could not save'); }
    finally { setBusy(false); }
  };
  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-start justify-center overflow-y-auto p-4" onMouseDown={e => e.target === e.currentTarget && onClose()}>
      <div className={`${card} w-full max-w-2xl p-4 space-y-3 my-6`} data-testid="service-new">
        <div className="flex items-center gap-2"><LifeBuoy className="h-5 w-5 text-[#e94560]" /><h2 className="text-lg font-semibold text-[var(--text-primary)] mr-auto">Register a complaint</h2>
          <button type="button" onClick={onClose} className="text-[var(--text-muted)]"><X className="h-5 w-5" /></button></div>
        <div><span className={lbl}>School / customer *</span><SchoolPicker value={f.school_id} onChange={(id) => set('school_id', id)} schoolsList={known} inputCls={inp} /></div>
        <div className="grid sm:grid-cols-2 gap-2">
          <div><span className={lbl}>Who complained</span><input className={inp} value={f.contact_name || ''} onChange={e => set('contact_name', e.target.value)} placeholder="Name" /></div>
          <div><span className={lbl}>Their mobile</span><input className={inp} type="tel" value={f.contact_phone || ''} onChange={e => set('contact_phone', e.target.value)} /></div>
          <div><span className={lbl}>Their e-mail (optional)</span><input className={inp} type="email" value={f.contact_email || ''} onChange={e => set('contact_email', e.target.value)} /></div>
          <div><span className={lbl}>Came by</span><select className={inp} value={f.channel} onChange={e => set('channel', e.target.value)}>{meta.channels.map(c => <option key={c} value={c}>{nice(c)}</option>)}</select></div>
        </div>
        <div><span className={lbl}>Which order? (decides the warranty)</span>
          <select className={inp} value={f.order_id || ''} onChange={e => set('order_id', e.target.value)} disabled={!f.school_id}>
            <option value="">{f.school_id ? (orders.length ? '— not linked —' : 'No orders for this school') : 'Pick the school first'}</option>
            {orders.map(o => <option key={o.order_id} value={o.order_id}>{o.order_number} · {o.date}{o.dispatched ? ` · dispatched ${o.dispatched}` : ''} · {o.package_name || ''}</option>)}
          </select></div>
        <div className="grid sm:grid-cols-3 gap-2">
          <div><span className={lbl}>Item type</span><select className={inp} value={f.item_type} onChange={e => set('item_type', e.target.value)}>{meta.item_types.map(c => <option key={c} value={c}>{nice(c)}</option>)}</select></div>
          <div><span className={lbl}>Serial no. (machines)</span><input className={inp} value={f.serial_no || ''} onChange={e => set('serial_no', e.target.value)} /></div>
          <div><span className={lbl}>Quantity</span><input className={inp} type="number" min={1} value={f.qty} onChange={e => set('qty', Number(e.target.value) || 1)} /></div>
        </div>
        <div><span className={lbl}>Item from Product Master (search code or name)</span>
          <div className="flex gap-2"><input className={inp} value={pq} onChange={e => setPq(e.target.value)} placeholder="e.g. SS-101 or Rose" />
            <select className={inp} value={f.die_id || ''} onChange={e => set('die_id', e.target.value)} data-testid="service-item">
              <option value="">— pick —</option>{list.map(p => <option key={p.die_id} value={p.die_id}>{p.code} · {p.name}</option>)}
            </select></div>
          {!f.die_id && <input className={`${inp} mt-2`} value={f.item_name || ''} onChange={e => set('item_name', e.target.value)} placeholder="…or type the item name if it is not in the list" />}
        </div>
        <div className="grid sm:grid-cols-2 gap-2">
          <div><span className={lbl}>Problem type</span><select className={inp} value={f.category} onChange={e => set('category', e.target.value)}>{meta.categories.map(c => <option key={c}>{c}</option>)}</select></div>
          <div><span className={lbl}>Priority (reply within)</span><select className={inp} value={f.priority} onChange={e => set('priority', e.target.value)}>
            {meta.priorities.map(p => <option key={p} value={p}>{nice(p)} — {meta.sla_hours[p] >= 72 ? `${meta.sla_hours[p] / 24} days` : `${meta.sla_hours[p]} hours`}</option>)}</select></div>
        </div>
        <div><span className={lbl}>What is wrong? *</span><textarea className={`${inp} h-24 py-2`} value={f.description || ''} onChange={e => set('description', e.target.value)} placeholder="Exactly what the customer said, and what you saw" /></div>
        <div className="grid sm:grid-cols-2 gap-2 items-end">
          <label className="inline-flex items-center gap-2 text-sm text-[var(--text-primary)] cursor-pointer"><input type="checkbox" className="accent-[#e94560] h-4 w-4" checked={f.return_required} onChange={e => set('return_required', e.target.checked)} /> The item must come back to us (return)</label>
          <div><span className={lbl}>Assign to</span><select className={inp} value={f.assigned_to || ''} onChange={e => set('assigned_to', e.target.value)}><option value="">— later —</option>{meta.staff.map(s => <option key={s.email} value={s.email}>{s.name}</option>)}</select></div>
        </div>
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="h-9 px-3 rounded-lg border border-[var(--border-color)] text-sm text-[var(--text-secondary)]">Cancel</button>
          <button type="button" onClick={save} disabled={busy} className="h-9 px-4 rounded-lg bg-[#e94560] text-white text-sm font-semibold disabled:opacity-50" data-testid="service-save">{busy ? 'Saving…' : 'Register complaint'}</button>
        </div>
      </div>
    </div>
  );
}

function TicketPanel({ id, meta, products, onClose, onChanged }) {
  const [t, setT] = useState(null);
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const [x, setX] = useState({});
  const load = useCallback(() => service.get(id).then(r => setT(r.data)).catch(() => toast.error('Could not open')), [id]);
  useEffect(() => { load(); }, [load]);
  if (!t) return null;
  const run = async (action, extra = {}) => {
    setBusy(action);
    try { const r = await service.act(id, { action, note, ...extra }); setT(r.data); setNote(''); setX({}); onChanged(); toast.success('Saved'); }
    catch (e) {
      const d = e?.response?.data?.detail || 'Could not save';
      if (e?.response?.status === 409 && action === 'resolve' && window.confirm(`${d}\n\nClose it anyway?`)) return run(action, { ...extra, force: true });
      toast.error(d);
    } finally { setBusy(''); }
  };
  const ret = t.return || {}, rep = t.replacement || {}, w = WARRANTY[(t.warranty || {}).status] || WARRANTY.unknown;
  const closed = ['resolved', 'closed', 'rejected'].includes(t.status);
  const btn = 'h-8 px-3 rounded-lg text-sm font-medium border border-[var(--border-color)] text-[var(--text-secondary)] hover:border-[#e94560] disabled:opacity-40';
  const can = meta.can_write;
  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex justify-end" onMouseDown={e => e.target === e.currentTarget && onClose()}>
      <div className="h-full w-full max-w-2xl bg-[var(--bg-card)] border-l border-[var(--border-color)] overflow-y-auto p-4 space-y-3" data-testid="service-panel">
        <div className="flex items-start gap-2">
          <div className="mr-auto">
            <div className="text-xs text-[var(--text-muted)]">{t.ticket_no} · {nice(t.channel)} · {String(t.created_at).slice(0, 10)}</div>
            <h2 className="text-lg font-semibold text-[var(--text-primary)] leading-tight">{t.category} — {t.item_code || ''} {t.item_name || nice(t.item_type)}</h2>
            <div className="text-sm text-[var(--text-secondary)]">{t.school_id ? <Link to={`/school-profile/${t.school_id}`} className="underline">{t.school_name}</Link> : t.school_name}{t.contact_name ? ` · ${t.contact_name}` : ''}{t.contact_phone ? ` · ${t.contact_phone}` : ''}</div>
          </div>
          <button type="button" onClick={onClose} className="text-[var(--text-muted)]"><X className="h-5 w-5" /></button>
        </div>
        <div className="flex flex-wrap gap-2 text-xs">
          <span className={`px-2 py-1 rounded-full font-semibold ${STATUS_TINT[t.status] || ''}`}>{nice(t.status)}</span>
          <span className={`px-2 py-1 rounded-full border border-[var(--border-color)] font-semibold ${PRIO_TINT[t.priority]}`}>{nice(t.priority)} priority</span>
          <span className={`px-2 py-1 rounded-full border border-[var(--border-color)] font-semibold ${w[1]}`} title={(t.warranty || {}).note}><ShieldCheck className="h-3 w-3 inline -mt-0.5" /> {w[0]}{(t.warranty || {}).until ? ` (till ${t.warranty.until})` : ''}</span>
          {t.overdue && <span className="px-2 py-1 rounded-full bg-red-500/15 text-red-600 font-semibold"><AlertTriangle className="h-3 w-3 inline -mt-0.5" /> Reply overdue</span>}
          {t.order_number && <span className="px-2 py-1 rounded-full border border-[var(--border-color)] text-[var(--text-secondary)]">Order {t.order_number}</span>}
          {t.serial_no && <span className="px-2 py-1 rounded-full border border-[var(--border-color)] text-[var(--text-secondary)]">S/N {t.serial_no}</span>}
          <span className="px-2 py-1 text-[var(--text-muted)]">Qty {t.qty} · {t.assigned_name ? `with ${t.assigned_name}` : 'not assigned'}</span>
        </div>
        <p className="text-sm text-[var(--text-primary)] whitespace-pre-line rounded-lg bg-[var(--bg-primary)] p-3">{t.description}</p>
        {/* Photos */}
        <div className="flex flex-wrap gap-2 items-center">
          {(t.photos || []).map((p, i) => (
            <a key={i} href={p.url} target="_blank" rel="noreferrer" title={`by ${p.by} · ${String(p.at).slice(0, 10)}`} className="h-20 w-20 rounded-lg overflow-hidden border border-[var(--border-color)] block">
              <img src={p.url} alt="" className="h-full w-full object-cover" loading="lazy" />
            </a>
          ))}
          {can && (t.photos || []).length < 12 && (
            <label className="h-20 w-20 rounded-lg border-2 border-dashed border-[var(--border-color)] text-[var(--text-muted)] flex flex-col items-center justify-center text-[11px] cursor-pointer hover:border-[#e94560]">
              <Camera className="h-5 w-5" /> {busy === 'photo' ? 'Uploading…' : 'Add photo'}
              <input type="file" accept="image/*" multiple className="hidden" onChange={async e => {
                const files = e.target.files; if (!files?.length) return; setBusy('photo');
                try { const r = await service.addPhotos(id, files); setT(r.data); onChanged(); toast.success('Photo added'); }
                catch (er) { toast.error(er?.response?.data?.detail || 'Could not upload'); }
                finally { setBusy(''); e.target.value = ''; }
              }} />
            </label>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-[var(--text-muted)]">Customer can follow it here:</span>
          <button type="button" className="underline text-[#e94560]" onClick={() => service.statusLink(id).then(r => copy(r.data.url))}>Copy status link</button>
          <button type="button" className="underline text-emerald-600" onClick={() => service.statusLink(id).then(r => window.open(waLink(`Your complaint ${t.ticket_no} is registered. Follow it here: ${r.data.url}`, r.data.phone), '_blank'))}>Send on WhatsApp</button>
          {t.source === 'public_link' && <span className="ml-auto px-2 py-0.5 rounded-full bg-blue-500/10 text-blue-600">Sent by the customer{t.school_id ? '' : ' — school not matched, check the name'}</span>}
        </div>

        {can && (
          <div className="space-y-3">
            <textarea className={`${inp} h-16 py-2`} placeholder="Note for this step (what was said / done)…" value={note} onChange={e => setNote(e.target.value)} />
            {!closed && (
              <div className="flex flex-wrap gap-2 items-center">
                <select className={`${inp} !w-44`} value={x.assigned_to || ''} onChange={e => setX({ ...x, assigned_to: e.target.value })}><option value="">Assign to…</option>{meta.staff.map(s => <option key={s.email} value={s.email}>{s.name}</option>)}</select>
                <button type="button" className={btn} disabled={!x.assigned_to || !!busy} onClick={() => run('assign', { assigned_to: x.assigned_to })}>Assign</button>
                <button type="button" className={btn} disabled={!!busy} onClick={() => run('status', { status: 'awaiting_customer' })}>Waiting for customer</button>
                <button type="button" className={btn} disabled={!!busy || !note} onClick={() => run('note')}>Add note</button>
              </div>
            )}

            {/* Returned item */}
            <div className="rounded-lg border border-[var(--border-color)] p-3 space-y-2">
              <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]"><Truck className="h-4 w-4 text-[#e94560]" /> Returned item
                <span className="ml-auto text-xs font-normal text-[var(--text-muted)]">{ret.required ? nice(ret.status) : 'Not asked back'}{ret.condition ? ` · ${ret.condition}` : ''}{ret.stock_action ? ` · ${nice(ret.stock_action)}` : ''}</span></div>
              {!closed && ret.status !== 'inspected' && (
                <div className="flex flex-wrap gap-2 items-center">
                  <input className={`${inp} !w-32`} placeholder="Courier" value={x.courier || ''} onChange={e => setX({ ...x, courier: e.target.value })} />
                  <input className={`${inp} !w-36`} placeholder="Tracking no." value={x.tracking || ''} onChange={e => setX({ ...x, tracking: e.target.value })} />
                  {!ret.required && <button type="button" className={btn} disabled={!!busy} onClick={() => run('return', { return_status: 'awaiting', courier: x.courier, tracking: x.tracking })}>Ask for it back</button>}
                  {ret.required && ret.status === 'awaiting' && <button type="button" className={btn} disabled={!!busy} onClick={() => run('return', { return_status: 'in_transit', courier: x.courier, tracking: x.tracking })}>Customer sent it</button>}
                  <button type="button" className={btn} disabled={!!busy} onClick={() => run('return', { return_status: 'received', courier: x.courier, tracking: x.tracking })}>Received at our end</button>
                </div>
              )}
              {ret.status === 'received' && (
                <div className="flex flex-wrap gap-2 items-center text-sm">
                  <span className="text-[var(--text-secondary)]">Inspection:</span>
                  <button type="button" className={btn} disabled={!!busy} onClick={() => run('inspect', { condition: 'good' })} title="Put back in saleable stock">Good → back to stock</button>
                  <button type="button" className={btn} disabled={!!busy} onClick={() => run('inspect', { condition: 'defective' })} title="Hold in the repair bin, not saleable">Defective → repair bin</button>
                  <button type="button" className={btn} disabled={!!busy} onClick={() => run('inspect', { condition: 'scrap' })}>Scrap</button>
                </div>
              )}
              {ret.stock_action === 'repair_bin' && (
                <div className="flex flex-wrap gap-2">
                  <button type="button" className={btn} disabled={!!busy} onClick={() => run('restock_repaired')}><Wrench className="h-3.5 w-3.5 inline" /> Repaired → back to stock</button>
                  <button type="button" className={btn} disabled={!!busy} onClick={() => run('scrap')}>Could not repair → scrap</button>
                </div>
              )}
            </div>

            {/* Replacement */}
            <div className="rounded-lg border border-[var(--border-color)] p-3 space-y-2">
              <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]"><PackageCheck className="h-4 w-4 text-[#e94560]" /> Replacement
                <span className="ml-auto text-xs font-normal text-[var(--text-muted)]">{rep.sent ? `Sent ${String(rep.sent_at).slice(0, 10)} · ${rep.qty} pc${rep.courier ? ` · ${rep.courier}` : ''}${rep.tracking ? ` ${rep.tracking}` : ''}` : 'Not sent'}</span></div>
              {!rep.sent && !closed && (
                <div className="flex flex-wrap gap-2 items-center">
                  <select className={`${inp} !w-52`} value={x.rep_die || t.die_id || ''} onChange={e => setX({ ...x, rep_die: e.target.value })}>
                    <option value="">No stock item (service only)</option>{products.slice(0, 400).map(p => <option key={p.die_id} value={p.die_id}>{p.code} · {p.name} ({p.stock_qty ?? 0})</option>)}</select>
                  <input className={`${inp} !w-16`} type="number" min={1} value={x.rep_qty || t.qty} onChange={e => setX({ ...x, rep_qty: Number(e.target.value) || 1 })} />
                  <button type="button" className={btn} disabled={!!busy} onClick={() => run('replacement', { die_id: x.rep_die ?? t.die_id, qty: x.rep_qty || t.qty, courier: x.courier, tracking: x.tracking })}>Send replacement (takes stock)</button>
                </div>
              )}
            </div>

            {/* Close out */}
            {!closed ? (
              <div className="flex flex-wrap gap-2 items-center">
                <select className={`${inp} !w-56`} value={x.resolution || ''} onChange={e => setX({ ...x, resolution: e.target.value })}><option value="">How was it resolved?</option>{meta.resolutions.map(r => <option key={r} value={r}>{nice(r)}</option>)}</select>
                <button type="button" className="h-8 px-3 rounded-lg bg-emerald-600 text-white text-sm font-semibold disabled:opacity-40" disabled={!x.resolution || !note || !!busy} onClick={() => run('resolve', { resolution: x.resolution })} data-testid="service-resolve">Resolve</button>
                <button type="button" className={btn} disabled={!note || !!busy} onClick={() => run('reject')} title="e.g. out of warranty / misuse">Reject</button>
                <span className="text-[11px] text-[var(--text-muted)]">Write the note first — what was done.</span>
              </div>
            ) : (
              <div className="flex flex-wrap gap-2">
                {t.status !== 'closed' && <button type="button" className="h-8 px-3 rounded-lg bg-[#e94560] text-white text-sm font-semibold" disabled={!!busy} onClick={() => run('close')}>Customer confirmed — close</button>}
                <button type="button" className={btn} disabled={!!busy} onClick={() => run('reopen')}>Reopen</button>
              </div>
            )}
          </div>
        )}

        <div>
          <div className="text-sm font-semibold text-[var(--text-primary)] mb-1">History</div>
          <div className="space-y-2">
            {[...(t.timeline || [])].reverse().map((e, i) => (
              <div key={i} className="text-sm border-l-2 border-[#e94560]/40 pl-3">
                <div className="text-[var(--text-primary)] font-medium">{e.action}</div>
                {e.note && <div className="text-[var(--text-secondary)] whitespace-pre-line">{e.note}</div>}
                <div className="text-[11px] text-[var(--text-muted)]">{e.by_name} · {String(e.at).replace('T', ' ').slice(0, 16)}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

/** Admin: how long each kind of item is under warranty (from the dispatch date). */
function WarrantySettings({ meta, onSaved }) {
  const [open, setOpen] = useState(false);
  const [wm, setWm] = useState(meta.settings.warranty_months);
  const [notify, setNotify] = useState(meta.settings.notify_customer !== false);
  const [busy, setBusy] = useState(false);
  if (!open) {
    return <button type="button" onClick={() => setOpen(true)} className="inline-flex items-center gap-1 text-xs text-[var(--text-muted)] hover:text-[#e94560]"><Settings2 className="h-3.5 w-3.5" /> Warranty &amp; customer updates</button>;
  }
  const save = async () => {
    setBusy(true);
    try { const r = await service.saveSettings({ warranty_months: wm, notify_customer: notify }); onSaved(r.data); toast.success('Settings saved'); setOpen(false); }
    catch (e) { toast.error(e?.response?.data?.detail || 'Could not save'); }
    finally { setBusy(false); }
  };
  return (
    <div className={`${card} p-3 flex flex-wrap items-end gap-3`} data-testid="warranty-settings">
      <div className="w-full text-sm font-semibold text-[var(--text-primary)]">Warranty, in months from the dispatch date</div>
      {[['machine', 'Machine'], ['die', 'Die'], ['product', 'Other products'], ['other', 'Something else']].map(([k, l]) => (
        <div key={k}><span className={lbl}>{l}</span><input type="number" min={0} max={120} className={`${inp} !w-24`} value={wm[k] ?? 0} onChange={e => setWm({ ...wm, [k]: Number(e.target.value) })} /></div>
      ))}
      <button type="button" onClick={save} disabled={busy} className="h-9 px-4 rounded-lg bg-[#e94560] text-white text-sm font-semibold disabled:opacity-50">{busy ? 'Saving…' : 'Save'}</button>
      <button type="button" onClick={() => setOpen(false)} className="h-9 px-3 rounded-lg border border-[var(--border-color)] text-sm text-[var(--text-secondary)]">Cancel</button>
      <span className="w-full text-[11px] text-[var(--text-muted)]">0 = no warranty. Complaints already registered keep the warranty they were checked against.</span>
      <label className="w-full inline-flex items-center gap-2 text-sm text-[var(--text-primary)] cursor-pointer">
        <input type="checkbox" className="accent-[#e94560] h-4 w-4" checked={notify} onChange={e => setNotify(e.target.checked)} />
        Tell the customer automatically (WhatsApp + e-mail) when the complaint is registered, the item is asked back, a replacement is sent and it is resolved
      </label>
    </div>
  );
}

export default function ServiceDesk() {
  const [params, setParams] = useSearchParams();
  const [meta, setMeta] = useState(null);
  const [rows, setRows] = useState([]);
  const [sum, setSum] = useState(null);
  const [view, setView] = useState('open');
  const [q, setQ] = useState('');
  const [products, setProducts] = useState([]);
  const [openId, setOpenId] = useState(params.get('ticket') || '');
  const [creating, setCreating] = useState(!!params.get('new'));
  const [sharing, setSharing] = useState(false);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    service.meta().then(r => setMeta(r.data)).catch(e => toast.error(e?.response?.data?.detail || 'No access to the service desk'));
    diesApi.getAll().then(r => setProducts(r.data || [])).catch(() => {});
  }, []);
  const load = useCallback(() => {
    setLoading(true);
    Promise.all([service.list({ view: view === 'all' ? '' : view, q }), service.summary()])
      .then(([a, b]) => { setRows(a.data || []); setSum(b.data); })
      .catch(() => {}).finally(() => setLoading(false));
  }, [view, q]);
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t); }, [load]);

  if (!meta) return <AdminLayout><div className="p-10 text-center text-[var(--text-muted)]">Loading…</div></AdminLayout>;
  const tiles = sum ? [['Open', sum.open, ''], ['Reply overdue', sum.overdue, sum.overdue ? 'text-red-600' : ''], ['Awaiting return', sum.awaiting_return, ''],
    ['In repair bin', sum.in_repair_bin, ''], ['Closed this month', sum.closed_this_month, 'text-emerald-600'], ['Avg days to close', sum.avg_days_to_close, '']] : [];

  return (
    <AdminLayout>
      <div className="space-y-3" data-testid="service-desk">
        <div className="flex flex-wrap items-center gap-2">
          <LifeBuoy className="h-6 w-6 text-[#e94560]" />
          <div className="mr-auto">
            <h1 className="text-xl font-semibold text-[var(--text-primary)] leading-tight">Complaints &amp; Returns</h1>
            <p className="text-xs text-[var(--text-muted)]">Machine, die and product complaints — warranty, reply time, item coming back, repair, replacement and closing, in one place.</p>
          </div>
          <button type="button" onClick={load} className="h-9 px-3 rounded-lg border border-[var(--border-color)] text-[var(--text-secondary)]"><RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} /></button>
          <button type="button" onClick={() => setSharing(true)} className="inline-flex items-center gap-1.5 h-9 px-3 rounded-lg border border-[var(--border-color)] text-sm text-[var(--text-secondary)] hover:border-[#e94560]" data-testid="service-share-btn"><Link2 className="h-4 w-4" /> Customer link</button>
          {meta.can_write && <button type="button" onClick={() => setCreating(true)} className="inline-flex items-center gap-1.5 h-9 px-4 rounded-lg bg-[#e94560] text-white text-sm font-semibold" data-testid="service-new-btn"><Plus className="h-4 w-4" /> New complaint</button>}
        </div>

        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2">
          {tiles.map(([l, v, c]) => (
            <div key={l} className={`${card} px-3 py-2.5`}><div className="text-[11px] text-[var(--text-muted)]">{l}</div><div className={`text-xl font-bold text-[var(--text-primary)] ${c}`}>{v}</div></div>
          ))}
        </div>

        <div className={`${card} p-2 flex flex-wrap items-center gap-2`}>
          {VIEWS.map(([id, l]) => (
            <button key={id} type="button" onClick={() => setView(id)} className={`h-8 px-3 rounded-full text-sm border ${view === id ? 'bg-[#e94560] text-white border-[#e94560] font-semibold' : 'border-[var(--border-color)] text-[var(--text-secondary)]'}`}>{l}</button>
          ))}
          <div className="relative ml-auto w-full sm:w-72">
            <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
            <input className={`${inp} pl-7`} placeholder="Ticket, school, item, serial no., phone…" value={q} onChange={e => setQ(e.target.value)} />
          </div>
        </div>

        <div className={`${card} overflow-auto`}>
          <table className="w-full text-sm">
            <thead><tr className="text-left text-xs uppercase text-[var(--text-muted)] border-b border-[var(--border-color)]">
              {['Ticket', 'School', 'Item', 'Problem', 'Priority', 'Warranty', 'Status', 'Return', 'Age', 'With'].map(h => <th key={h} className="px-3 py-2 whitespace-nowrap">{h}</th>)}
            </tr></thead>
            <tbody>
              {rows.map(t => {
                const w = WARRANTY[(t.warranty || {}).status] || WARRANTY.unknown;
                const ret = t.return || {};
                return (
                  <tr key={t.ticket_id} onClick={() => setOpenId(t.ticket_id)} className={`border-b border-[var(--border-color)] cursor-pointer hover:bg-[var(--bg-hover)] ${t.overdue ? 'bg-red-500/5' : ''}`} data-testid={`service-row-${t.ticket_no}`}>
                    <td className="px-3 py-2 font-mono text-xs whitespace-nowrap text-[#e94560]">{t.ticket_no}</td>
                    <td className="px-3 py-2 text-[var(--text-primary)]">{t.school_name}<div className="text-[11px] text-[var(--text-muted)]">{t.contact_name}</div></td>
                    <td className="px-3 py-2 text-[var(--text-primary)]">{t.item_code || nice(t.item_type)}<div className="text-[11px] text-[var(--text-muted)]">{t.item_name}{t.serial_no ? ` · ${t.serial_no}` : ''}</div></td>
                    <td className="px-3 py-2 text-[var(--text-secondary)]">{t.category}</td>
                    <td className={`px-3 py-2 font-semibold ${PRIO_TINT[t.priority]}`}>{nice(t.priority)}</td>
                    <td className={`px-3 py-2 text-xs font-medium ${w[1]}`}>{w[0]}</td>
                    <td className="px-3 py-2"><span className={`px-2 py-0.5 rounded-full text-xs font-semibold whitespace-nowrap ${STATUS_TINT[t.status] || ''}`}>{nice(t.status)}</span>{t.overdue && <div className="text-[11px] text-red-600 font-semibold">overdue</div>}</td>
                    <td className="px-3 py-2 text-xs text-[var(--text-secondary)]">{ret.required ? nice(ret.stock_action || ret.status) : '—'}</td>
                    <td className="px-3 py-2 text-xs text-[var(--text-secondary)] whitespace-nowrap">{t.age_days} d</td>
                    <td className="px-3 py-2 text-xs text-[var(--text-secondary)]">{t.assigned_name || '—'}</td>
                  </tr>
                );
              })}
              {rows.length === 0 && <tr><td colSpan={10} className="px-3 py-10 text-center text-[var(--text-muted)]">{loading ? 'Loading…' : 'Nothing here.'}</td></tr>}
            </tbody>
          </table>
        </div>
        {meta.is_admin && <WarrantySettings meta={meta} onSaved={(s) => setMeta(m => ({ ...m, settings: s }))} />}
        {meta.is_admin && (
          <p className="text-[11px] text-[var(--text-muted)]">
            Warranty: machine {meta.settings.warranty_months.machine} months, die {meta.settings.warranty_months.die}, other products {meta.settings.warranty_months.product} — counted from the order's dispatch date.
            Reply time: high 24 h, medium 3 days, low 7 days. Goods we lend out for demos are tracked in Procurement → Challans.
          </p>
        )}
      </div>

      {creating && <NewTicket meta={meta} products={products} schoolId={params.get('school_id') || ''}
        onClose={() => { setCreating(false); setParams({}); }} onSaved={(t) => { setCreating(false); setParams({}); load(); setOpenId(t.ticket_id); }} />}
      {sharing && <ShareLink onClose={() => setSharing(false)} />}
      {openId && <TicketPanel id={openId} meta={meta} products={products} onClose={() => setOpenId('')} onChanged={load} />}
    </AdminLayout>
  );
}
