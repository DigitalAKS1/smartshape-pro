import {
  LayoutDashboard, FileText, Package, AlertTriangle, Settings, BarChart3,
  Warehouse, ClipboardList, DollarSign, Users,
  Smartphone, Layers, IndianRupee, UserCog, Store, MapPin, Target,
  CalendarDays, Calendar, ShoppingCart, Upload, Activity,
  Home, MoreHorizontal, Zap, Heart, Truck, Award, Video, Trophy, Inbox, CalendarClock,
  LayoutGrid, SlidersHorizontal, FormInput, PhoneCall, Rocket, MessageCircle, FileSpreadsheet, LifeBuoy, Mail, TrendingUp, ShieldCheck,
} from 'lucide-react';

/**
 * MODULE_ROUTE_MAP — maps module keys to route definitions.
 * Each entry is either a single route object or an array of route objects.
 */
export const MODULE_ROUTE_MAP = {
  // Company Dashboard only (KPIs/revenue) — gated by the `dashboard` module.
  // "Today's Actions" is split out as an always-on item (TODAY_ITEM) below.
  dashboard: { path: '/dashboard', icon: LayoutDashboard, label: 'Dashboard' },
  quotations: [
    { path: '/create-quotation', icon: FileText, label: 'Create Quotation' },
    { path: '/quotations', icon: FileText, label: 'Quotations' },
    { path: '/quotation-requests', icon: Inbox, label: 'Quotation Requests' },
    { path: '/catalogue-master', icon: Layers, label: 'Catalogue Master' },
    { path: '/orders', icon: ShoppingCart, label: 'Orders & Holds' },
    { path: '/mis-reports', icon: BarChart3, label: 'MIS Dashboard & Reports', group: 'Reports' },
  ],
  inventory: { path: '/inventory', icon: Package, label: 'Inventory' },
  purchase_alerts: { path: '/purchase-alerts', icon: AlertTriangle, label: 'Purchase Alerts' },
  package_master: { path: '/package-master', icon: Settings, label: 'Package Master' },
  stock_management: { path: '/stock-management', icon: Warehouse, label: 'Stock Management' },
  physical_count: { path: '/physical-count', icon: ClipboardList, label: 'Physical Count' },
  analytics: [
    // The catalogue of every report — the way in to the ones below it.
    { path: '/reports', icon: BarChart3, label: 'Reports' },
    // Downloadable reports (Excel / PDF with chart). Listed under several modules so
    // every team reaches it; the sidebar shows it once.
    { path: '/mis-reports', icon: BarChart3, label: 'MIS Dashboard & Reports', group: 'Reports' },
    { path: '/analytics', icon: BarChart3, label: 'Analytics' },
    { path: '/admin-control', icon: ShieldCheck, label: 'Admin Control' },
    { path: '/conversion', icon: TrendingUp, label: 'Conversion Tracking' },
  ],
  payroll: { path: '/payroll', icon: DollarSign, label: 'Payroll' },
  accounts: { path: '/accounts', icon: IndianRupee, label: 'Accounts' },
  hr: { path: '/hr', icon: UserCog, label: 'HR' },
  store: [
    { path: '/store', icon: Store, label: 'Store' },
    { path: '/service-desk', icon: LifeBuoy, label: 'Complaints & Returns', group: 'Service' },
  ],
  field_sales: [
    { path: '/field-sales', icon: MapPin, label: 'Field Sales' },
    { path: '/visit-planning', icon: Calendar, label: 'Visit Planning' },
    { path: '/visit-calendar', icon: CalendarDays, label: 'Visit Calendar' },
  ],
  leads: [
    { path: '/leads', icon: Target, label: 'Leads & CRM' },
    { path: '/calls', icon: PhoneCall, label: 'Call Log' },
    { path: '/data-entry', icon: FileSpreadsheet, label: 'Data Entry Sheet' },
    { path: '/service-desk', icon: LifeBuoy, label: 'Complaints & Returns', group: 'Service' },
    { path: '/crm-masters', icon: Layers, label: 'CRM Masters' },
    { path: '/mis-reports', icon: BarChart3, label: 'MIS Dashboard & Reports', group: 'Reports' },
    { path: '/dispatch-tracking', icon: Package, label: 'Dispatch Tracking' },
    { path: '/customer-engagement', icon: Heart, label: 'Customer Engagement', group: 'Marketing & Outreach' },
    { path: '/offline-mail', icon: Mail, label: 'Offline Mail (Post)', group: 'Marketing & Outreach' },
    { path: '/activity-monitor', icon: ClipboardList, label: 'Activity Monitor' },
    { path: '/marketing', icon: Zap, label: 'Marketing & WhatsApp', group: 'Marketing & Outreach' },
    { path: '/whatsapp', icon: MessageCircle, label: 'WhatsApp Inbox', group: 'Marketing & Outreach' },
  ],
  // School & Teacher portal admin — grouped in its own collapsible section.
  school_portal: [
    { path: '/portal-inbox', icon: Inbox, label: 'Portal Inbox', adminOnly: true },
    { path: '/teacher-review', icon: Video, label: 'Teacher Content', adminOnly: true },
    { path: '/competitions-admin', icon: Trophy, label: 'Competitions', adminOnly: true },
    { path: '/meetings-admin', icon: CalendarClock, label: 'Meetings', adminOnly: true },
  ],
  procurement: [
    { path: '/procurement', icon: ShoppingCart, label: 'Procurement' },
    { path: '/procurement-masters', icon: Truck, label: 'Procurement Masters' },
  ],
  delegation: { path: '/delegation', icon: ClipboardList, label: 'Delegation System' },
  flow_management: { path: '/flow-management', icon: Zap, label: 'Flow Management' },
  certificates:    { path: '/certificates',    icon: Award, label: 'Certificates' },
  forms: { path: '/forms', icon: FormInput, label: 'Forms' },
  sales_portal: { path: '/sales', icon: Smartphone, label: 'Sales Portal' },
  user_management: [
    { path: '/user-management', icon: Users, label: 'User Management' },
    { path: '/module-master', icon: Layers, label: 'Module Master' },
  ],
  settings: [
    { path: '/activation', icon: Rocket, label: 'Activation Center' },
    { path: '/app-settings', icon: Settings, label: 'App Settings' },
    { path: '/import-center', icon: Upload, label: 'Import Center' },
    { path: '/activity-logs', icon: Activity, label: 'Activity Logs' },
  ],
  master_fields: { path: '/master-fields', icon: SlidersHorizontal, label: 'Master Fields' },
};

// Always-on home link — shown to every user regardless of granted modules.
export const TODAY_ITEM = { path: '/today', icon: Target, label: "Today's Actions" };
// Always-on: every menu section as widgets, where each user arranges their sidebar.
export const WIDGETS_ITEM = { path: '/widgets', icon: LayoutGrid, label: 'Widgets — all menus' };

// Consolidated into a handful of scannable groups (was 10+ groups, many single-item).
// Module gating is unchanged — each item still only shows for users who have that module.
export const SIDEBAR_SECTIONS = [
  { label: null,                 modules: ['dashboard'] },
  { label: 'Quotations & Orders', modules: ['quotations', 'sales_portal'] },
  { label: 'CRM & Schools',      modules: ['leads', 'field_sales'] },
  { label: 'Inventory & Supply', modules: ['inventory', 'stock_management', 'purchase_alerts', 'physical_count', 'package_master', 'store', 'procurement'] },
  { label: 'Finance & People',   modules: ['accounts', 'payroll', 'hr'] },
  { label: 'Operations',         modules: ['delegation', 'flow_management', 'analytics'] },
  { label: 'School Engagement',  modules: ['school_portal', 'certificates', 'forms'] },
  { label: 'Administration',     modules: ['user_management', 'settings', 'master_fields'] },
];

export const TEAM_MODULES = {
  accounts: ['dashboard', 'quotations', 'accounts', 'payroll', 'analytics', 'delegation', 'flow_management'],
  store:    ['dashboard', 'quotations', 'inventory', 'stock_management', 'purchase_alerts', 'physical_count', 'store', 'package_master', 'procurement', 'delegation', 'flow_management'],
  sales:    ['dashboard', 'quotations', 'field_sales', 'sales_portal', 'leads', 'delegation', 'flow_management'],
};

export const BOTTOM_NAV_ITEMS = [
  { path: '/today',       icon: Home,          label: 'Home',   module: 'dashboard',    related: ['/dashboard'] },
  { path: '/leads',       icon: Target,        label: 'CRM',    module: 'leads',        related: ['/school-profile', '/crm-masters', '/dispatch-tracking', '/customer-engagement', '/marketing', '/whatsapp'] },
  { path: '/field-sales', icon: MapPin,        label: 'Field',  module: 'field_sales',  related: ['/visit-planning', '/visit-calendar'] },
  { path: '/delegation',  icon: ClipboardList, label: 'Tasks',  module: 'delegation',   related: [] },
  { path: '/sales',       icon: Smartphone,    label: 'Sales',  module: 'sales_portal', related: ['/quotations', '/create-quotation', '/view-quotation', '/edit-quotation', '/orders'] },
];

// One colour per menu section — shared by the sidebar, phone bar and Widgets page.
const SECTION_TONES = {
  'Quick menu': 0, Main: 0, 'Quotations & Orders': 1, 'CRM & Schools': 2, Reports: 3,
  'Marketing & Outreach': 4, 'Inventory & Supply': 5, 'Finance & People': 6, Operations: 1,
  'School Engagement': 3, Service: 6, Administration: 7, 'My Account': 7,
};
export function toneFor(label) {
  const key = label || 'Main';
  if (key in SECTION_TONES) return `tone-${SECTION_TONES[key]}`;
  let h = 0; for (const c of key) h = (h * 31 + c.charCodeAt(0)) % 8;
  return `tone-${h}`;
}

export const MORE_ITEM = { path: '__more__', icon: MoreHorizontal, label: 'More' };

/**
 * buildSidebarGroups — the user's full navigation menu, gated by their grants.
 * Admins see everything; others see only modules in `assigned_modules`; adminOnly
 * items are hidden from non-admins; empty groups are dropped. Shared by
 * AdminLayout (desktop sidebar + mobile drawer) and AppShell (mobile drawer) so
 * the menu can never drift between them.
 */
export function buildSidebarGroups(user) {
  const isAdmin = user?.role === 'admin';
  const userModules = user?.assigned_modules || [];
  // An item may carry its own `group` (e.g. the marketing screens of the leads
  // module) so one big module does not become one endless list.
  const groups = [];
  const byLabel = new Map();
  const seen = new Set();
  const add = (label, item) => {
    if (seen.has(item.path)) return;            // an item offered by several modules appears once
    seen.add(item.path);
    if (!byLabel.has(label)) { const g = { label, items: [] }; byLabel.set(label, g); groups.push(g); }
    byLabel.get(label).items.push(item);
  };
  SIDEBAR_SECTIONS.forEach((section) => {
    section.modules.forEach((mod) => {
      if (isAdmin || userModules.includes(mod)) {
        const entry = MODULE_ROUTE_MAP[mod];
        (Array.isArray(entry) ? entry : [entry]).forEach((item) => {
          if (item && !(item.adminOnly && !isAdmin)) add(item.group || section.label, item);
        });
      }
    });
  });
  return groups;
}

export function getPageTitle(pathname) {
  if (pathname === '/today') return "Today's Actions";
  if (pathname === '/widgets') return 'Widgets';
  const allRoutes = Object.values(MODULE_ROUTE_MAP).flat();
  const exact = allRoutes.find(r => r?.path === pathname);
  if (exact) return exact.label;
  if (pathname.startsWith('/school-profile/'))  return 'School Profile';
  if (pathname === '/marketing')                return 'Marketing & WhatsApp';
  if (pathname === '/whatsapp')                 return 'WhatsApp Inbox';
  if (pathname.startsWith('/view-quotation/'))  return 'View Quotation';
  if (pathname.startsWith('/edit-quotation/'))  return 'Edit Quotation';
  if (pathname.startsWith('/catalogue/'))       return 'Catalogue';
  if (pathname.startsWith('/forms'))            return 'Forms';
  return 'SmartShape Pro';
}
