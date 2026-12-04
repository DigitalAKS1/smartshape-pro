import React, { useEffect, useState, useCallback, useRef } from 'react';
import { toast } from 'sonner';
import { useNavigate } from 'react-router-dom';
import AdminLayout from './AdminLayout';
import SalesLayout from './SalesLayout';
import AppShellHeader from './AppShellHeader';
import AppShellNav from './AppShellNav';
import AppShellNotifDrawer from './AppShellNotifDrawer';
import AdminSidebar from './AdminSidebar';
import { buildSidebarGroups } from './AdminNavItems';
import { applyMenuPrefs, loadMyQuickMenu, loadMenuPrefs, useMenuPrefsVersion } from '../../lib/menuPrefs';
import { useAuth } from '../../contexts/AuthContext';
import { notificationsApi, pushApi, waInbox } from '../../lib/api';

export const WA_UNREAD_POLL_MS = 60000;

function urlB64ToUint8Array(b64) {
  const pad = '='.repeat((4 - b64.length % 4) % 4);
  const raw = window.atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from([...raw].map(c => c.charCodeAt(0)));
}

const isIOS = typeof navigator !== 'undefined' && /iPad|iPhone|iPod/.test(navigator.userAgent);
const isStandalone = typeof window !== 'undefined' && !!window.navigator.standalone;

/**
 * AppShell — adaptive layout.
 * - Desktop (md+): delegates to AdminLayout or SalesLayout.
 * - Mobile: custom top-header + bottom-nav + notification drawer.
 */
export default function AppShell({ children }) {
  const { user, logout } = useAuth();
  useMenuPrefsVersion();      // re-draw when the menu layout or my Quick menu changes
  const nav = useNavigate();

  const [isMobile, setIsMobile] = useState(false);
  const [online, setOnline] = useState(typeof navigator !== 'undefined' ? navigator.onLine : true);
  const [showInstall, setShowInstall] = useState(false);
  const [deferredPrompt, setDeferredPrompt] = useState(null);
  const [showIosInstall, setShowIosInstall] = useState(false);
  const [shareCopied, setShareCopied] = useState(false);

  const [notifOpen, setNotifOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [notifs, setNotifs] = useState([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [waUnread, setWaUnread] = useState(0);

  const [pushSubscribed, setPushSubscribed] = useState(false);
  const [pushEnabling, setPushEnabling] = useState(false);
  const pushSupported = typeof window !== 'undefined' && 'PushManager' in window && 'Notification' in window;

  const prevUnreadRef = useRef(null);

  const playNotifAlert = useCallback(() => {
    if (navigator.vibrate) navigator.vibrate([120, 60, 120]);
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain); gain.connect(ctx.destination);
      osc.type = 'sine'; osc.frequency.value = 880;
      gain.gain.setValueAtTime(0.3, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
      osc.start(ctx.currentTime); osc.stop(ctx.currentTime + 0.35);
      ctx.close().catch(() => {});
    } catch {}
  }, []);

  const fetchUnread = useCallback(async () => {
    try {
      const r = await notificationsApi.getAll();
      const all = r.data || [];
      const newUnread = all.filter(n => !n.is_read).length;
      if (prevUnreadRef.current !== null && newUnread > prevUnreadRef.current) {
        playNotifAlert();
        const diff = newUnread - prevUnreadRef.current;
        toast.message(`${diff} new notification${diff > 1 ? 's' : ''}`, {
          description: all.find(n => !n.is_read)?.title || '',
          icon: '🔔', duration: 4000,
        });
      }
      prevUnreadRef.current = newUnread;
      setNotifs(all);
      setUnreadCount(newUnread);
    } catch {}
  }, [playNotifAlert]);

  useEffect(() => {
    fetchUnread();
    const t = setInterval(fetchUnread, 30000);
    return () => clearInterval(t);
  }, [fetchUnread]);

  // Unread WhatsApp chats for the Chats badge — every 60 s. A 401/403 (not signed in, or no
  // inbox access) ends the polling for this mount; anything else is retried next tick.
  useEffect(() => {
    let on = true;
    let timer = null;
    const tick = async () => {
      try {
        const r = await waInbox.unreadCount();
        if (on) setWaUnread(Number(r?.data?.unread) || 0);
      } catch (e) {
        const st = e?.response?.status;
        if (st === 401 || st === 403) { if (timer) clearInterval(timer); timer = null; }
      }
    };
    tick();
    timer = setInterval(tick, WA_UNREAD_POLL_MS);
    return () => { on = false; if (timer) clearInterval(timer); };
  }, []);

  useEffect(() => {
    if (!pushSupported) return;
    navigator.serviceWorker.ready.then(reg =>
      reg.pushManager.getSubscription().then(s => setPushSubscribed(!!s))
    );
  }, [pushSupported]);

  const enablePush = async () => {
    if (!pushSupported || pushEnabling) return;
    setPushEnabling(true);
    try {
      const perm = await Notification.requestPermission();
      if (perm !== 'granted') return;
      const { data } = await pushApi.getPublicKey();
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64ToUint8Array(data.public_key) });
      await pushApi.subscribe(sub.toJSON());
      setPushSubscribed(true);
    } catch (e) { console.error('[push]', e); }
    finally { setPushEnabling(false); }
  };

  useEffect(() => {
    const onResize = () => setIsMobile(window.innerWidth < 768);
    onResize();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  useEffect(() => {
    const goOn = () => setOnline(true);
    const goOff = () => setOnline(false);
    window.addEventListener('online', goOn);
    window.addEventListener('offline', goOff);
    return () => { window.removeEventListener('online', goOn); window.removeEventListener('offline', goOff); };
  }, []);

  useEffect(() => {
    const h = (e) => { e.preventDefault(); setDeferredPrompt(e); setShowInstall(true); };
    window.addEventListener('beforeinstallprompt', h);
    return () => window.removeEventListener('beforeinstallprompt', h);
  }, []);

  useEffect(() => {
    if (isIOS && !isStandalone && !localStorage.getItem('ios-install-dismissed')) {
      const t = setTimeout(() => setShowIosInstall(true), 2000);
      return () => clearTimeout(t);
    }
  }, []);

  const promptInstall = async () => {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    setDeferredPrompt(null);
    setShowInstall(false);
  };

  const handleShare = async () => {
    const url = `${window.location.origin}/get-app`;
    if (navigator.share) {
      navigator.share({ title: 'Divine Computer Pvt Ltd', url }).catch(() => {});
    } else {
      try { await navigator.clipboard.writeText(url); }
      catch {
        const el = document.createElement('textarea');
        el.value = url; el.style.position = 'fixed'; el.style.opacity = '0';
        document.body.appendChild(el); el.select();
        document.execCommand('copy'); document.body.removeChild(el);
      }
      setShareCopied(true);
      setTimeout(() => setShareCopied(false), 2000);
    }
  };

  // Desktop → existing layout
  if (!isMobile) {
    if (user?.role === 'sales') return <SalesLayout waUnread={waUnread}>{children}</SalesLayout>;
    return <AdminLayout waUnread={waUnread}>{children}</AdminLayout>;
  }

  const isSalesUser = user?.role === 'sales';
  const sidebarGroups = applyMenuPrefs(buildSidebarGroups(user), loadMenuPrefs(), loadMyQuickMenu());
  const initials = (user?.name || 'U').split(' ').map(w => w[0]).join('').slice(0, 2).toUpperCase();
  const handleMenuLogout = async () => { await logout(); nav('/login'); };

  return (
    <div className="min-h-screen bg-[var(--bg-primary)] text-[var(--text-primary)]">
      <AppShellHeader
        user={user}
        online={online}
        unreadCount={unreadCount}
        pushSupported={pushSupported}
        pushSubscribed={pushSubscribed}
        pushEnabling={pushEnabling}
        showInstall={showInstall}
        showIosInstall={showIosInstall}
        shareCopied={shareCopied}
        onMenuClick={() => setMenuOpen(true)}
        onBellClick={() => setNotifOpen(true)}
        onEnablePush={enablePush}
        onShare={handleShare}
        onInstall={promptInstall}
        onDismissIos={() => { localStorage.setItem('ios-install-dismissed', '1'); setShowIosInstall(false); }}
      />

      {/* Full navigation drawer — gives the mobile shell the complete menu
          (Sales Portal + every module the user can access), which the AppShell
          pages otherwise had no way to reach. */}
      {menuOpen && (
        <div className="fixed inset-0 z-50 flex" onClick={() => setMenuOpen(false)} data-testid="appshell-menu-drawer">
          <div className="absolute inset-0 bg-black/30 backdrop-blur-[2px]" />
          <aside className="relative w-[272px] max-w-[85vw] bg-[var(--bg-sidebar)] h-full shadow-2xl" onClick={e => e.stopPropagation()}>
            <AdminSidebar
              sidebarGroups={sidebarGroups}
              user={user}
              initials={initials}
              waUnread={waUnread}
              onClose={() => setMenuOpen(false)}
              onLogout={handleMenuLogout}
            />
          </aside>
        </div>
      )}

      <main className="pb-20">{children}</main>

      <AppShellNotifDrawer
        open={notifOpen}
        onClose={() => setNotifOpen(false)}
        notifs={notifs}
        setNotifs={setNotifs}
        unreadCount={unreadCount}
        setUnreadCount={setUnreadCount}
        pushSupported={pushSupported}
        pushSubscribed={pushSubscribed}
        setPushSubscribed={setPushSubscribed}
        pushEnabling={pushEnabling}
        onEnablePush={enablePush}
        onNavigate={nav}
      />

      <AppShellNav isSalesUser={isSalesUser} waUnread={waUnread} />
    </div>
  );
}
