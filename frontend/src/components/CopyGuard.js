import { useEffect } from 'react';
import { toast } from 'sonner';
import { useAuth } from '../contexts/AuthContext';

/**
 * Only the admin may copy data OUT of the CRM (to Excel, Google Sheets, WhatsApp…).
 * For everyone else: text on the screen cannot be selected, and copy / cut is
 * refused. Typing and PASTING INTO the app are untouched, and a user can still
 * copy text they are typing in an ordinary form box. Tables and sheets that hold
 * CRM records carry `data-nocopy`, which blocks copying from their cells too.
 *
 * This is a deterrent for normal office use, not encryption: a screenshot or a
 * photo of the screen cannot be prevented by any web page.
 */
export default function CopyGuard() {
  const { user } = useAuth();
  const locked = !!user && user.role !== 'admin';

  useEffect(() => {
    if (!locked) return undefined;
    let last = 0;
    const editable = (el) => !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable);
    const stop = (e) => {
      const el = e.target;
      if (editable(el) && !(el.closest && el.closest('[data-nocopy]'))) return;      // their own typing
      e.preventDefault();
      if (e.clipboardData) e.clipboardData.setData('text/plain', '');
      if (Date.now() - last > 4000) { last = Date.now(); toast.error('Copying data out of the CRM is allowed only for the admin.'); }
    };
    const noDrag = (e) => { if (!editable(e.target)) e.preventDefault(); };
    document.addEventListener('copy', stop, true);
    document.addEventListener('cut', stop, true);
    document.addEventListener('dragstart', noDrag, true);
    const style = document.createElement('style');
    style.setAttribute('data-copy-guard', '1');
    style.textContent = 'body *:not(input):not(textarea):not([contenteditable="true"]) { -webkit-user-select: none !important; user-select: none !important; }';
    document.head.appendChild(style);
    return () => {
      document.removeEventListener('copy', stop, true);
      document.removeEventListener('cut', stop, true);
      document.removeEventListener('dragstart', noDrag, true);
      style.remove();
    };
  }, [locked]);

  return null;
}
