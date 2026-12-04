import React, { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { Camera, CheckCircle2, Copy, LifeBuoy, Package, Phone, X } from 'lucide-react';
import { servicePublic } from '../lib/api';

const inp = 'w-full h-11 px-3 rounded-lg border border-slate-300 bg-white text-slate-900 text-[15px] focus:outline-none focus:ring-2 focus:ring-[#e94560]/40 focus:border-[#e94560]';
const lbl = 'block text-sm font-medium text-slate-700 mb-1';
const ITEM_LABEL = { machine: 'Machine', die: 'Die', product: 'Other product', other: 'Something else' };

function Shell({ company, children }) {
  return (
    <div className="min-h-screen bg-slate-50 py-6 px-4">
      <div className="max-w-xl mx-auto">
        <div className="flex items-center gap-2 mb-4">
          <div className="h-9 w-9 rounded-xl bg-[#e94560] text-white flex items-center justify-center"><LifeBuoy className="h-5 w-5" /></div>
          <div className="text-slate-900 font-semibold leading-tight">{company?.name || 'Customer Support'}<div className="text-xs font-normal text-slate-500">Machine, die &amp; product support</div></div>
        </div>
        {children}
        {(company?.phone || company?.email) && (
          <p className="text-center text-xs text-slate-500 mt-6"><Phone className="h-3 w-3 inline -mt-0.5" /> Urgent? Call {company.phone}{company.phone && company.email ? ' · ' : ''}{company.email}</p>
        )}
      </div>
    </div>
  );
}

/** Public complaint form — no login. /complaint, or /complaint/<school token> with the school filled in. */
export function ComplaintForm() {
  const { token } = useParams();
  const [meta, setMeta] = useState(null);
  const [f, setF] = useState({ item_type: 'machine', qty: 1, category: '' });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [done, setDone] = useState(null);
  const [photos, setPhotos] = useState([]);
  const [photoNote, setPhotoNote] = useState('');
  const set = (k, v) => setF(x => ({ ...x, [k]: v }));
  const addPhotos = (list) => setPhotos(p => [...p, ...[...list].filter(x => /^image\//.test(x.type))].slice(0, 5));

  useEffect(() => {
    servicePublic.form(token || '').then(r => { setMeta(r.data); setF(x => ({ ...x, category: r.data.categories[0] })); })
      .catch(() => setErr('This link is not working. Please call us.'));
  }, [token]);

  const submit = async (e) => {
    e.preventDefault();
    setErr(''); setBusy(true);
    try {
      const r = await servicePublic.submit({ ...f, s: token || '' });
      if (photos.length && r.data.track) {
        try { await servicePublic.addPhotos(r.data.track, photos); }
        catch (pe) { setPhotoNote(pe?.response?.data?.detail || 'Your complaint is registered, but the photos did not upload — please WhatsApp them to us.'); }
      }
      setDone(r.data); window.scrollTo({ top: 0 });
    }
    catch (e2) { setErr(e2?.response?.data?.detail || 'Could not send. Please try again or call us.'); }
    finally { setBusy(false); }
  };

  if (!meta) return <Shell><div className="text-center text-slate-500 py-16">{err || 'Loading…'}</div></Shell>;
  if (done) {
    return (
      <Shell company={meta.company}>
        <div className="rounded-2xl bg-white border border-slate-200 p-6 text-center space-y-3" data-testid="complaint-done">
          <CheckCircle2 className="h-12 w-12 text-emerald-500 mx-auto" />
          <h1 className="text-xl font-semibold text-slate-900">Complaint registered</h1>
          <p className="text-slate-600">Your complaint number is</p>
          <div className="text-2xl font-bold tracking-wide text-[#e94560]">{done.ticket_no}</div>
          {photoNote && <p className="text-sm text-amber-700">{photoNote}</p>}
          <p className="text-sm text-slate-600">Our team will call you soon. Keep this link to see what is happening with your complaint:</p>
          <a href={done.track_url} className="block text-[#e94560] underline break-all text-sm">{done.track_url}</a>
          <button type="button" onClick={() => navigator.clipboard?.writeText(done.track_url)} className="inline-flex items-center gap-1.5 h-10 px-4 rounded-lg border border-slate-300 text-slate-700 text-sm"><Copy className="h-4 w-4" /> Copy link</button>
        </div>
      </Shell>
    );
  }
  return (
    <Shell company={meta.company}>
      <form onSubmit={submit} className="rounded-2xl bg-white border border-slate-200 p-5 space-y-4" data-testid="complaint-form">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Report a problem</h1>
          <p className="text-sm text-slate-500">Tell us what is wrong with your machine, die or product. You will get a complaint number and a link to follow it.</p>
        </div>
        <input type="text" name="website" tabIndex={-1} autoComplete="off" className="hidden" value={f.website || ''} onChange={e => set('website', e.target.value)} />
        {meta.school_locked ? (
          <div className="rounded-lg bg-slate-50 border border-slate-200 px-3 py-2 text-slate-800"><span className="text-xs text-slate-500 block">School</span>{meta.school_name}{meta.city ? `, ${meta.city}` : ''}</div>
        ) : (
          <div className="grid sm:grid-cols-2 gap-3">
            <div><label className={lbl}>School name *</label><input className={inp} value={f.school_name || ''} onChange={e => set('school_name', e.target.value)} required /></div>
            <div><label className={lbl}>City</label><input className={inp} value={f.city || ''} onChange={e => set('city', e.target.value)} /></div>
          </div>
        )}
        <div className="grid sm:grid-cols-2 gap-3">
          <div><label className={lbl}>Your name *</label><input className={inp} value={f.contact_name || ''} onChange={e => set('contact_name', e.target.value)} required /></div>
          <div><label className={lbl}>Mobile number *</label><input className={inp} type="tel" inputMode="tel" value={f.contact_phone || ''} onChange={e => set('contact_phone', e.target.value)} placeholder="98765 43210" required /></div>
        </div>
        <div><label className={lbl}>E-mail (optional)</label><input className={inp} type="email" value={f.contact_email || ''} onChange={e => set('contact_email', e.target.value)} /></div>
        <div>
          <label className={lbl}>The problem is with a…</label>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            {meta.item_types.map(t => (
              <button key={t} type="button" onClick={() => set('item_type', t)}
                className={`h-11 rounded-lg border text-sm font-medium ${f.item_type === t ? 'border-[#e94560] bg-[#e94560]/10 text-[#e94560]' : 'border-slate-300 text-slate-700'}`}>
                <Package className="h-4 w-4 inline -mt-0.5 mr-1" />{ITEM_LABEL[t] || t}
              </button>
            ))}
          </div>
        </div>
        <div className="grid sm:grid-cols-3 gap-3">
          <div className="sm:col-span-2"><label className={lbl}>{f.item_type === 'die' ? 'Die name / code' : 'Item name / model'}</label><input className={inp} value={f.item_name || ''} onChange={e => set('item_name', e.target.value)} /></div>
          <div><label className={lbl}>Quantity</label><input className={inp} type="number" min={1} value={f.qty} onChange={e => set('qty', e.target.value)} /></div>
        </div>
        <div className="grid sm:grid-cols-2 gap-3">
          {f.item_type === 'machine' && <div><label className={lbl}>Machine serial no. (on the label)</label><input className={inp} value={f.serial_no || ''} onChange={e => set('serial_no', e.target.value)} /></div>}
          <div><label className={lbl}>Order / invoice no. (if you have it)</label><input className={inp} value={f.order_ref || ''} onChange={e => set('order_ref', e.target.value)} placeholder="ORD-2026-0012" /></div>
        </div>
        <div><label className={lbl}>What kind of problem?</label>
          <select className={inp} value={f.category} onChange={e => set('category', e.target.value)}>{meta.categories.map(c => <option key={c}>{c}</option>)}</select></div>
        <div><label className={lbl}>What is happening? *</label>
          <textarea className={`${inp} h-28 py-2`} value={f.description || ''} onChange={e => set('description', e.target.value)} placeholder="Since when, what you see or hear, anything you already tried" required /></div>
        <div>
          <label className={lbl}>Photos of the problem (up to 5 — helps us fix it faster)</label>
          <div className="flex flex-wrap gap-2">
            {photos.map((p, i) => (
              <div key={i} className="relative h-20 w-20 rounded-lg overflow-hidden border border-slate-200">
                <img src={URL.createObjectURL(p)} alt="" className="h-full w-full object-cover" />
                <button type="button" onClick={() => setPhotos(photos.filter((_, j) => j !== i))} className="absolute top-0.5 right-0.5 h-5 w-5 rounded-full bg-black/60 text-white flex items-center justify-center"><X className="h-3 w-3" /></button>
              </div>
            ))}
            {photos.length < 5 && (
              <label className="h-20 w-20 rounded-lg border-2 border-dashed border-slate-300 text-slate-500 flex flex-col items-center justify-center text-[11px] cursor-pointer" data-testid="complaint-photo">
                <Camera className="h-5 w-5" /> Add photo
                <input type="file" accept="image/*" multiple className="hidden" onChange={e => { addPhotos(e.target.files); e.target.value = ''; }} />
              </label>
            )}
          </div>
        </div>
        {err && <p className="text-sm text-red-600" role="alert">{err}</p>}
        <button type="submit" disabled={busy} className="w-full h-12 rounded-xl bg-[#e94560] text-white font-semibold text-base disabled:opacity-50" data-testid="complaint-submit">{busy ? 'Sending…' : 'Send complaint'}</button>
        <p className="text-[11px] text-slate-400 text-center">We use these details only to resolve this complaint.</p>
      </form>
    </Shell>
  );
}

/** Public status page — the customer follows their own complaint. */
export function ComplaintStatus() {
  const { track } = useParams();
  const [t, setT] = useState(null);
  const [err, setErr] = useState('');
  useEffect(() => { servicePublic.status(track).then(r => setT(r.data)).catch(() => setErr('We could not find this complaint. Please call us.')); }, [track]);
  if (!t) return <Shell><div className="text-center text-slate-500 py-16">{err || 'Loading…'}</div></Shell>;
  return (
    <Shell company={t.company}>
      <div className="rounded-2xl bg-white border border-slate-200 p-5 space-y-4" data-testid="complaint-status">
        <div>
          <div className="text-xs text-slate-500">Complaint {t.ticket_no} · registered {t.registered}</div>
          <h1 className="text-xl font-semibold text-slate-900">{t.status}</h1>
          <p className="text-sm text-slate-600">{t.school_name} · {t.category}{t.item ? ` · ${t.item}` : ''}</p>
        </div>
        {t.send_back && <div className="rounded-lg bg-amber-50 border border-amber-200 px-3 py-2 text-sm text-amber-800">Please send the item back to us. Our team will tell you the address and how to pack it.</div>}
        {t.replacement && <div className="rounded-lg bg-emerald-50 border border-emerald-200 px-3 py-2 text-sm text-emerald-800">Replacement sent on {t.replacement.sent}{t.replacement.courier ? ` by ${t.replacement.courier}` : ''}{t.replacement.tracking ? ` — tracking no. ${t.replacement.tracking}` : ''}.</div>}
        <ol className="space-y-3">
          {t.steps.map((s, i) => (
            <li key={i} className="flex gap-3">
              <span className={`mt-1 h-3 w-3 rounded-full shrink-0 ${i === t.steps.length - 1 ? (t.done ? 'bg-emerald-500' : 'bg-[#e94560]') : 'bg-slate-300'}`} />
              <div><div className="text-slate-900 text-sm font-medium">{s.label}</div><div className="text-xs text-slate-500">{s.at}</div></div>
            </li>
          ))}
        </ol>
      </div>
    </Shell>
  );
}

export default ComplaintForm;
