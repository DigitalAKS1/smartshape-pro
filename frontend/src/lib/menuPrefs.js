import { useEffect, useState } from 'react';
import { settingsApi } from './api';

// The company menu layout — ONE for everyone, set by an admin on the Widgets
// page and stored on the server (settings type "menu_layout"): section order,
// sections / screens hidden from the sidebar, and the Quick menu. A copy is
// kept in the browser so the sidebar draws instantly; the server copy wins.
const EVT = 'ss-menu-prefs';
const CACHE = 'ss_menu_layout';
const EMPTY = { order: [], hiddenSections: [], hiddenItems: [], pinned: [] };
export const QUICK_MENU_LABEL = 'Quick menu';
export const MY_QUICK_MENU_LABEL = 'My quick menu';
export const QUICK_MAX = 12;
// Each person's own Quick menu (server: /settings/my-quick-menu). When it is
// empty the company Quick menu above is shown instead.
const MINE_CACHE = 'ss_my_quick_menu';

const clean = (d) => ({ order: d?.order || [], hiddenSections: d?.hiddenSections || [], hiddenItems: d?.hiddenItems || [], pinned: d?.pinned || [] });

let current = (() => {
  try { return clean(JSON.parse(localStorage.getItem(CACHE)) || EMPTY); } catch { return { ...EMPTY }; }
})();
let fetched = null;
let mine = (() => {
  try { const v = JSON.parse(localStorage.getItem(MINE_CACHE)); return Array.isArray(v) ? v : []; } catch { return []; }
})();
let mineFetched = null;
const publishMine = (list) => {
  mine = Array.isArray(list) ? list : [];
  try { localStorage.setItem(MINE_CACHE, JSON.stringify(mine)); } catch { /* ignore */ }
  window.dispatchEvent(new Event(EVT));
};
export const loadMyQuickMenu = () => mine;

/** Fetch this person's own Quick menu once per page load (again with force). */
export function refreshMyQuickMenu(force = false) {
  if (!mineFetched || force) {
    mineFetched = settingsApi.getMyQuickMenu().then((r) => publishMine(r.data?.pinned)).catch(() => {});
  }
  return mineFetched;
}

/** Anyone — saves their own Quick menu. Rolls back if the server refuses. */
export async function saveMyQuickMenu(list) {
  const before = mine;
  publishMine(list);
  try { const r = await settingsApi.saveMyQuickMenu({ pinned: list }); publishMine(r.data?.pinned); }
  catch (e) { publishMine(before); throw e; }
}


const publish = (next) => {
  current = clean(next);
  try { localStorage.setItem(CACHE, JSON.stringify(current)); } catch { /* storage full / private mode */ }
  window.dispatchEvent(new Event(EVT));
};

export const loadMenuPrefs = () => current;

/** Fetch the company layout once per page load (again with force). */
export function refreshMenuPrefs(force = false) {
  if (!fetched || force) {
    fetched = settingsApi.getMenuLayout().then((r) => publish(r.data)).catch(() => {});
  }
  return fetched;
}

/** Admin only — saves for everyone. Rolls back if the server refuses. */
export async function saveMenuPrefs(next) {
  const before = current;
  publish(next);
  try { const r = await settingsApi.saveMenuLayout(clean(next)); publish(r.data); }
  catch (e) { publish(before); throw e; }
}

export const resetMenuPrefs = () => saveMenuPrefs(EMPTY);

export const sectionKey = (g) => g.label || 'Main';

/** Order sections by the saved order (new sections keep their place at the end). */
export function orderGroups(groups, prefs) {
  const pos = new Map(prefs.order.map((k, i) => [k, i]));
  return groups
    .map((g, i) => ({ g, i }))
    .sort((a, b) => (pos.get(sectionKey(a.g)) ?? 1000 + a.i) - (pos.get(sectionKey(b.g)) ?? 1000 + b.i))
    .map((x) => x.g);
}

/**
 * The sidebar as the company arranged it: Quick menu first (only screens this
 * user may open), then ordered sections with hidden sections/screens removed.
 */
export function applyMenuPrefs(groups, prefs, own = []) {
  const byPath = new Map(groups.flatMap((g) => g.items.map((it) => [it.path, it])));
  const ownQuick = (own || []).map((p) => byPath.get(p)).filter(Boolean);
  const quick = ownQuick.length ? ownQuick : prefs.pinned.map((p) => byPath.get(p)).filter(Boolean);
  const label = ownQuick.length ? MY_QUICK_MENU_LABEL : QUICK_MENU_LABEL;
  const rest = orderGroups(groups, prefs)
    .filter((g) => !prefs.hiddenSections.includes(sectionKey(g)))
    .map((g) => ({ ...g, items: g.items.filter((it) => !prefs.hiddenItems.includes(it.path)) }))
    .filter((g) => g.items.length);
  if (!quick.length) return rest;
  // The untitled top group (Dashboard) stays first, so it never reads as part of the Quick menu.
  const lead = rest.length && !rest[0].label ? [rest[0]] : [];
  return [...lead, { label, items: quick.map((it) => ({ ...it })) }, ...rest.slice(lead.length)];
}

/** Re-render when the layout changes (this tab, another tab, or the server). */
export function useMenuPrefsVersion() {
  const [v, setV] = useState(0);
  useEffect(() => {
    const bump = () => setV((x) => x + 1);
    window.addEventListener(EVT, bump);
    refreshMenuPrefs();
    refreshMyQuickMenu();
    return () => window.removeEventListener(EVT, bump);
  }, []);
  return v;
}
