import React, { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2 } from 'lucide-react';
import { toast } from 'sonner';
import { dataEntry } from '../../lib/api';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription } from '../ui/dialog';

const LABEL = { phone: 'School Phone', address: 'Address', city: 'City', state: 'State', pincode: 'Pincode' };

/**
 * Some school details are filled by the system from other records (a quotation,
 * a lead, a contact's mobile). Until a person confirms them the school carries
 * `needs_recheck`: this shows a banner, and a pop-up the first time the school is
 * opened in a session — "recheck before use".
 */
export default function RecheckNotice({ school, onDone }) {
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const sid = school?.school_id;
  const need = !!school?.needs_recheck;
  const filled = Object.entries(school?.auto_filled || {}).filter(([f]) => LABEL[f]);

  useEffect(() => {
    if (!need || !sid) return;
    let seen = false;
    try { seen = sessionStorage.getItem(`recheck:${sid}`) === '1'; } catch { /* ignore */ }
    if (!seen) {
      setOpen(true);
      try { sessionStorage.setItem(`recheck:${sid}`, '1'); } catch { /* ignore */ }
    }
  }, [need, sid]);

  if (!need) return null;

  const confirm = async () => {
    setSaving(true);
    try {
      await dataEntry.markVerified(sid);
      toast.success('Marked as checked');
      setOpen(false);
      onDone?.();
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Could not save');
    } finally { setSaving(false); }
  };

  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-amber-400/60 bg-amber-400/10 px-3 py-2 text-sm" data-testid="recheck-banner">
        <AlertTriangle className="h-4 w-4 text-amber-500 shrink-0" />
        <span className="text-[var(--text-primary)]">
          <b>Recheck before use:</b> {filled.length ? filled.map(([f]) => LABEL[f]).join(', ') : 'some details'} of this school were filled automatically.
        </span>
        <button type="button" onClick={() => setOpen(true)} className="ml-auto h-8 px-3 rounded-md bg-amber-500 text-white text-sm font-medium" data-testid="recheck-open">
          Recheck now
        </button>
      </div>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="bg-[var(--bg-card)] border-[var(--border-color)] max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-[var(--text-primary)]">
              <AlertTriangle className="h-5 w-5 text-amber-500" /> Please recheck before use
            </DialogTitle>
            <DialogDescription className="text-[var(--text-secondary)]">
              These details were filled automatically from other records. They may be a person's mobile or an old address — confirm with the school before you call, post or quote.
            </DialogDescription>
          </DialogHeader>
          <div className="rounded-lg border border-[var(--border-color)] divide-y divide-[var(--border-color)] text-sm">
            {filled.length === 0 && <div className="px-3 py-2 text-[var(--text-muted)]">Details were filled automatically.</div>}
            {filled.map(([f, src]) => (
              <div key={f} className="px-3 py-2">
                <div className="flex justify-between gap-3">
                  <span className="font-medium text-[var(--text-primary)]">{LABEL[f]}</span>
                  <span className="text-xs text-amber-600 whitespace-nowrap">from {src}</span>
                </div>
                <div className="text-[var(--text-secondary)] whitespace-pre-line break-words">{String(school[f] || '—')}</div>
              </div>
            ))}
          </div>
          <p className="text-xs text-[var(--text-muted)]">Something wrong? Close this, press <b>Edit</b> on the school, correct it, then come back and confirm.</p>
          <DialogFooter className="gap-2">
            <button type="button" onClick={() => setOpen(false)} className="h-9 px-3 rounded-lg border border-[var(--border-color)] text-sm text-[var(--text-secondary)]">
              I'll check later
            </button>
            <button type="button" onClick={confirm} disabled={saving} data-testid="recheck-confirm"
              className="inline-flex items-center gap-1.5 h-9 px-4 rounded-lg bg-emerald-600 text-white text-sm font-semibold disabled:opacity-50">
              <CheckCircle2 className="h-4 w-4" /> {saving ? 'Saving…' : 'I checked — all correct'}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
