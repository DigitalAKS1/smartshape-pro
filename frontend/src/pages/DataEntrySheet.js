import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { ArrowLeft, FileSpreadsheet, Plus, Save, Trash2, X } from 'lucide-react';
import { dataEntry, lookups } from '../lib/api';

// Excel-style entry: one row = one school (+ optional contact). IDs are minted
// by the server on Save. A saved row stays editable in place: change a cell and
// Save again — it updates the same school/contact by ID (never a duplicate).
const COLS = [
  { key: 'school_id', label: 'School ID', auto: true, w: 150 },
  { key: 'school_name', label: 'School Name *', w: 220, eg: 'Delhi Public School' },
  { key: 'school_category', label: 'Category', w: 130, list: 'de-cat', eg: 'choose…' },
  { key: 'address', label: 'Address', w: 220, eg: 'Sector 5, Main Road' },
  { key: 'city', label: 'City', w: 110, eg: 'Delhi' },
  { key: 'state', label: 'State', w: 110, eg: 'Delhi' },
  { key: 'pincode', label: 'Pincode', w: 80, eg: '110001', check: v => /^\d{6}$/.test(v) || 'Pincode should be 6 digits' },
  { key: 'school_phone', label: 'School Phone', w: 120, eg: '011-2345678' },
  { key: 'school_email', label: 'School Email', w: 170, eg: 'office@school.in', check: v => /^\S+@\S+\.\S+$/.test(v) || 'Email looks wrong' },
  { key: 'contact_id', label: 'Contact ID', auto: true, w: 150 },
  { key: 'name', label: 'Contact Name', w: 150, eg: 'Mrs. Rao' },
  { key: 'designation', label: 'Designation', w: 120, eg: 'Principal' },
  { key: 'phone', label: 'Mobile', w: 120, eg: '9876543210', check: v => v.replace(/\D/g, '').length >= 10 || 'Mobile should have 10 digits' },
  { key: 'email', label: 'Email', w: 170, eg: 'name@school.in', check: v => /^\S+@\S+\.\S+$/.test(v) || 'Email looks wrong' },
];
const EDIT = COLS.filter(c => !c.auto).map(c => c.key);
const DRAFT = 'dataEntryDraft.v1';
const blank = () => ({});
const hasData = (r) => EDIT.some(k => String(r[k] || '').trim());

function loadDraft() {
  try { const d = JSON.parse(localStorage.getItem(DRAFT)); if (Array.isArray(d) && d.length) return d; } catch {}
  return Array.from({ length: 20 }, blank);
}

export default function DataEntrySheet() {
  const [rows, setRows] = useState(loadDraft);
  const [cats, setCats] = useState([]);
  const [saving, setSaving] = useState(false);
  const refs = useRef({});

  useEffect(() => { lookups.getAll('school_category').then(r => setCats((r.data || []).map(x => x.name).filter(Boolean))).catch(() => {}); }, []);
  useEffect(() => { try { localStorage.setItem(DRAFT, JSON.stringify(rows)); } catch {} }, [rows]);

  const focus = (r, c) => { const el = refs.current[`${r}:${c}`]; if (el) { el.focus(); el.select?.(); } };
  const setCell = (r, key, v) => setRows(rs => rs.map((row, i) => (i === r ? { ...row, [key]: v, _err: undefined, _dirty: !!row.school_id } : row)));

  const onKey = (e, r, c) => {
    const el = e.target;
    const atStart = el.selectionStart === 0 && el.selectionEnd === 0;
    const atEnd = el.selectionStart === el.value.length;
    if (e.key === 'Enter' || e.key === 'ArrowDown') {
      e.preventDefault();
      if (r === rows.length - 1) setRows(rs => [...rs, blank()]);
      setTimeout(() => focus(r + 1, c), 0);
    } else if (e.key === 'ArrowUp') { e.preventDefault(); focus(Math.max(0, r - 1), c); }
    else if (e.key === 'ArrowRight' && atEnd) { e.preventDefault(); focus(r, Math.min(EDIT.length - 1, c + 1)); }
    else if (e.key === 'ArrowLeft' && atStart) { e.preventDefault(); focus(r, Math.max(0, c - 1)); }
  };

  // Paste a block copied from Excel / Google Sheets (tab + newline separated).
  const onPaste = (e, r, c) => {
    const text = e.clipboardData.getData('text');
    if (!/[\t\n]/.test(text)) return;
    e.preventDefault();
    const grid = text.replace(/\r/g, '').replace(/\n$/, '').split('\n').map(l => l.split('\t'));
    setRows(rs => {
      const out = [...rs];
      while (out.length < r + grid.length) out.push(blank());
      grid.forEach((cells, i) => {
        const row = out[r + i];
        if (row.school_id) return;                       // never overwrite saved rows
        const next = { ...row, _err: undefined };
        cells.forEach((v, j) => { const k = EDIT[c + j]; if (k) next[k] = v.trim(); });
        out[r + i] = next;
      });
      return out;
    });
    toast.success(`Pasted ${grid.length} row(s)`);
  };

  const pending = rows.map((r, i) => ({ r, i })).filter(({ r }) => (!r.school_id || r._dirty) && hasData(r));

  const save = async () => {
    if (!pending.length) { toast.info('Nothing new to save'); return; }
    setSaving(true);
    try {
      let saved = 0, errs = 0;
      for (let s = 0; s < pending.length; s += 200) {
        const chunk = pending.slice(s, s + 200);
        const res = await dataEntry.save(chunk.map(({ r }) => ({ ...Object.fromEntries(EDIT.map(k => [k, r[k] || ''])), school_id: r.school_id || '', contact_id: r.contact_id || '' })));
        const results = res.data?.results || [];
        setRows(rs => {
          const out = [...rs];
          chunk.forEach(({ i }, j) => {
            const x = results[j] || {};
            out[i] = x.error
              ? { ...out[i], _err: x.error }
              : { ...out[i], _err: undefined, _dirty: false, school_id: x.school_id, contact_id: x.contact_id || out[i].contact_id || '',
                  _status: `School ${x.school_status || ''}${x.contact_status ? ` · Contact ${x.contact_status}` : ''}` };
          });
          return out;
        });
        saved += res.data?.saved || 0; errs += res.data?.errors || 0;
      }
      if (errs) toast.warning(`${saved} saved, ${errs} need fixing (red rows)`);
      else toast.success(`${saved} row(s) saved — IDs generated`);
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Save failed');
    } finally { setSaving(false); }
  };

  const saveRef = useRef(save);
  saveRef.current = save;
  useEffect(() => {
    const h = (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); saveRef.current(); } };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, []);
  const removeRow = (r) => setRows(rs => (rs.length > 1 ? rs.filter((_, i) => i !== r) : [blank()]));
  const errCount = rows.filter(r => r._err).length;

  const clearSaved = () => setRows(rs => { const left = rs.filter(r => !r.school_id); return left.length ? left : [blank()]; });
  const clearAll = () => { if (window.confirm('Clear the whole sheet? Unsaved typing will be lost.')) setRows(Array.from({ length: 20 }, blank)); };

  const savedCount = rows.filter(r => r.school_id).length;
  const btn = 'inline-flex items-center gap-1.5 h-9 px-3 rounded-lg text-sm font-medium border border-[var(--border-color)] text-[var(--text-secondary)] hover:border-[#e94560]/50';

  return (
    <div className="p-4 md:p-6 space-y-3" data-testid="data-entry-page">
      <div className="flex flex-wrap items-center gap-2">
        <Link to="/leads" className="text-[var(--text-muted)] hover:text-[#e94560]" title="Back to CRM"><ArrowLeft className="h-5 w-5" /></Link>
        <FileSpreadsheet className="h-6 w-6 text-[#e94560]" />
        <div className="mr-auto">
          <h1 className="text-xl font-semibold text-[var(--text-primary)] leading-tight">Data Entry Sheet</h1>
          <div className="text-xs text-[var(--text-muted)]">Add many schools and contacts quickly — just like Excel</div>
        </div>
        <button className={btn} onClick={() => setRows(rs => [...rs, ...Array.from({ length: 10 }, blank)])}><Plus className="h-4 w-4" /> 10 rows</button>
        {savedCount > 0 && <button className={btn} onClick={clearSaved}>Remove saved ({savedCount})</button>}
        <button className={btn} onClick={clearAll}><Trash2 className="h-4 w-4" /> Clear sheet</button>
        <button onClick={save} disabled={saving || !pending.length} data-testid="data-entry-save"
          className="inline-flex items-center gap-1.5 h-9 px-4 rounded-lg text-sm font-semibold bg-[#e94560] text-white disabled:opacity-50">
          <Save className="h-4 w-4" /> {saving ? 'Saving…' : pending.length ? `Save ${pending.length} row${pending.length > 1 ? 's' : ''}` : 'Save'}
        </button>
      </div>
      <div className="grid sm:grid-cols-3 gap-2 text-sm">
        {[['1', 'Type or paste', 'One row = one school. Copy rows from Excel and paste in any cell.'],
          ['2', 'Press Save', 'Only School Name is compulsory. Contact person is optional.'],
          ['3', 'IDs come automatically', 'Green School ID & Contact ID appear. To correct a saved row, just type in it and Save again.']].map(([n, t, d]) => (
          <div key={n} className="flex gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-card)] p-2.5">
            <span className="h-6 w-6 shrink-0 rounded-full bg-[#e94560] text-white text-xs font-bold flex items-center justify-center">{n}</span>
            <div><div className="font-semibold text-[var(--text-primary)]">{t}</div><div className="text-xs text-[var(--text-muted)]">{d}</div></div>
          </div>
        ))}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--text-secondary)]">
        <span><b>{pending.length}</b> ready to save</span>
        <span className="text-emerald-600"><b>{savedCount}</b> saved</span>
        {errCount > 0 && <span className="text-red-500"><b>{errCount}</b> need fixing</span>}
        <span className="text-[var(--text-muted)]">Keys: Enter/↓ next row · Tab/→ next column · Ctrl+S save · Same School Name + City = same school (no duplicate)</span>
      </div>

      <datalist id="de-cat">{cats.map(c => <option key={c} value={c} />)}</datalist>
      <div className="overflow-auto border border-[var(--border-color)] rounded-lg max-h-[calc(100vh-220px)]">
        <table className="text-sm border-collapse" style={{ minWidth: COLS.reduce((a, c) => a + c.w, 200) }}>
          <thead className="sticky top-0 z-10">
            <tr>
              <th className="sticky left-0 z-20 bg-[var(--bg-secondary)] border border-[var(--border-color)]" />
              <th colSpan={9} className="px-2 py-1 text-left text-xs font-bold tracking-wide border border-[var(--border-color)] bg-blue-100 text-blue-700">SCHOOL DETAILS</th>
              <th colSpan={5} className="px-2 py-1 text-left text-xs font-bold tracking-wide border border-[var(--border-color)] bg-purple-100 text-purple-700">CONTACT PERSON (optional)</th>
              <th className="bg-[var(--bg-secondary)] border border-[var(--border-color)]" />
            </tr>
            <tr>
              <th className="sticky left-0 z-20 w-10 bg-[var(--bg-secondary)] border border-[var(--border-color)] text-[var(--text-muted)] text-xs">#</th>
              {COLS.map(c => (
                <th key={c.key} style={{ minWidth: c.w }}
                  className={`px-2 py-2 text-left text-xs font-semibold border border-[var(--border-color)] whitespace-nowrap ${c.auto ? 'bg-emerald-500/15 text-emerald-600' : 'bg-[var(--bg-secondary)] text-[var(--text-primary)]'}`}>
                  {c.label}{c.auto && <span className="ml-1 font-normal opacity-70">(auto)</span>}
                </th>
              ))}
              <th className="px-2 py-2 text-left text-xs font-semibold border border-[var(--border-color)] bg-[var(--bg-secondary)] text-[var(--text-primary)] min-w-[200px]">Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => {
              const saved = !!row.school_id && !row._dirty;
              return (
                <tr key={r} className={row._err ? 'bg-red-500/10' : saved ? 'bg-emerald-500/5' : ''}>
                  <td className="sticky left-0 bg-[var(--bg-secondary)] border border-[var(--border-color)] text-center text-xs text-[var(--text-muted)]">{r + 1}</td>
                  {COLS.map(col => {
                    if (col.auto) {
                      return (
                        <td key={col.key} className="px-2 border border-[var(--border-color)] font-mono text-xs whitespace-nowrap bg-emerald-500/5">
                          {row[col.key]
                            ? <Link to={`/school-profile/${row.school_id}`} target="_blank" className="text-emerald-600 underline">{row[col.key]}</Link>
                            : <span className="text-[var(--text-muted)] opacity-50 font-sans">auto</span>}
                        </td>
                      );
                    }
                    const c = EDIT.indexOf(col.key);
                    const v = String(row[col.key] || '').trim();
                    const bad = v && col.check ? col.check(v) : true;
                    const need = col.key === 'school_name' && !v && hasData(row);
                    return (
                      <td key={col.key} title={bad !== true ? bad : need ? 'School Name is required' : undefined}
                        className={`p-0 border border-[var(--border-color)] ${bad !== true ? 'bg-amber-400/25' : need ? 'bg-red-500/20' : ''}`}>
                        <input
                          ref={el => { refs.current[`${r}:${c}`] = el; }}
                          value={row[col.key] || ''} list={col.list}
                          placeholder={r === 0 ? col.eg : undefined}
                          onChange={e => setCell(r, col.key, e.target.value)}
                          onKeyDown={e => onKey(e, r, c)} onPaste={e => onPaste(e, r, c)}
                          className="w-full h-9 px-2 bg-transparent text-[var(--text-primary)] placeholder:text-[var(--text-muted)] placeholder:opacity-50 outline-none focus:ring-2 focus:ring-inset focus:ring-[#e94560]"
                        />
                      </td>
                    );
                  })}
                  <td className={`px-2 border border-[var(--border-color)] text-xs whitespace-nowrap ${row._err ? 'text-red-500' : 'text-emerald-600'}`}>
                    {row._err ? `⚠ ${row._err}` : saved ? `✓ ${row._status || 'Saved'}` : row._dirty ? <span className="text-amber-600">Edited — press Save</span> : hasData(row) ? <span className="text-[var(--text-muted)]">Not saved yet</span> : ''}
                    {!row.school_id && hasData(row) && (
                      <button type="button" onClick={() => removeRow(r)} title="Remove this row" className="ml-2 align-middle text-[var(--text-muted)] hover:text-red-500"><X className="h-3.5 w-3.5 inline" /></button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
