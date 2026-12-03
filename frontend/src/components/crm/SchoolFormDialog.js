import React from 'react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '../ui/dialog';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import { Label } from '../ui/label';
import { useTheme } from '../../contexts/ThemeContext';
import { toast } from 'sonner';
import { BUDGET_RANGES } from '../../lib/crmConstants';
import useSchoolTypes from '../../hooks/useSchoolTypes';
import useLookup from '../../hooks/useLookup';
import AddressFields from './AddressFields';
import OwnerDeleteButton from '../common/OwnerDeleteButton';

export default function SchoolFormDialog({
  open, onOpenChange,
  editSchool, setEditSchool,
  editSchoolForm, setEditSchoolForm,
  groupsList, designationsList,
  tagsList = [],
  handleSaveSchool,
  onCascadeDeleted,
}) {
  const { isDark } = useTheme();
  const schoolTypeOptions = useSchoolTypes();
  const schoolCategories = useLookup('school_category');
  const inputCls = 'bg-[var(--bg-primary)] border-[var(--border-color)] text-[var(--text-primary)]';
  const textPri = 'text-[var(--text-primary)]';
  const textSec = 'text-[var(--text-secondary)]';
  const textMuted = 'text-[var(--text-muted)]';
  const dlgCls = isDark ? 'bg-[var(--bg-card)] border-[var(--border-color)] text-[var(--text-primary)]' : 'bg-white border-[var(--border-color)] text-[var(--text-primary)]';

  const f = editSchoolForm;
  // Numbers as people really type them: 98765 43210, 09876543210, +91 98765 43210
  // (10 to 13 digits; foreign numbers up to 15). A landline carries its STD code.
  const digitCount = (v) => String(v || '').replace(/\D/g, '').length;
  const isPhone = (v) => /^[0-9+\-\s()]+$/.test(v) && digitCount(v) >= 10 && digitCount(v) <= 15;
  const isLandline = (v) => /^[0-9+\-\s()]+$/.test(v) && digitCount(v) >= 8 && digitCount(v) <= 13;
  // People of the school. The first one is the main contact and is mirrored into
  // primary_contact_name / designation, so older screens keep working.
  const people = (f.contacts && f.contacts.length) ? f.contacts : [{ name: f.primary_contact_name || '', designation: f.designation || '', phone: '', email: '' }];
  const setPeople = (list) => setEditSchoolForm({
    ...editSchoolForm, contacts: list,
    primary_contact_name: (list[0] && list[0].name) || '', designation: (list[0] && list[0].designation) || '',
  });
  const setPerson = (i, key, value) => setPeople(people.map((p, j) => (j === i ? { ...p, [key]: value } : p)));
  // Save with lightweight validation — blocks only on clearly malformed input
  const handleValidatedSave = () => {
    if (!f.school_name || !f.school_name.trim()) { toast.error('School name is required'); return; }
    if (f.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(f.email)) { toast.error('Email looks invalid'); return; }
    if (f.phone && !isPhone(f.phone)) { toast.error('Mobile should have 10 digits (a leading 0 or +91 is fine)'); return; }
    if (f.landline && !isLandline(f.landline)) { toast.error('Landline should be the number with its STD code, e.g. 011-23456789'); return; }
    if (f.alternate_contact && !isPhone(f.alternate_contact) && !isLandline(f.alternate_contact)) { toast.error('Alternate phone looks invalid'); return; }
    const badPerson = (f.contacts || []).find(p => (p.phone && !isPhone(p.phone)) || (p.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(p.email)));
    if (badPerson) { toast.error(`Check the mobile / e-mail of ${badPerson.name || 'a contact'}`); return; }
    if ((f.contacts || []).some(p => !p.name && (p.phone || p.email))) { toast.error('Give a name to every contact that has a mobile or e-mail'); return; }
    if (f.pincode && !/^[1-9][0-9]{5}$/.test(String(f.pincode))) { toast.error('Pincode must be 6 digits'); return; }
    if (f.website && !/^https?:\/\/.+/.test(f.website)) { toast.error('Website must start with http:// or https://'); return; }
    if (!f.phone && !f.email && !f.landline && !(f.contacts || []).some(p => p.phone || p.email)) { toast.error('Add at least one phone or e-mail — a school with none is unreachable'); return; }
    handleSaveSchool();
  };

  return (
    <Dialog open={open} onOpenChange={(v) => { onOpenChange(v); if (!v) setEditSchool(null); }}>
      <DialogContent className={`${dlgCls} w-[calc(100vw-1rem)] sm:max-w-lg max-h-[88dvh] overflow-y-auto`}>
        <DialogHeader><DialogTitle className={textPri}>{editSchool ? 'Edit School' : 'Add School'}</DialogTitle></DialogHeader>
        <div className="space-y-3 py-2">
          <div>
            <Label className={`${textSec} text-xs`}>School Name *</Label>
            <Input value={editSchoolForm.school_name || ''} onChange={e => setEditSchoolForm({...editSchoolForm, school_name: e.target.value})} className={inputCls} data-testid="school-name-input" />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <Label className={`${textSec} text-xs`}>Group / Trust</Label>
              <select value={editSchoolForm.group_id || ''} onChange={e => setEditSchoolForm({...editSchoolForm, group_id: e.target.value})} className={`w-full h-10 px-3 rounded-md text-sm ${inputCls}`} data-testid="school-group-select">
                <option value="">{groupsList.length ? '-- Select Group --' : 'No groups defined'}</option>
                {groupsList.map(g => <option key={g.group_id} value={g.group_id}>{g.group_name}</option>)}
              </select>
            </div>
            <div>
              <Label className={`${textSec} text-xs`}>Email</Label>
              <Input type="email" value={editSchoolForm.email || ''} onChange={e => setEditSchoolForm({...editSchoolForm, email: e.target.value})} className={inputCls} data-testid="school-email-input" />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <Label className={`${textSec} text-xs`}>Type</Label>
              <select value={editSchoolForm.school_type || 'CBSE'} onChange={e => setEditSchoolForm({...editSchoolForm, school_type: e.target.value})} className={`w-full h-10 px-3 rounded-md text-sm ${inputCls}`} data-testid="school-type-select">
                {schoolTypeOptions.map(t => <option key={t} value={t}>{t}</option>)}
              </select>
            </div>
            <div>
              <Label className={`${textSec} text-xs`}>Category</Label>
              <select value={editSchoolForm.school_category || ''} onChange={e => setEditSchoolForm({...editSchoolForm, school_category: e.target.value})} className={`w-full h-10 px-3 rounded-md text-sm ${inputCls}`} data-testid="school-category-select">
                <option value="">—</option>
                {/* Keep a value that is no longer in the active list selectable, so editing never silently blanks it. */}
                {editSchoolForm.school_category && !schoolCategories.activeItems.some(c => c.name === editSchoolForm.school_category) && (
                  <option value={editSchoolForm.school_category}>{editSchoolForm.school_category}</option>
                )}
                {schoolCategories.activeItems.map(c => <option key={c.value} value={c.name}>{c.name}</option>)}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <Label className={`${textSec} text-xs`}>Mobile</Label>
              <Input type="tel" value={editSchoolForm.phone || ''} onChange={e => setEditSchoolForm({...editSchoolForm, phone: e.target.value})} placeholder="9876543210 or +91 98765 43210" className={inputCls} data-testid="school-phone-input" />
            </div>
            <div>
              <Label className={`${textSec} text-xs`}>Landline (with STD code)</Label>
              <Input type="tel" value={editSchoolForm.landline || ''} onChange={e => setEditSchoolForm({...editSchoolForm, landline: e.target.value})} placeholder="011-23456789" className={inputCls} data-testid="school-landline-input" />
            </div>
          </div>
          <p className={`text-[11px] ${textMuted} -mt-2`}>Type the number as you have it — a leading 0 or +91 (11 to 13 digits) is accepted.</p>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div><Label className={`${textSec} text-xs`}>Alternate Phone</Label><Input value={editSchoolForm.alternate_contact || ''} onChange={e => setEditSchoolForm({...editSchoolForm, alternate_contact: e.target.value})} className={inputCls} data-testid="school-alt-phone-input" /></div>
            <div><Label className={`${textSec} text-xs`}>No. of Branches</Label><Input type="number" min="0" value={editSchoolForm.number_of_branches ?? ''} onChange={e => setEditSchoolForm({...editSchoolForm, number_of_branches: e.target.value === '' ? '' : (parseInt(e.target.value) || 0)})} placeholder="e.g. 1" className={inputCls} /></div>
          </div>

          <AddressFields
            pincode={editSchoolForm.pincode} city={editSchoolForm.city} state={editSchoolForm.state}
            onChange={({ pincode, city, state }) => setEditSchoolForm({ ...editSchoolForm, pincode, city, state })}
            inputCls={inputCls}
          />

          <div>
            <Label className={`${textSec} text-xs`}>Address</Label>
            <Input value={editSchoolForm.address || ''} onChange={e => setEditSchoolForm({...editSchoolForm, address: e.target.value})} placeholder="Street, area, landmark…" className={inputCls} data-testid="school-address-input" />
          </div>

          <div>
            <Label className={`${textSec} text-xs`}>Website</Label>
            <Input value={editSchoolForm.website || ''} onChange={e => setEditSchoolForm({...editSchoolForm, website: e.target.value})} placeholder="https://…" className={inputCls} data-testid="school-website-input" />
          </div>

          {/* People of the school — each one is saved as a real Contact of this school */}
          <div className="rounded-lg border border-[var(--border-color)] p-3 space-y-2" data-testid="school-contacts">
            <div className="flex items-center justify-between">
              <span className={`text-sm font-semibold ${textPri}`}>Contact persons</span>
              <button type="button" onClick={() => setPeople([...people, { name: '', designation: '', phone: '', email: '' }])}
                className="text-xs font-medium text-[#e94560] hover:underline" data-testid="school-add-contact">+ Add another contact</button>
            </div>
            {people.map((p, i) => (
              <div key={i} className="grid grid-cols-2 gap-2 items-end">
                <div>
                  <Label className={`${textSec} text-xs`}>{i === 0 ? 'Main contact name' : `Contact ${i + 1} name`}</Label>
                  <Input value={p.name || ''} onChange={e => setPerson(i, 'name', e.target.value)} className={inputCls} data-testid={`school-contact-name-${i}`} />
                </div>
                <div>
                  <Label className={`${textSec} text-xs`}>Role / Designation</Label>
                  <select value={p.designation || ''} onChange={e => setPerson(i, 'designation', e.target.value)} className={`w-full h-10 px-3 rounded-md text-sm ${inputCls}`} data-testid={i === 0 ? 'school-role-select' : undefined}>
                    <option value="">Select</option>
                    {p.designation && !(designationsList || []).some(d => d.name === p.designation) && <option value={p.designation}>{p.designation}</option>}
                    {(designationsList.length ? designationsList.filter(d => d.is_active !== false) : []).map(d => <option key={d.designation_id} value={d.name}>{d.name}</option>)}
                  </select>
                </div>
                <div>
                  <Label className={`${textSec} text-xs`}>Mobile</Label>
                  <Input type="tel" value={p.phone || ''} onChange={e => setPerson(i, 'phone', e.target.value)} placeholder="9876543210" className={inputCls} />
                </div>
                <div className="flex gap-2 items-end">
                  <div className="flex-1 min-w-0">
                    <Label className={`${textSec} text-xs`}>E-mail</Label>
                    <Input type="email" value={p.email || ''} onChange={e => setPerson(i, 'email', e.target.value)} className={inputCls} />
                  </div>
                  {people.length > 1 && (
                    <button type="button" onClick={() => setPeople(people.filter((_, j) => j !== i))} title="Remove this contact"
                      className={`h-10 px-2 rounded-md border border-[var(--border-color)] ${textMuted} hover:text-red-500`}>✕</button>
                  )}
                </div>
              </div>
            ))}
            <p className={`text-[11px] ${textMuted}`}>
              {editSchool
                ? 'Names you add here are saved to this school\'s Contacts. To change or remove an existing person, use the Contacts tab.'
                : 'Everyone you add here is saved under this school\'s Contacts automatically — no need to add them again.'}
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <Label className={`${textSec} text-xs`}>Strength (students)</Label>
              <Input type="number" min="0" value={editSchoolForm.school_strength || ''} onChange={e => setEditSchoolForm({...editSchoolForm, school_strength: e.target.value === '' ? '' : (parseInt(e.target.value) || 0)})} placeholder="e.g. 1200" className={inputCls} data-testid="school-strength-input" />
            </div>
            <div>
              <Label className={`${textSec} text-xs`}>Annual Budget</Label>
              <select value={editSchoolForm.annual_budget_range || ''} onChange={e => setEditSchoolForm({...editSchoolForm, annual_budget_range: e.target.value})} className={`w-full h-10 px-3 rounded-md text-sm ${inputCls}`} data-testid="school-budget-select">
                <option value="">Not set</option>
                {BUDGET_RANGES.map(b => <option key={b} value={b}>{b}</option>)}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <Label className={`${textSec} text-xs`}>Existing Vendor</Label>
              <Input value={editSchoolForm.existing_vendor || ''} onChange={e => setEditSchoolForm({...editSchoolForm, existing_vendor: e.target.value})} placeholder="Current supplier, if any" className={inputCls} />
            </div>
            <div>
              <Label className={`${textSec} text-xs`}>GSTIN</Label>
              <Input value={editSchoolForm.gstin || ''} onChange={e => setEditSchoolForm({...editSchoolForm, gstin: e.target.value.toUpperCase()})} placeholder="e.g. 27ABCDE1234F1Z5" maxLength={15} className={inputCls} data-testid="school-gstin-input" />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <Label className={`${textSec} text-xs`}>LinkedIn URL</Label>
              <Input value={editSchoolForm.linkedin_url || ''} onChange={e => setEditSchoolForm({...editSchoolForm, linkedin_url: e.target.value})} placeholder="https://linkedin.com/in/..." className={inputCls} />
            </div>
            <div>
              <Label className={`${textSec} text-xs`}>Instagram ID / URL</Label>
              <Input value={editSchoolForm.instagram_url || ''} onChange={e => setEditSchoolForm({...editSchoolForm, instagram_url: e.target.value})} placeholder="@handle or https://instagram.com/..." className={inputCls} />
            </div>
          </div>

          {/* Tags. Schools could only ever be tagged in BULK, from the Schools
              tab — so tagging one school meant selecting exactly one checkbox,
              and nothing anywhere rendered the result. Same chip control as
              ContactFormDialog; PUT /schools has always honoured tag_ids. */}
          {tagsList.length > 0 && (
            <div>
              <Label className={`${textSec} text-xs`}>Tags</Label>
              <div className="flex flex-wrap gap-1.5 mt-1" data-testid="school-tag-picker">
                {tagsList.map(t => {
                  const sel = (editSchoolForm.tag_ids || []).includes(t.tag_id);
                  return (
                    <button key={t.tag_id} type="button"
                      onClick={() => setEditSchoolForm(prev => ({
                        ...prev,
                        tag_ids: sel ? (prev.tag_ids || []).filter(id => id !== t.tag_id) : [...(prev.tag_ids || []), t.tag_id],
                      }))}
                      className={`flex items-center gap-1 px-2 py-1 rounded-full text-xs border transition-all ${sel ? 'text-white border-transparent' : `${textMuted} border-[var(--border-color)]`}`}
                      style={sel ? { backgroundColor: t.color } : {}}
                      data-testid={`school-tag-${t.tag_id}`}>
                      <span className="w-2 h-2 rounded-full" style={{ backgroundColor: t.color }} />
                      {t.name}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
        <DialogFooter>
          {editSchool && (
            <OwnerDeleteButton
              kind="school"
              id={editSchool.school_id}
              name={editSchool.school_name}
              label="Delete + all data"
              className="mr-auto"
              onDeleted={() => { onOpenChange(false); setEditSchool(null); onCascadeDeleted?.(); }}
            />
          )}
          <Button variant="outline" onClick={() => { onOpenChange(false); setEditSchool(null); }} className="border-[var(--border-color)] text-[var(--text-secondary)]">Cancel</Button>
          <Button onClick={handleValidatedSave} className="bg-[#e94560] hover:bg-[#f05c75] text-white" data-testid="save-school-button">{editSchool ? 'Update School' : 'Add School'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
