import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { AlertTriangle, ArrowLeft, Check, Copy, UserPlus, FileSpreadsheet, FolderOpen, HelpCircle, Plus, Save, Trash2, X } from 'lucide-react';
import { dataEntry, lookups, tags as tagsApi } from '../lib/api';
import { useAuth } from '../contexts/AuthContext';
import AdminLayout from '../components/layouts/AdminLayout';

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
  { key: 'school_phone', label: 'School Mobile', w: 130, eg: '9876543210', check: v => v.replace(/\D/g, '').length >= 10 || 'Mobile needs 10 digits (0 or +91 in front is fine)' },
  { key: 'landline', label: 'Landline (STD)', w: 130, eg: '011-23456789', check: v => { const n = v.replace(/\D/g, '').length; return (n >= 8 && n <= 13) || 'Landline with STD code, e.g. 011-23456789'; } },
  { key: 'school_email', label: 'School Email', w: 170, eg: 'office@school.in', check: v => /^\S+@\S+\.\S+$/.test(v) || 'Email looks wrong' },
  { key: 'contact_id', label: 'Contact ID', auto: true, w: 150 },
  { key: 'name', label: 'Contact Name', w: 150, eg: 'Mrs. Rao' },
  { key: 'designation', label: 'Designation', w: 120, eg: 'Principal' },
  { key: 'phone', label: 'Mobile', w: 120, eg: '9876543210', check: v => v.replace(/\D/g, '').length >= 10 || 'Mobile should have 10 digits' },
  { key: 'email', label: 'Email', w: 170, eg: 'name@school.in', check: v => /^\S+@\S+\.\S+$/.test(v) || 'Email looks wrong' },
  { key: 'status', label: 'Lead Status', w: 130, type: 'select' },
  { key: 'tags', label: 'Tags (many)', w: 220, type: 'tags', eg: 'click to choose…' },
];
const STATUSES = [['new', 'New'], ['contacted', 'Contacted'], ['demo', 'Demo'], ['quoted', 'Quoted'], ['negotiation', 'Negotiation']];
const STATUS_TINT = { new: 'text-blue-600', contacted: 'text-cyan-600', demo: 'text-purple-600', quoted: 'text-yellow-600', negotiation: 'text-orange-600' };
const normStatus = (v) => { const t = String(v || '').trim().toLowerCase(); return STATUSES.some(([id]) => id === t) ? t : ''; };
const splitTags = (v) => [...new Set(String(v || '').split(',').map(t => t.trim()).filter(Boolean))];
const hasTag = (v, name) => splitTags(v).some(t => t.toLowerCase() === name.toLowerCase());
// Tick/untick one tag in a comma list; a half-typed last word is replaced by the pick.
const toggleTag = (v, name, all) => {
  let list = splitTags(v);
  if (hasTag(v, name)) return list.filter(t => t.toLowerCase() !== name.toLowerCase()).join(', ');
  const last = list[list.length - 1];
  if (last && !all.some(t => t.toLowerCase() === last.toLowerCase()) && name.toLowerCase().includes(last.toLowerCase())) list = list.slice(0, -1);
  return [...list, name].join(', ');
};
const EDIT = COLS.filter(c => !c.auto).map(c => c.key);
// Heading text in a pasted Excel block → sheet column. Unknown headings are ignored.
const HEAD_ALIASES = {
  school_name: ['schoolname', 'school', 'nameofschool', 'institution', 'institutename'],
  school_category: ['category', 'schoolcategory', 'segment'],
  address: ['address', 'schooladdress', 'streetaddress'], city: ['city', 'town', 'cityarea'], state: ['state'],
  pincode: ['pincode', 'pin', 'postalcode', 'zip'],
  school_phone: ['schoolmobile', 'schoolphone', 'schoolsphonenumber', 'schoolnumber'],
  landline: ['landline', 'landlinestd', 'landlinenumber', 'officephone', 'telephone'],
  school_email: ['schoolemail', 'schoolmail', 'schoolsmail'],
  name: ['contactname', 'contactperson', 'personname', 'name', 'principalname'],
  designation: ['designation', 'role', 'groupdesignation', 'post'],
  phone: ['mobile', 'mobileno', 'mobilenumber', 'contactnumber', 'phone', 'phonenumber', 'contactmobile'],
  email: ['email', 'emailid', 'mail', 'contactemail'],
  status: ['leadstatus', 'status', 'stage'], tags: ['tags', 'tagsmany', 'tag', 'labels'],
};
const headerKey = (h) => {
  const n = String(h || '').toLowerCase().replace(/[^a-z]/g, '');
  if (!n) return '';
  return Object.keys(HEAD_ALIASES).find(k => HEAD_ALIASES[k].includes(n)) || '';
};
const DRAFT = 'dataEntryDraft.v1';
const blank = () => ({});
const hasData = (r) => EDIT.some(k => String(r[k] || '').trim());

// School-level cells: one school can sit on several rows (one per contact).
const SCHOOL_CELLS = ['school_name', 'school_category', 'address', 'city', 'state', 'pincode', 'school_phone', 'landline', 'school_email', 'status'];
// Only what the user ADDED since load/save is sent, so re-saving a row never
// copies a school's tags onto its contact (or the reverse).
const newTags = (r) => { const had = splitTags(r._tags0).map(t => t.toLowerCase()); return splitTags(r.tags).filter(t => !had.includes(t.toLowerCase())).join(', '); };

function loadDraft(key) {
  try { const d = JSON.parse(localStorage.getItem(key)); if (Array.isArray(d) && d.length) return d; } catch {}
  return Array.from({ length: 20 }, blank);
}

export default function DataEntrySheet() {
  const { user } = useAuth();
  const draftKey = `${DRAFT}:${user?.email || ''}`;
  const [rows, setRows] = useState(() => loadDraft(draftKey));
  const [cats, setCats] = useState([]);
  const [saving, setSaving] = useState(false);
  const [allTags, setAllTags] = useState([]);
  const [tagMenu, setTagMenu] = useState(null);          // {r: rowIndex | 'bulk', left, top}
  const [sel, setSel] = useState(() => new Set());       // selected row indexes
  const [bulk, setBulk] = useState({ status: '', tags: '' });
  const [findQ, setFindQ] = useState('');
  const [help, setHelp] = useState(() => { try { return localStorage.getItem('dataEntryHelp') !== '0'; } catch { return true; } });
  const toggleHelp = () => setHelp(h => { try { localStorage.setItem('dataEntryHelp', h ? '0' : '1'); } catch {} return !h; });
  const [loading, setLoading] = useState(false);
  const [params] = useSearchParams();
  const [onlyInc, setOnlyInc] = useState(params.get('incomplete') === '1');
  const [incTotal, setIncTotal] = useState(null);
  useEffect(() => { dataEntry.incompleteSummary().then(r => setIncTotal(r.data?.total ?? null)).catch(() => {}); }, []);
  const makeTasks = async () => {
    if (!window.confirm('Create (or refresh) one "Complete school data" task for each owner now?')) return;
    try {
      const r = await dataEntry.createIncompleteTasks();
      const skip = r.data?.skipped_no_employee?.length ? ` · no Delegation employee for: ${r.data.skipped_no_employee.join(', ')}` : '';
      toast.success(`${r.data?.created || 0} task(s) created, ${r.data?.refreshed || 0} refreshed${skip}`, { duration: 9000 });
    } catch (e) { toast.error(e?.response?.data?.detail || 'Could not create tasks'); }
  };

  // Bring existing schools into the sheet to correct them like Excel.
  const loadExisting = async (inc = onlyInc, only = '') => {
    setLoading(true);
    try {
      const res = await dataEntry.existing(only || findQ.trim(), inc);
      const got = res.data?.rows || [];
      if (!got.length) { toast.info(findQ.trim() ? `No school found for “${findQ.trim()}”` : 'No schools found'); return; }
      let added = 0;
      setRows(rs => {
        const id = (r) => `${r.school_id}|${r.contact_id || ''}`;
        const have = new Set(rs.filter(r => r.school_id).map(id));
        const fresh = got.filter(r => !have.has(id(r))).map(r => ({ ...r, _tags0: r.tags || '', _status0: r.status || '', _status: r.recheck ? `Recheck (auto-filled): ${r.recheck}${r.missing ? ` · Missing: ${r.missing}` : ''}` : r.missing ? `Missing: ${r.missing}` : 'Loaded — edit and Save' }));
        added = fresh.length;
        const kept = rs.filter(r => r.school_id || hasData(r));
        return [...fresh, ...kept, ...Array.from({ length: 5 }, blank)];
      });
      setSel(new Set());
      setTimeout(() => toast.success(added ? `${added} row(s) loaded${res.data?.more ? ' (more exist — search to narrow)' : ''}` : 'Already in the sheet'), 0);
    } catch (e) { toast.error(e?.response?.data?.detail || 'Could not load schools'); }
    finally { setLoading(false); }
  };
  const refs = useRef({});

  useEffect(() => { lookups.getAll('school_category').then(r => setCats((r.data || []).map(x => x.name).filter(Boolean))).catch(() => {}); }, []);
  useEffect(() => { tagsApi.getAll().then(r => setAllTags((r.data?.tags || r.data || []).map(t => t.name).filter(Boolean))).catch(() => {}); }, []);
  useEffect(() => { try { localStorage.setItem(draftKey, JSON.stringify(rows)); } catch {} }, [rows, draftKey]);

  const focus = (r, c) => { const el = refs.current[`${r}:${c}`]; if (el) { el.focus(); el.select?.(); } };
  const setCell = (r, key, v) => setRows(rs => {
    const sid = rs[r]?.school_id;
    const grp = rs[r]?._grp;
    const shared = (sid || grp) && SCHOOL_CELLS.includes(key);   // keep the school's other rows in step
    return rs.map((row, i) => {
      if (i === r) return { ...row, [key]: v, _err: undefined, _dirty: !!row.school_id };
      return shared && ((sid && row.school_id === sid) || (grp && row._grp === grp)) ? { ...row, [key]: v } : row;
    });
  });

  const onKey = (e, r, c) => {
    const el = e.target;
    const atStart = el.selectionStart === 0 && el.selectionEnd === 0;
    const atEnd = el.selectionStart === el.value.length;
    if (el.tagName === 'SELECT' && e.key !== 'Enter') return;      // arrows change the choice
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
    let grid = text.replace(/\r/g, '').replace(/\n$/, '').split('\n').map(l => l.split('\t'));
    // If the copied block starts with a heading row (School Name, City, Mobile…),
    // put each column where its NAME says — the order in Excel then does not matter.
    const heads = grid[0].map(headerKey);
    const byName = heads.filter(Boolean).length >= 2 && heads.includes('school_name');
    if (byName) grid = grid.slice(1);
    if (!grid.length) { toast.info('Only a heading row was pasted — copy the data rows too'); return; }
    setRows(rs => {
      const out = [...rs];
      while (out.length < r + grid.length) out.push(blank());
      grid.forEach((cells, i) => {
        const row = out[r + i];
        if (row.school_id) return;                       // never overwrite saved rows
        const next = { ...row, _err: undefined };
        cells.forEach((v, j) => { const k = byName ? heads[j] : EDIT[c + j]; if (k) next[k] = k === 'status' ? normStatus(v) : v.trim(); });
        out[r + i] = next;
      });
      return out;
    });
    toast.success(byName ? `Pasted ${grid.length} row(s) — columns matched by their headings` : `Pasted ${grid.length} row(s)`);
  };

  const pending = rows.map((r, i) => ({ r, i })).filter(({ r }) => (!r.school_id || r._dirty) && hasData(r));

  // ── Duplicates. Pasting is never stopped: repeats are only highlighted, and can
  // then be filtered and removed. A repeated school NAME alone is not a duplicate —
  // one school has many people — so a row repeats when its mobile, its email, or
  // its school + city + contact name is already on an earlier row.
  const d10 = (v) => { const d = String(v || '').replace(/\D/g, ''); return d.length >= 10 ? d.slice(-10) : ''; };
  const nk = (v) => String(v || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const repeats = useMemo(() => {
    const first = {}, out = {};
    rows.forEach((r, i) => {
      if (!hasData(r)) return;
      const keys = [];
      if (d10(r.phone)) keys.push(['same mobile', `p:${d10(r.phone)}`]);
      if (String(r.email || '').trim()) keys.push(['same email', `e:${String(r.email).trim().toLowerCase()}`]);
      if (nk(r.school_name)) keys.push(['same school and contact', `n:${nk(r.school_name)}|${nk(r.city)}|${nk(r.name)}`]);
      for (const [why, k] of keys) {
        if (first[k] === undefined) { first[k] = i; continue; }
        if (!out[i]) out[i] = { of: first[k], why };
        if (!out[first[k]]) out[first[k]] = { of: -1, why };     // the original: shown, never removed
      }
    });
    return out;
  }, [rows]); // eslint-disable-line react-hooks/exhaustive-deps
  const [inCrm, setInCrm] = useState({});            // row index → {contact, school} from the server
  const [dupOnly, setDupOnly] = useState(false);
  const checkSig = rows.map((r, i) => (!r.school_id && hasData(r) ? `${i}:${nk(r.school_name)}|${nk(r.city)}|${d10(r.phone)}` : '')).filter(Boolean).join(',');
  useEffect(() => {
    if (!checkSig) { setInCrm({}); return undefined; }
    const t = setTimeout(() => {
      const idx = rows.map((r, i) => (!r.school_id && hasData(r) ? i : -1)).filter(i => i >= 0).slice(0, 500);
      dataEntry.check(idx.map(i => ({ school_name: rows[i].school_name, city: rows[i].city, phone: rows[i].phone })))
        .then(res => { const m = {}; (res.data?.results || []).forEach((x, j) => { if (x.contact || x.school) m[idx[j]] = x; }); setInCrm(m); })
        .catch(() => {});
    }, 700);
    return () => clearTimeout(t);
  }, [checkSig]); // eslint-disable-line react-hooks/exhaustive-deps
  const dupMsg = (i) => {
    const d = repeats[i];
    if (d) return d.of >= 0 ? `Duplicate of row ${d.of + 1} (${d.why})` : `Repeated below (${d.why})`;
    const c = inCrm[i];
    if (c?.contact) return `Mobile already in CRM: ${c.contact}`;
    if (c?.school) return 'School already in CRM — will be linked, not duplicated';
    return '';
  };
  const repeatRows = Object.keys(repeats).map(Number).filter(i => repeats[i].of >= 0 && !rows[i]?.school_id);
  const crmRows = Object.keys(inCrm).map(Number).filter(i => inCrm[i]?.contact && !rows[i]?.school_id);
  const flagged = new Set([...Object.keys(repeats).map(Number), ...Object.keys(inCrm).map(Number)]);
  const dropRows = (list, label) => {
    if (!list.length) return;
    const gone = new Set(list);
    setRows(rs => { const left = rs.filter((_, i) => !gone.has(i)); return left.length ? left : [blank()]; });
    setSel(new Set()); setDupOnly(false);
    toast.success(`${list.length} ${label} removed`);
  };

  const save = async () => {
    if (!pending.length) { toast.info('Nothing new to save'); return; }
    setSaving(true);
    try {
      let saved = 0, errs = 0;
      for (let s = 0; s < pending.length; s += 200) {
        const chunk = pending.slice(s, s + 200);
        const res = await dataEntry.save(chunk.map(({ r }) => ({ ...Object.fromEntries(EDIT.map(k => [k, r[k] || ''])), school_id: r.school_id || '', contact_id: r.contact_id || '',
          tags: newTags(r), status: r.school_id && normStatus(r.status) === normStatus(r._status0) ? '' : normStatus(r.status) })));
        const results = res.data?.results || [];
        setRows(rs => {
          const out = [...rs];
          chunk.forEach(({ i }, j) => {
            const x = results[j] || {};
            out[i] = x.error
              ? { ...out[i], _err: x.error }
              : { ...out[i], _err: undefined, _dirty: false, _tags0: out[i].tags || '', _status0: out[i].status || '', school_id: x.school_id, contact_id: x.contact_id || out[i].contact_id || '',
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
  // A task link (/data-entry?incomplete=1) opens straight onto the incomplete schools.
  const autoLoaded = useRef(false);
  useEffect(() => {
    if (autoLoaded.current) return;
    if (params.get('school_id')) { autoLoaded.current = true; loadExisting(false, params.get('school_id')); }   // "Edit in table" from a school
    else if (params.get('incomplete') === '1') { autoLoaded.current = true; loadExisting(true); }
  }); // eslint-disable-line react-hooks/exhaustive-deps
  const openTags = (e, r) => { const b = e.target.getBoundingClientRect(); setTagMenu({ r, left: Math.min(b.left, window.innerWidth - 270), top: b.bottom + 2 }); };
  const menuValue = tagMenu ? (tagMenu.r === 'bulk' ? bulk.tags : rows[tagMenu.r]?.tags) || '' : '';
  const pickTag = (name) => {
    if (tagMenu.r === 'bulk') setBulk(b => ({ ...b, tags: toggleTag(b.tags, name, allTags) }));
    else setCell(tagMenu.r, 'tags', toggleTag(rows[tagMenu.r]?.tags, name, allTags));
  };
  const menuWord = (() => { const l = menuValue.split(',').pop().trim().toLowerCase(); return l && !allTags.some(t => t.toLowerCase() === l) ? l : ''; })();
  const menuTags = menuWord ? allTags.filter(t => t.toLowerCase().includes(menuWord)) : allTags;

  // Set status / add tags on many rows in one go: ticked rows, else every filled row.
  const filled = rows.map((r, i) => (hasData(r) ? i : -1)).filter(i => i >= 0);
  const targets = sel.size ? [...sel].filter(i => filled.includes(i)) : filled;
  const toggleSel = (i) => setSel(s => { const n = new Set(s); if (n.has(i)) n.delete(i); else n.add(i); return n; });
  const applyBulk = () => {
    if (!targets.length) { toast.info('Fill some rows first'); return; }
    if (!bulk.status && !bulk.tags.trim()) { toast.info('Choose a status or tags to apply'); return; }
    setRows(rs => rs.map((row, i) => (targets.includes(i) ? {
      ...row, _err: undefined, _dirty: !!row.school_id,
      status: bulk.status || row.status,
      tags: splitTags([row.tags, bulk.tags].filter(Boolean).join(',')).join(', '),
    } : row)));
    toast.success(`Applied to ${targets.length} row(s) — press Save`);
    setSel(new Set());
  };
  // Same school, another person: a new row under this one that carries the
  // school's cells (and its ID once saved) — only the contact cells are blank.
  const sameSchool = (a, b) => !!a && !!b && ((a.school_id && a.school_id === b.school_id) || (a._grp && a._grp === b._grp));
  const addContactRow = (r) => {
    setRows(rs => {
      const src = rs[r];
      const grp = src._grp || `g${Date.now()}${r}`;
      const twin = { ...Object.fromEntries(SCHOOL_CELLS.map(k => [k, src[k] || ''])), school_id: src.school_id, _grp: grp,
                     _status0: src._status0, _tags0: '', _status: 'New contact — type the name, then Save' };
      let at = r;
      while (at + 1 < rs.length && sameSchool(rs[at + 1], { ...src, _grp: grp })) at += 1;      // after the school's last row
      const out = rs.map((row, i) => (i === r ? { ...row, _grp: grp } : row));
      out.splice(at + 1, 0, twin);
      return out;
    });
    const nameCol = EDIT.indexOf('name');
    let last = r;
    while (last + 1 < rows.length && sameSchool(rows[last + 1], rows[r])) last += 1;
    setTimeout(() => focus(last + 1, nameCol), 30);
  };
  const removeRow = (r) => setRows(rs => (rs.length > 1 ? rs.filter((_, i) => i !== r) : [blank()]));
  const errCount = rows.filter(r => r._err).length;

  const clearSaved = () => setRows(rs => { const left = rs.filter(r => !r.school_id); return left.length ? left : [blank()]; });
  const clearAll = () => { if (window.confirm('Clear the whole sheet? Unsaved typing will be lost.')) setRows(Array.from({ length: 20 }, blank)); };

  const savedCount = rows.filter(r => r.school_id).length;
  const btn = 'inline-flex items-center gap-1.5 h-9 px-3 rounded-lg text-sm font-medium border border-[var(--border-color)] text-[var(--text-secondary)] hover:border-[#e94560]/50';

  return (
    <AdminLayout>
    <div className="space-y-2" data-testid="data-entry-page">
      <div className="flex flex-wrap items-center gap-2">
        <Link to="/leads" className="text-[var(--text-muted)] hover:text-[#e94560]" title="Back to CRM"><ArrowLeft className="h-5 w-5" /></Link>
        <FileSpreadsheet className="h-6 w-6 text-[#e94560]" />
        <div className="mr-auto">
          <h1 className="text-xl font-semibold text-[var(--text-primary)] leading-tight">Data Entry Sheet</h1>
          <div className="text-xs text-[var(--text-muted)]">Add many schools and contacts quickly — just like Excel</div>
        </div>
        {user?.role === 'admin' && incTotal > 0 && (
          <button className={btn} onClick={makeTasks} title="Normally runs by itself every Monday 9:30 am"><AlertTriangle className="h-4 w-4 text-amber-500" /> Weekly tasks now</button>
        )}
        <button className={btn} onClick={toggleHelp} title="How this sheet works"><HelpCircle className="h-4 w-4" /> {help ? 'Hide help' : 'Help'}</button>
        <button className={btn} onClick={() => setRows(rs => [...rs, ...Array.from({ length: 10 }, blank)])}><Plus className="h-4 w-4" /> 10 rows</button>
        {savedCount > 0 && <button className={btn} onClick={clearSaved}>Remove saved ({savedCount})</button>}
        <button className={btn} onClick={clearAll}><Trash2 className="h-4 w-4" /> Clear sheet</button>
        <button onClick={save} disabled={saving || !pending.length} data-testid="data-entry-save"
          className="inline-flex items-center gap-1.5 h-9 px-4 rounded-lg text-sm font-semibold bg-[#e94560] text-white disabled:opacity-50">
          <Save className="h-4 w-4" /> {saving ? 'Saving…' : pending.length ? `Save ${pending.length} row${pending.length > 1 ? 's' : ''}` : 'Save'}
        </button>
      </div>
      {help && (
      <div className="grid sm:grid-cols-3 gap-2 text-sm">
        {[['1', 'Type or paste', 'One row = one person of a school. Paste from Excel with its heading row and columns match by name. More people in one school? Press “+ Contact”.'],
          ['2', 'Press Save', 'Only School Name is compulsory. Contact, Lead Status and Tags are optional.'],
          ['3', 'IDs come automatically', 'Green School ID & Contact ID appear. To correct a saved row, just type in it and Save again.']].map(([n, t, d]) => (
          <div key={n} className="flex gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-card)] p-2.5">
            <span className="h-6 w-6 shrink-0 rounded-full bg-[#e94560] text-white text-xs font-bold flex items-center justify-center">{n}</span>
            <div><div className="font-semibold text-[var(--text-primary)]">{t}</div><div className="text-xs text-[var(--text-muted)]">{d}</div></div>
          </div>
        ))}
      </div>
      )}
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--text-secondary)]">
        <span><b>{pending.length}</b> ready to save</span>
        <span className="text-emerald-600"><b>{savedCount}</b> saved</span>
        {errCount > 0 && <span className="text-red-500"><b>{errCount}</b> need fixing</span>}
        {flagged.size > 0 && (
          <span className="inline-flex flex-wrap items-center gap-2 rounded-md bg-orange-500/10 border border-orange-400/50 px-2 py-0.5" data-testid="dup-bar">
            <Copy className="h-3.5 w-3.5 text-orange-500" />
            <b className="text-orange-600">{flagged.size}</b> <span className="text-orange-600">duplicate / already-in-CRM rows</span>
            <label className="inline-flex items-center gap-1 cursor-pointer text-[var(--text-secondary)]">
              <input type="checkbox" checked={dupOnly} onChange={e => setDupOnly(e.target.checked)} data-testid="dup-only" /> show only these
            </label>
            {repeatRows.length > 0 && (
              <button type="button" onClick={() => dropRows(repeatRows, 'repeated row(s)')} className="underline text-[#e94560] font-medium" data-testid="dup-remove">
                Remove {repeatRows.length} repeated
              </button>
            )}
            {crmRows.length > 0 && (
              <button type="button" onClick={() => dropRows(crmRows, 'row(s) already in CRM')} className="underline text-[#e94560] font-medium">
                Remove {crmRows.length} already in CRM
              </button>
            )}
          </span>
        )}
        {help && <span className="text-[var(--text-muted)]">Keys: Enter/↓ next row · Tab/→ next column · Ctrl+S save · Same School Name + City = same school (no duplicate)</span>}
      </div>

      <div className="grid xl:grid-cols-2 gap-2">
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-card)] px-3 py-1.5 text-sm whitespace-nowrap" data-testid="data-entry-open">
        <FolderOpen className="h-4 w-4 text-[#e94560]" />
        <span className="font-semibold text-[var(--text-primary)]">Edit existing:</span>
        <input value={findQ} onChange={e => setFindQ(e.target.value)} onKeyDown={e => e.key === 'Enter' && loadExisting()}
          placeholder="School name or city (blank = all)" title="Rows open here with their IDs — change any cell, then Save"
          className="h-8 flex-1 min-w-[120px] px-2 rounded-md bg-[var(--bg-primary)] border border-[var(--border-color)] text-[var(--text-primary)]" />
        <label className="inline-flex items-center gap-1 text-xs text-amber-600 font-medium cursor-pointer" title="Schools with a blank address, city, state, pincode, phone or no contact person">
          <input type="checkbox" checked={onlyInc} onChange={e => setOnlyInc(e.target.checked)} />
          <AlertTriangle className="h-3.5 w-3.5" /> Incomplete only{incTotal != null ? ` (${incTotal})` : ''}
        </label>
        <button type="button" onClick={() => loadExisting()} disabled={loading} className="h-8 px-3 rounded-md bg-[#e94560] text-white font-medium disabled:opacity-50">
          {loading ? 'Loading…' : 'Load'}
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-card)] px-3 py-1.5 text-sm whitespace-nowrap" data-testid="data-entry-bulk"
        title="Tick rows with the checkbox on the left to apply only to those. Tags are added, never removed.">
        <span className="font-semibold text-[var(--text-primary)]">Set for many:</span>
        <select value={bulk.status} onChange={e => setBulk(b => ({ ...b, status: e.target.value }))}
          className="h-8 px-2 rounded-md bg-[var(--bg-primary)] border border-[var(--border-color)] text-[var(--text-primary)]">
          <option value="">Lead Status…</option>
          {STATUSES.map(([id, l]) => <option key={id} value={id}>{l}</option>)}
        </select>
        <input value={bulk.tags} onChange={e => setBulk(b => ({ ...b, tags: e.target.value }))} placeholder="Tags — click to choose many"
          onFocus={e => openTags(e, 'bulk')} onBlur={() => setTagMenu(null)}
          className="h-8 flex-1 min-w-[120px] px-2 rounded-md bg-[var(--bg-primary)] border border-[var(--border-color)] text-[var(--text-primary)]" />
        <button type="button" onClick={applyBulk} className="h-8 px-3 rounded-md bg-emerald-600 text-white font-medium">
          Apply to {sel.size ? `${targets.length} ticked` : `all ${targets.length}`} row{targets.length === 1 ? '' : 's'}
        </button>
      </div>
      </div>

      {tagMenu && (
        <div style={{ position: 'fixed', left: tagMenu.left, top: tagMenu.top, zIndex: 60 }} onMouseDown={e => e.preventDefault()}
          className="w-64 max-h-64 overflow-auto rounded-lg border border-[var(--border-color)] bg-[var(--bg-card)] shadow-xl p-1 text-sm">
          {menuTags.length === 0 && (
            <div className="px-2 py-2 text-xs text-[var(--text-muted)]">{menuWord ? `New tag “${menuWord}” will be created on Save. Use a comma for the next tag.` : 'No tags yet — type a name; it is created on Save.'}</div>
          )}
          {menuTags.map(t => {
            const on = hasTag(menuValue, t);
            return (
              <button key={t} type="button" onClick={() => pickTag(t)}
                className={`w-full flex items-center gap-2 px-2 py-1.5 rounded-md text-left hover:bg-[var(--bg-hover)] ${on ? 'text-[#e94560] font-medium' : 'text-[var(--text-primary)]'}`}>
                <span className={`h-4 w-4 shrink-0 rounded border flex items-center justify-center ${on ? 'bg-[#e94560] border-[#e94560]' : 'border-[var(--border-color)]'}`}>{on && <Check className="h-3 w-3 text-white" />}</span>
                {t}
              </button>
            );
          })}
        </div>
      )}

      <datalist id="de-cat">{cats.map(c => <option key={c} value={c} />)}</datalist>
      <div onScroll={() => tagMenu && tagMenu.r !== 'bulk' && setTagMenu(null)} className="overflow-auto border border-[var(--border-color)] rounded-lg max-h-[calc(100vh-250px)] min-h-[320px]">
        <table data-nocopy className="text-sm border-collapse" style={{ minWidth: COLS.reduce((a, c) => a + c.w, 200) }}>
          <thead className="sticky top-0 z-10">
            <tr>
              <th className="sticky left-0 z-20 bg-[var(--bg-card)] border border-[var(--border-color)]" />
              <th colSpan={10} className="px-2 py-1 text-left text-xs font-bold tracking-wide border border-[var(--border-color)] bg-blue-100 text-blue-700">SCHOOL DETAILS</th>
              <th colSpan={5} className="px-2 py-1 text-left text-xs font-bold tracking-wide border border-[var(--border-color)] bg-purple-100 text-purple-700">CONTACT PERSON (optional)</th>
              <th colSpan={2} className="px-2 py-1 text-left text-xs font-bold tracking-wide border border-[var(--border-color)] bg-amber-100 text-amber-700">FOLLOW-UP (optional)</th>
              <th className="bg-[var(--bg-card)] border border-[var(--border-color)]" />
            </tr>
            <tr>
              <th className="sticky left-0 z-20 w-10 bg-[var(--bg-card)] border border-[var(--border-color)] text-[var(--text-muted)] text-xs">
                <input type="checkbox" title="Tick all filled rows" checked={filled.length > 0 && filled.every(i => sel.has(i))}
                  onChange={e => setSel(e.target.checked ? new Set(filled) : new Set())} />
              </th>
              {COLS.map(c => (
                <th key={c.key} style={{ minWidth: c.w }}
                  className={`px-2 py-2 text-left text-xs font-semibold border border-[var(--border-color)] whitespace-nowrap ${c.auto ? 'bg-emerald-500/15 text-emerald-600' : 'bg-[var(--bg-card)] text-[var(--text-primary)]'}`}>
                  {c.label}{c.auto && <span className="ml-1 font-normal opacity-70">(auto)</span>}
                </th>
              ))}
              <th className="px-2 py-2 text-left text-xs font-semibold border border-[var(--border-color)] bg-[var(--bg-card)] text-[var(--text-primary)] min-w-[200px]">Result</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => {
              const saved = !!row.school_id && !row._dirty;
              const twinRow = r > 0 && sameSchool(row, rows[r - 1]);       // 2nd, 3rd… contact of the school above
              const dup = dupMsg(r);
              if (dupOnly && !dup) return null;
              return (
                <tr key={r} title={dup || undefined} className={`${row._err ? 'bg-red-500/10' : dup ? (repeats[r] ? 'bg-orange-400/25' : 'bg-orange-400/10') : saved ? 'bg-emerald-500/5' : ''} ${!twinRow && r > 0 && hasData(row) ? 'border-t-2 border-t-[var(--text-muted)]' : ''}`}>
                  <td className="sticky left-0 z-[5] bg-[var(--bg-card)] border border-[var(--border-color)] text-center text-xs text-[var(--text-muted)] px-1 whitespace-nowrap">
                    <label className="inline-flex items-center gap-1 cursor-pointer"><input type="checkbox" checked={sel.has(r)} onChange={() => toggleSel(r)} />{r + 1}</label>
                  </td>
                  {COLS.map(col => {
                    if (col.auto) {
                      return (
                        <td key={col.key} className="px-2 border border-[var(--border-color)] font-mono text-xs whitespace-nowrap bg-emerald-500/5">
                          {twinRow && col.key === 'school_id'
                            ? <span className="text-[var(--text-muted)] font-sans">↳ same school</span>
                            : row[col.key]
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
                        className={`p-0 border border-[var(--border-color)] ${bad !== true ? 'bg-amber-400/25' : need ? 'bg-red-500/20' : twinRow && SCHOOL_CELLS.includes(col.key) ? 'bg-blue-500/5 opacity-60' : ''}`}>
                        {col.type === 'select' ? (
                          <select ref={el => { refs.current[`${r}:${c}`] = el; }} value={normStatus(row.status)}
                            onChange={e => setCell(r, 'status', e.target.value)} onKeyDown={e => onKey(e, r, c)}
                            className={`w-full h-9 px-1 bg-transparent outline-none focus:ring-2 focus:ring-inset focus:ring-[#e94560] font-medium ${STATUS_TINT[normStatus(row.status)] || 'text-[var(--text-muted)]'}`}>
                            <option value="">—</option>
                            {STATUSES.map(([id, l]) => <option key={id} value={id}>{l}</option>)}
                          </select>
                        ) : (
                        <input
                          ref={el => { refs.current[`${r}:${c}`] = el; }}
                          value={row[col.key] || ''} list={col.list}
                          onFocus={col.type === 'tags' ? (e => openTags(e, r)) : undefined}
                          onBlur={col.type === 'tags' ? (() => setTagMenu(null)) : undefined}
                          placeholder={r === 0 ? col.eg : undefined}
                          onChange={e => setCell(r, col.key, e.target.value)}
                          onKeyDown={e => onKey(e, r, c)} onPaste={e => onPaste(e, r, c)}
                          className="w-full h-9 px-2 bg-transparent text-[var(--text-primary)] placeholder:text-[var(--text-muted)] placeholder:opacity-50 outline-none focus:ring-2 focus:ring-inset focus:ring-[#e94560]"
                        />
                        )}
                      </td>
                    );
                  })}
                  <td className={`px-2 border border-[var(--border-color)] text-xs whitespace-nowrap ${row._err ? 'text-red-500' : 'text-emerald-600'}`}>
                    {row._err ? `⚠ ${row._err}` : saved ? <span className={/^(Missing|Recheck)/.test(String(row._status || '')) ? 'text-amber-600' : ''}>{/^(Missing|Recheck)/.test(String(row._status || '')) ? '⚠' : '✓'} {row._status || 'Saved'}</span> : row._dirty ? <span className="text-amber-600">Edited — press Save</span> : hasData(row) ? <span className="text-[var(--text-muted)]">Not saved yet</span> : ''}
                    {dup && <span className="ml-2 font-medium text-orange-600">⧉ {dup}</span>}
                    {hasData(row) && (
                      <button type="button" onClick={() => addContactRow(r)} data-testid={`add-contact-${r}`}
                        title="Add another contact person for this same school"
                        className="ml-2 inline-flex items-center gap-1 align-middle rounded border border-purple-400/60 px-1.5 py-0.5 text-purple-600 hover:bg-purple-500/10">
                        <UserPlus className="h-3 w-3" /> Contact
                      </button>
                    )}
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
    </AdminLayout>
  );
}
