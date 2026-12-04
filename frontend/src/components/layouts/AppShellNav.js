import React from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Home, Target, MapPin, Package, FileText, MessageCircle } from 'lucide-react';

/**
 * AppShellNav — mobile bottom tab navigation.
 *
 * Props:
 *   isSalesUser — boolean, determines which tab set to show
 *   waUnread    — number, unread WhatsApp chats; shown as a badge on the Chats tab
 *
 * Five tabs at most. Sales: Leave moved to the menu drawer to make room for Chats;
 * admin: Chats replaces Mktg (Marketing stays in the menu drawer).
 */
export default function AppShellNav({ isSalesUser, waUnread = 0 }) {
  const nav = useNavigate();
  const loc = useLocation();

  const tabs = isSalesUser ? [
    { path: '/today',            icon: Home,          label: 'Today', tone: 'tone-0'  },
    { path: '/sales/leads',      icon: Target,        label: 'Leads', tone: 'tone-2'  },
    { path: '/sales/visits',     icon: MapPin,        label: 'Visits', tone: 'tone-4' },
    { path: '/sales/quotations', icon: FileText,      label: 'Quotes', tone: 'tone-1' },
    { path: '/whatsapp',         icon: MessageCircle, label: 'Chats', tone: 'tone-5'  },
  ] : [
    { path: '/today',          icon: Home,          label: 'Today', tone: 'tone-0'  },
    { path: '/leads',          icon: Target,        label: 'CRM', tone: 'tone-2'    },
    { path: '/visit-planning', icon: MapPin,        label: 'Visits', tone: 'tone-4' },
    { path: '/orders',         icon: Package,       label: 'Orders', tone: 'tone-1' },
    { path: '/whatsapp',       icon: MessageCircle, label: 'Chats', tone: 'tone-5'  },
  ];

  return (
    <nav className="fixed bottom-0 left-0 right-0 z-40 bg-[var(--bg-card)] border-t border-[var(--border-color)] safe-area-bottom" data-testid="mobile-bottom-nav">
      <div className="grid grid-cols-5">
        {tabs.map(t => {
          const active = loc.pathname.startsWith(t.path);
          const badge = t.path === '/whatsapp' && waUnread > 0 ? (waUnread > 9 ? '9+' : String(waUnread)) : '';
          return (
            <button
              key={t.path}
              onClick={() => nav(t.path)}
              aria-current={active ? 'page' : undefined}
              className={`tab-item ${t.tone} relative flex flex-col items-center justify-center py-1.5 gap-1 min-h-[60px] ${active ? 'is-active' : 'text-[var(--text-muted)]'}`}
              data-testid={`nav-${t.label.toLowerCase()}`}
            >
              <span className="tab-pill relative flex items-center justify-center h-8 w-14 rounded-full">
                <t.icon className="h-5 w-5" strokeWidth={active ? 2.2 : 1.8} />
                {badge && (
                  <span data-testid="nav-chats-badge"
                    className="absolute top-0 right-2 min-w-[14px] h-3.5 px-0.5 bg-[#e94560] text-white text-[8px] font-bold rounded-full flex items-center justify-center leading-none">
                    {badge}
                  </span>
                )}
              </span>
              <span className={`text-[10.5px] ${active ? 'font-semibold' : 'font-medium'}`}>{t.label}</span>
            </button>
          );
        })}
      </div>
    </nav>
  );
}
