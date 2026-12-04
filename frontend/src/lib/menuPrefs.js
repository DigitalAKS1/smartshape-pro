import { useEffect, useState } from 'react';

// Per-user menu layout chosen on the Widgets page: which sidebar sections /
// items are hidden and the order of sections. Kept in the browser, keyed by user.
const EVT = 'ss-menu-prefs';
const keyFor = (user) => `ss_menu_prefs_${user?.id || user?.email || 'me'}`;
const EMPTY = { order: [], hiddenSections: [], hiddenItems: [], pinned: [] };

export function loadMenuPrefs(user) {
  try { return { ...EMPTY, ...(JSON.parse(localStorage.getItem(keyFor(user))) || {}) }; }
  catch { return { ...EMPTY }; }
}

export function saveMenuPrefs(user, prefs) {
  localStorage.setItem(keyFor(user), JSON.stringify(prefs));
  window.dispatchEvent(new Event(EVT));
}

export function resetMenuPrefs(user) {
  localStorage.removeItem(keyFor(user));
  window.dispatchEvent(new Event(EVT));
}

export const sectionKey = (g) => g.label || 'Main';

/** Order sections by the saved order (new sections keep their place at the end). */
export function orderGroups(groups, prefs) {
  const pos = new Map(prefs.order.map((k, i) => [k, i]));
  return groups
    .map((g, i) => ({ g, i }))
    .sort((a, b) => (pos.get(sectionKey(a.g)) ?? 1000 + a.i) - (pos.get(sectionKey(b.g)) ?? 1000 + b.i))
    .map((x) => x.g);
}

/** The sidebar as the user arranged it: ordered, hidden sections/items removed. */
export function applyMenuPrefs(groups, prefs) {
  return orderGroups(groups, prefs)
    .filter((g) => !prefs.hiddenSections.includes(sectionKey(g)))
    .map((g) => ({ ...g, items: g.items.filter((it) => !prefs.hiddenItems.includes(it.path)) }))
    .filter((g) => g.items.length);
}

/** Re-render when the menu layout changes (any tab / the Widgets page). */
export function useMenuPrefsVersion() {
  const [v, setV] = useState(0);
  useEffect(() => {
    const bump = () => setV((x) => x + 1);
    window.addEventListener(EVT, bump);
    window.addEventListener('storage', bump);
    return () => { window.removeEventListener(EVT, bump); window.removeEventListener('storage', bump); };
  }, []);
  return v;
}
