import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { LayoutGrid, Search, X, Star, Eye, EyeOff, ArrowUp, ArrowDown, ArrowLeft, ArrowRight, RotateCcw, Check, SlidersHorizontal, Building2 } from 'lucide-react';
import { buildSidebarGroups, toneFor } from '../components/layouts/AdminNavItems';
import { useAuth } from '../contexts/AuthContext';
import { loadMenuPrefs, saveMenuPrefs, resetMenuPrefs, orderGroups, sectionKey, useMenuPrefsVersion, loadMyQuickMenu, saveMyQuickMenu, QUICK_MAX } from '../lib/menuPrefs';


const toggleIn = (list, v) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

/**
 * Widgets — every sidebar section as a card. Open any screen from here, pin
 * favourites, and (Arrange) reorder / hide sections or single screens. The
 * layout is per user, saved in this browser; access rights are unchanged —
 * only screens the user is allowed to open ever appear.
 */
export default function MenuWidgets() {
  const { user } = useAuth();
  useMenuPrefsVersion();
  const prefs = loadMenuPrefs();
  const isAdmin = user?.role === 'admin';
  const [arranging, setArranging] = useState(false);
  const [q, setQ] = useState('');
  const navigate = useNavigate();
  // Full-screen launcher: close goes back where you came from (or Today); Esc closes too.
  const close = () => (window.history.length > 1 ? navigate(-1) : navigate('/today'));
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape' && !e.target.closest?.('input')) close(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }); // eslint-disable-line react-hooks/exhaustive-deps

  const allGroups = useMemo(() => buildSidebarGroups(user), [user]);
  const groups = orderGroups(allGroups, prefs);
  const tone = (g) => toneFor(g.label);

  const update = (next) => saveMenuPrefs(next).catch(() => toast.error('Could not save the menu — please try again'));
  // Everyone's own Quick menu — the star on every screen
  const mine = loadMyQuickMenu();
  const saveMine = (list) => saveMyQuickMenu(list).catch(() => toast.error('Could not save your Quick menu — please try again'));
  const toggleMine = (path) => {
    if (!mine.includes(path) && mine.length >= QUICK_MAX) { toast.error(`Your Quick menu holds ${QUICK_MAX} screens — remove one first`); return; }
    saveMine(toggleIn(mine, path));
  };
  const moveMine = (path, d) => {
    const list = [...mine]; const i = list.indexOf(path); const j = i + d;
    if (i < 0 || j < 0 || j >= list.length) return;
    [list[i], list[j]] = [list[j], list[i]];
    saveMine(list);
  };

  const move = (key, d) => {
    const order = groups.map(sectionKey);
    const i = order.indexOf(key); const j = i + d;
    if (j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    update({ ...prefs, order });
  };

  const needle = q.trim().toLowerCase();
  const shown = needle
    ? groups.map((g) => ({ ...g, items: g.items.filter((it) => it.label.toLowerCase().includes(needle) || (g.label || '').toLowerCase().includes(needle)) })).filter((g) => g.items.length)
    : groups;

  const byPath = new Map(allGroups.flatMap((g) => g.items.map((it) => [it.path, { it, g }])));
  const pinned = prefs.pinned.map((p) => byPath.get(p)).filter(Boolean);
  const minePinned = mine.map((p) => byPath.get(p)).filter(Boolean);

  const card = 'bg-[var(--bg-card)] border border-[var(--border-color)] rounded-xl';
  const iconBtn = 'h-8 w-8 inline-flex items-center justify-center rounded-lg border border-[var(--border-color)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] disabled:opacity-40';

  return (
    <div className="min-h-screen bg-[var(--bg-primary)]" data-testid="widgets-fullscreen">
      <header className="sticky top-0 z-30 bg-[var(--bg-card)]/95 backdrop-blur border-b border-[var(--border-color)]">
        <div className="max-w-6xl mx-auto h-14 px-4 flex items-center gap-3">
          <Link to="/today" className="flex items-center gap-2 shrink-0" aria-label="SmartShape Pro — Today">
            <span className="w-8 h-8 rounded-lg bg-[var(--accent)] text-white font-bold text-sm flex items-center justify-center">S</span>
            <span className="hidden sm:inline text-[15px] font-bold text-[var(--text-primary)]">SmartShape <span className="text-[var(--accent)]">Pro</span></span>
          </Link>
          <span className="text-[var(--text-muted)]" aria-hidden="true">/</span>
          <span className="text-[15px] font-semibold text-[var(--text-primary)]">Widgets</span>
          <button type="button" onClick={close} aria-label="Close Widgets" title="Close (Esc)" data-testid="widgets-close"
            className="nav-item tone-0 ml-auto h-11 w-11 rounded-full inline-flex items-center justify-center text-[var(--text-secondary)]">
            <X className="nav-ico h-5 w-5" />
          </button>
        </div>
      </header>
      <div className="max-w-6xl mx-auto px-4 py-5 sm:py-7 space-y-5">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-2xl sm:text-3xl font-semibold text-[var(--text-primary)] tracking-tight flex items-center gap-2">
              <LayoutGrid className="h-6 w-6 text-[#e94560]" /> Widgets
            </h1>
            <p className="mt-1 text-sm text-[var(--text-secondary)]">
              {isAdmin
                ? 'Every section of the menu in one place. Star screens for your own Quick menu; Arrange menu sets the menu for everyone.'
                : 'Every section of your menu in one place. Star the screens you use most — they become your own Quick menu.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 h-11 px-3 rounded-lg border border-[var(--border-color)] bg-[var(--bg-card)] w-full sm:w-auto sm:min-w-[220px]">
              <Search className="h-4 w-4 text-[var(--text-muted)]" />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a screen…" aria-label="Find a screen"
                className="flex-1 bg-transparent outline-none text-sm text-[var(--text-primary)]" data-testid="widgets-search" />
              {q && <button type="button" onClick={() => setQ('')} aria-label="Clear search"><X className="h-4 w-4 text-[var(--text-muted)]" /></button>}
            </label>
            {isAdmin && <>
            <button type="button" onClick={() => setArranging((a) => !a)} data-testid="widgets-arrange"
              className={`h-11 px-4 rounded-lg text-sm font-semibold inline-flex items-center gap-2 border ${arranging ? 'bg-[#e94560] border-[#e94560] text-white' : 'bg-[var(--bg-card)] border-[var(--border-color)] text-[var(--text-primary)]'}`}>
              {arranging ? <><Check className="h-4 w-4" /> Done arranging</> : <><SlidersHorizontal className="h-4 w-4" /> Arrange menu</>}
            </button>
            <button type="button" data-testid="widgets-reset"
              onClick={() => { if (window.confirm('Reset the menu to standard for everyone? The Quick menu is cleared too.')) resetMenuPrefs().then(() => toast.success('Menu reset to standard for everyone')).catch(() => toast.error('Could not reset')); }}
              className="h-11 px-3 rounded-lg text-sm border border-[var(--border-color)] bg-[var(--bg-card)] text-[var(--text-secondary)] inline-flex items-center gap-2">
              <RotateCcw className="h-4 w-4" /> Reset
            </button>
            </>}
          </div>
        </div>

        {/* My quick menu — every person arranges their own */}
        <section className={`${card} p-4`} aria-label="My quick menu" data-testid="my-quick-menu">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            <div className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)] mr-auto">My quick menu — top of your sidebar, on every device</div>
            {minePinned.length > 0 && (
              <button type="button" onClick={() => { if (window.confirm('Clear your Quick menu? The company Quick menu will show instead.')) saveMine([]); }}
                className="text-xs text-[var(--text-muted)] hover:text-[#e94560]">Clear mine</button>
            )}
          </div>
          {minePinned.length === 0 ? (
            <p className="text-sm text-[var(--text-secondary)]">
              Tap the <Star className="inline h-3.5 w-3.5 -mt-0.5 fill-[#E9A23B] text-[#E9A23B]" /> next to any screen below to make your own Quick menu (up to {QUICK_MAX}).
              {pinned.length > 0 ? ' Until then you see the company Quick menu.' : ''}
            </p>
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
              {minePinned.map(({ it, g }, i) => {
                const t = tone(g); const Icon = it.icon;
                return (
                  <div key={it.path} className={`nav-item ${t} relative flex flex-col gap-2 p-3 rounded-lg bg-[var(--bg-hover)] text-[var(--text-primary)]`}>
                    <Link to={it.path} className="flex flex-col gap-2">
                      <span className="h-8 w-8 rounded-lg flex items-center justify-center" style={{ background: 'var(--tone-bg)', color: 'var(--tone)' }}>{Icon && <Icon className="h-4 w-4" />}</span>
                      <span className="text-[13px] font-semibold leading-tight">{it.label}</span>
                    </Link>
                    <div className="flex items-center gap-1">
                      <button type="button" aria-label={`Move ${it.label} earlier`} disabled={i === 0} onClick={() => moveMine(it.path, -1)} className="h-6 w-6 rounded border border-[var(--border-color)] inline-flex items-center justify-center text-[var(--text-muted)] disabled:opacity-30"><ArrowLeft className="h-3 w-3" /></button>
                      <button type="button" aria-label={`Move ${it.label} later`} disabled={i === minePinned.length - 1} onClick={() => moveMine(it.path, 1)} className="h-6 w-6 rounded border border-[var(--border-color)] inline-flex items-center justify-center text-[var(--text-muted)] disabled:opacity-30"><ArrowRight className="h-3 w-3" /></button>
                      <button type="button" aria-label={`Remove ${it.label}`} onClick={() => toggleMine(it.path)} className="ml-auto h-6 w-6 inline-flex items-center justify-center text-[var(--text-muted)] hover:text-[#e94560]"><X className="h-3.5 w-3.5" /></button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section className={`${card} p-4`} aria-label="Pinned">
          <div className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-3 flex items-center gap-1.5"><Building2 className="h-3.5 w-3.5" /> Company quick menu — for anyone who has not made their own</div>
          {pinned.length === 0 ? (
            <p className="text-sm text-[var(--text-secondary)]">{isAdmin ? <>In <b>Arrange menu</b>, tap the <Building2 className="inline h-3.5 w-3.5 -mt-0.5" /> next to a screen to add it to the company Quick menu (up to 12).</> : 'Your admin has not set a company Quick menu.'}</p>
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
              {pinned.map(({ it, g }) => {
                const t = tone(g); const Icon = it.icon;
                return (
                  <Link key={it.path} to={it.path} className={`nav-item ${t} flex flex-col gap-2 p-3 rounded-lg bg-[var(--bg-hover)] text-[var(--text-primary)]`}>
                    <span className="h-8 w-8 rounded-lg flex items-center justify-center" style={{ background: 'var(--tone-bg)', color: 'var(--tone)' }}>{Icon && <Icon className="h-4 w-4" />}</span>
                    <span className="text-[13px] font-semibold leading-tight">{it.label}</span>
                  </Link>
                );
              })}
            </div>
          )}
        </section>

        {arranging && (
          <div className="px-4 py-3 rounded-lg text-[13px] border border-[#F2D49B] bg-[#FFF6E5] text-[#7A5410]">
            Arranging: arrows move a section, the switch shows or hides it in the sidebar, the eye hides a single screen, the building icon adds a screen to the company Quick menu. Changes save at once and apply to everyone's sidebar. Hiding only tidies the menu — who can open a screen is still set in User Management.
          </div>
        )}

        {needle && shown.length === 0 && <p className="text-sm text-[var(--text-secondary)]">No screen matches “{q}”.</p>}

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4 items-start">
          {shown.map((g, gi) => {
            const key = sectionKey(g); const t = tone(g);
            const sectionOn = !prefs.hiddenSections.includes(key);
            const Lead = g.items[0]?.icon || LayoutGrid;
            return (
              <article key={key} data-testid={`widget-${key}`} className={`${card} ${t} p-4 flex flex-col gap-3 ${sectionOn ? '' : 'opacity-60'}`}>
                <header className="flex items-center gap-2.5">
                  <span className="h-9 w-9 rounded-lg flex items-center justify-center shrink-0" style={{ background: 'var(--tone-bg)', color: 'var(--tone)' }}><Lead className="h-[18px] w-[18px]" /></span>
                  <div className="flex-1 min-w-0">
                    <h2 className="text-[15px] font-bold text-[var(--text-primary)] truncate">{g.label || 'Main'}</h2>
                    <div className="text-xs text-[var(--text-muted)]">{g.items.length} screen{g.items.length === 1 ? '' : 's'} · {sectionOn ? 'in sidebar' : 'hidden from sidebar'}</div>
                  </div>
                  {arranging && !needle && (
                    <>
                      <button type="button" aria-label={`Move ${key} up`} className={iconBtn} disabled={gi === 0} onClick={() => move(key, -1)}><ArrowUp className="h-4 w-4" /></button>
                      <button type="button" aria-label={`Move ${key} down`} className={iconBtn} disabled={gi === shown.length - 1} onClick={() => move(key, 1)}><ArrowDown className="h-4 w-4" /></button>
                    </>
                  )}
                </header>
                <ul className="flex flex-col gap-1">
                  {g.items.map((it) => {
                    const Icon = it.icon; const isPinned = prefs.pinned.includes(it.path);
                    const itemOn = !prefs.hiddenItems.includes(it.path);
                    return (
                      <li key={it.path} className={`flex items-center rounded-lg bg-[var(--bg-hover)] ${itemOn ? '' : 'opacity-50'}`}>
                        <Link to={it.path} title={it.label} className="nav-item flex-1 min-w-0 flex items-center gap-2 px-2.5 py-2.5 rounded-lg text-[12.5px] text-[var(--text-primary)]">
                          {Icon && <Icon className="nav-ico h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />}
                          <span className="truncate">{it.label}</span>
                        </Link>
                        {arranging ? (
                          <>
                            <button type="button" aria-label={isPinned ? `Remove ${it.label} from the company Quick menu` : `Add ${it.label} to the company Quick menu`} title={isPinned ? 'In the company Quick menu' : 'Add to the company Quick menu'}
                              onClick={() => (!isPinned && prefs.pinned.length >= 12 ? toast.error('The company Quick menu holds 12 screens — remove one first') : update({ ...prefs, pinned: toggleIn(prefs.pinned, it.path) }))} className="px-1.5">
                              <Building2 className={`h-3.5 w-3.5 ${isPinned ? 'text-[#2563eb]' : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'}`} />
                            </button>
                            <button type="button" aria-label={itemOn ? `Hide ${it.label} from sidebar` : `Show ${it.label} in sidebar`} title={itemOn ? 'Hide from sidebar' : 'Show in sidebar'}
                              onClick={() => update({ ...prefs, hiddenItems: toggleIn(prefs.hiddenItems, it.path) })} className="px-2 text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                              {itemOn ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
                            </button>
                          </>
                        ) : (
                          <button type="button" aria-label={mine.includes(it.path) ? `Remove ${it.label} from my Quick menu` : `Add ${it.label} to my Quick menu`} title={mine.includes(it.path) ? 'In my Quick menu' : 'Add to my Quick menu'}
                            onClick={() => toggleMine(it.path)} className="px-2" data-testid={`star-${it.path}`}>
                            <Star className={`h-3.5 w-3.5 ${mine.includes(it.path) ? 'fill-[#E9A23B] text-[#E9A23B]' : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'}`} />
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
                {arranging && (
                  <button type="button" role="switch" aria-checked={sectionOn} data-testid={`widget-toggle-${key}`}
                    onClick={() => update({ ...prefs, hiddenSections: toggleIn(prefs.hiddenSections, key) })}
                    className="flex items-center justify-between h-10 px-3 rounded-lg border border-[var(--border-color)] text-[13px] text-[var(--text-secondary)]">
                    <span>{sectionOn ? 'Shown in sidebar' : 'Hidden from sidebar'}</span>
                    <span className={`w-9 h-5 rounded-full p-0.5 flex ${sectionOn ? 'bg-[#e94560] justify-end' : 'bg-[#C5CAD3] justify-start'}`}><span className="h-4 w-4 rounded-full bg-white" /></span>
                  </button>
                )}
              </article>
            );
          })}
        </div>
      </div>
    </div>
  );
}
