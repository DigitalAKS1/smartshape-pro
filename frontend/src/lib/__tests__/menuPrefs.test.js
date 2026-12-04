import { applyMenuPrefs, loadMenuPrefs, saveMenuPrefs, resetMenuPrefs } from '../menuPrefs';

const groups = [
  { label: null, items: [{ path: '/dashboard' }] },
  { label: 'CRM & Schools', items: [{ path: '/leads' }, { path: '/calls' }] },
  { label: 'Reports', items: [{ path: '/mis-reports' }] },
];
const user = { id: 'u1' };

test('no prefs keeps the standard menu', () => {
  expect(applyMenuPrefs(groups, loadMenuPrefs({ id: 'none' }))).toEqual(groups);
});

test('order, hidden sections and hidden items apply; emptied sections drop', () => {
  const out = applyMenuPrefs(groups, { order: ['Reports', 'Main'], hiddenSections: ['Main'], hiddenItems: ['/calls'], pinned: [] });
  expect(out.map((g) => g.label)).toEqual(['Reports', 'CRM & Schools']);
  expect(out[1].items.map((i) => i.path)).toEqual(['/leads']);
  const allHidden = applyMenuPrefs(groups, { order: [], hiddenSections: [], hiddenItems: ['/mis-reports'], pinned: [] });
  expect(allHidden.map((g) => g.label)).toEqual([null, 'CRM & Schools']);
});

test('prefs save per user and reset clears them', () => {
  saveMenuPrefs(user, { order: ['Reports'], hiddenSections: [], hiddenItems: [], pinned: ['/leads'] });
  expect(loadMenuPrefs(user).pinned).toEqual(['/leads']);
  expect(loadMenuPrefs({ id: 'u2' }).pinned).toEqual([]);
  resetMenuPrefs(user);
  expect(loadMenuPrefs(user).order).toEqual([]);
});
