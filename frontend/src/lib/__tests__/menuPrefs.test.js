import { applyMenuPrefs, loadMenuPrefs, saveMenuPrefs, QUICK_MENU_LABEL } from '../menuPrefs';
import { settingsApi } from '../api';

jest.mock('../api', () => ({ settingsApi: { getMenuLayout: jest.fn(), saveMenuLayout: jest.fn() } }));

const groups = [
  { label: null, items: [{ path: '/dashboard' }] },
  { label: 'CRM & Schools', items: [{ path: '/leads' }, { path: '/calls' }] },
  { label: 'Reports', items: [{ path: '/mis-reports' }] },
];
const P = (o) => ({ order: [], hiddenSections: [], hiddenItems: [], pinned: [], ...o });

test('no layout keeps the standard menu', () => {
  expect(applyMenuPrefs(groups, P({}))).toEqual(groups);
});

test('order, hidden sections and hidden screens apply; emptied sections drop', () => {
  const out = applyMenuPrefs(groups, P({ order: ['Reports', 'Main'], hiddenSections: ['Main'], hiddenItems: ['/calls'] }));
  expect(out.map((g) => g.label)).toEqual(['Reports', 'CRM & Schools']);
  expect(out[1].items.map((i) => i.path)).toEqual(['/leads']);
});

test('Quick menu comes first and only holds screens this user can open', () => {
  const out = applyMenuPrefs(groups, P({ pinned: ['/mis-reports', '/payroll', '/leads'] }));
  expect(out[0].label).toBe(null); // Dashboard stays on top, above the Quick menu
  expect(out[1].label).toBe(QUICK_MENU_LABEL);
  expect(out[1].items.map((i) => i.path)).toEqual(['/mis-reports', '/leads']);
});

test('save goes to the server and rolls back when refused', async () => {
  settingsApi.saveMenuLayout.mockResolvedValueOnce({ data: P({ pinned: ['/leads'] }) });
  await saveMenuPrefs(P({ pinned: ['/leads'] }));
  expect(loadMenuPrefs().pinned).toEqual(['/leads']);
  settingsApi.saveMenuLayout.mockRejectedValueOnce(new Error('403'));
  await expect(saveMenuPrefs(P({ pinned: ['/calls'] }))).rejects.toThrow();
  expect(loadMenuPrefs().pinned).toEqual(['/leads']);
});


test('a person\'s own Quick menu replaces the company one, in their order', () => {
  const groups = [
    { label: null, items: [{ path: '/dashboard', label: 'Dashboard' }] },
    { label: 'CRM', items: [{ path: '/leads', label: 'Leads' }, { path: '/calls', label: 'Calls' }] },
  ];
  const company = { order: [], hiddenSections: [], hiddenItems: [], pinned: ['/dashboard'] };
  const mineOut = applyMenuPrefs(groups, company, ['/calls', '/nope', '/leads']);
  expect(mineOut[1].label).toBe('My quick menu');
  expect(mineOut[1].items.map((i) => i.path)).toEqual(['/calls', '/leads']);
  const fallback = applyMenuPrefs(groups, company, []);
  expect(fallback[1].label).toBe(QUICK_MENU_LABEL);
  expect(fallback[1].items.map((i) => i.path)).toEqual(['/dashboard']);
});
