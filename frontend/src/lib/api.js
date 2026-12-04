import axios from 'axios';
import { toast } from 'sonner';
import { emitChange } from './dataSync';

// Fall back to same-origin (relative) if the build-time backend URL is missing,
// so an unset REACT_APP_BACKEND_URL degrades to working relative calls rather
// than a broken absolute URL with a literal undefined host.
const BACKEND_URL = process.env.REACT_APP_BACKEND_URL || '';

const API = axios.create({
  baseURL: `${BACKEND_URL}/api`,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

// ── Auto-emit domain change after any successful mutation ──────────────────
API.interceptors.response.use((res) => {
  const method = res.config?.method?.toLowerCase();
  if (method && ['post', 'put', 'delete', 'patch'].includes(method)) {
    const url = res.config?.url || '';
    let domain = 'all';
    if (/\/(vendors|vendor-items|purchase-items|purchase-orders|requisitions|goods-receipts|qc-templates|procurement)/.test(url)) domain = 'procurement';
    else if (/\/(dies|packages|stock)/.test(url))  domain = 'inventory';
    else if (/\/delegation/.test(url))             domain = 'delegation';
    else if (/\/mail-(runs|areas)/.test(url))      domain = 'mail';   // before crm: /mail-runs/.../sync-schools contains "schools"
    else if (/\/(orders|dispatches)/.test(url))    domain = 'orders';
    else if (/\/(leads|contacts|schools)/.test(url)) domain = 'crm';
    else if (/\/quotations/.test(url))             domain = 'quotations';
    else if (/\/visit-plans/.test(url))            domain = 'visits';
    else if (/\/settings/.test(url))               domain = 'settings';
    else if (/\/(tasks|actions)/.test(url))        domain = 'today';
    else if (/\/certs/.test(url))                  domain = 'certs';
    emitChange(domain);
  }
  return res;
});

// Auto-refresh on 401
let isRefreshing = false;
let failedQueue = [];

const processQueue = (error) => {
  failedQueue.forEach((p) => (error ? p.reject(error) : p.resolve()));
  failedQueue = [];
};

API.interceptors.response.use(
  (res) => res,
  async (error) => {
    const original = error.config;
    if (error.response?.status === 401 && !original._retry && !original.url?.includes('/auth/')) {
      if (isRefreshing) {
        return new Promise((resolve, reject) => {
          failedQueue.push({ resolve: () => resolve(API(original)), reject });
        });
      }
      original._retry = true;
      isRefreshing = true;
      try {
        await API.post('/auth/refresh');
        processQueue(null);
        return API(original);
      } catch (refreshErr) {
        processQueue(refreshErr);
        window.location.href = '/login';
        return Promise.reject(refreshErr);
      } finally {
        isRefreshing = false;
      }
    }
    return Promise.reject(error);
  }
);

export function formatApiErrorDetail(detail) {
  if (detail == null) return 'Something went wrong. Please try again.';
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail))
    return detail
      .map((e) => (e && typeof e.msg === 'string' ? e.msg : JSON.stringify(e)))
      .filter(Boolean)
      .join(' ');
  if (detail && typeof detail.msg === 'string') return detail.msg;
  return String(detail);
}

// Auth
export const auth = {
  register: (data) => API.post('/auth/register', data),
  login: (data) => API.post('/auth/login', data),
  logout: () => API.post('/auth/logout'),
  me: () => API.get('/auth/me'),
  googleSession: (sessionId) => API.post('/auth/google/session', { session_id: sessionId }),
};

// Dies
export const dies = {
  getAll: (includeArchived) => API.get('/dies', { params: includeArchived ? { include_archived: true } : {} }),
  create: (data) => API.post('/dies', data),
  update: (id, data) => API.put(`/dies/${id}`, data),
  archive: (id) => API.put(`/dies/${id}/archive`),
  delete: (id) => API.delete(`/dies/${id}`),
  bulkDelete: (ids) => API.post('/dies/bulk-delete', { die_ids: ids }),
  runLowStockAlert: () => API.post('/low-stock-alert/run'),
  uploadImage: (id, file) => {
    const formData = new FormData();
    formData.append('file', file);
    return API.post(`/dies/${id}/upload-image`, formData, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  uploadImages: (id, files) => {
    const formData = new FormData();
    Array.from(files).forEach(f => formData.append('files', f));
    return API.post(`/dies/${id}/images`, formData, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  deleteImage: (id, url) => API.delete(`/dies/${id}/images`, { params: { url } }),
  reorderImages: (id, urls) => API.put(`/dies/${id}/images/reorder`, { urls }),
  importCsv: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return API.post('/dies/import', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
};

// Product Types (master)
export const productTypes = {
  getAll: (params = {}) => API.get('/product-types', { params }),
  create: (data) => API.post('/product-types', data),
  update: (id, data) => API.put(`/product-types/${id}`, data),
  remove: (id) => API.delete(`/product-types/${id}`),
  nextCode: (id) => API.get(`/product-types/${id}/next-code`),
};

// Visit Plans
export const visitPlans = {
  getAll: () => API.get('/visit-plans'),
  create: (data) => API.post('/visit-plans', data),
  update: (id, data) => API.put(`/visit-plans/${id}`, data),
  delete: (id) => API.delete(`/visit-plans/${id}`),
  checkIn: (id, data) => API.post(`/visit-plans/${id}/check-in`, data),
  checkOut: (id, data) => API.post(`/visit-plans/${id}/check-out`, data),
  distance: (id, lat, lng) => API.get(`/visit-plans/${id}/distance`, { params: { lat, lng } }),
  reschedule: (id, data) => API.post(`/visit-plans/${id}/reschedule`, data),
  resolveMapsUrl: (url) => API.get('/resolve-maps-url', { params: { url } }),
};

// Office Location & Geofence
export const officeSettings = {
  get: () => API.get('/settings/office-location'),
  save: (data) => API.post('/settings/office-location', data),
};

// Daily WhatsApp digest (tasks/visits/follow-ups)
export const dailyDigest = {
  get:    () => API.get('/admin/daily-digest-settings'),
  save:   (data) => API.put('/admin/daily-digest-settings', data),
  runNow: () => API.post('/admin/daily-digest/run'),
};

export const activation = {
  status: () => API.get('/admin/activation-status'),
};

export const keepInTouch = {
  get:    () => API.get('/admin/keepintouch-settings'),
  save:   (data) => API.put('/admin/keepintouch-settings', data),
  runNow: () => API.post('/admin/keepintouch/run'),
};

export const balanceReminder = {
  get:    () => API.get('/admin/balance-reminder-settings'),
  save:   (data) => API.put('/admin/balance-reminder-settings', data),
  runNow: () => API.post('/admin/balance-reminder/run'),
};

// Daily evening "Orders Received" report (in-app notification + WhatsApp)
export const ordersReport = {
  get:    () => API.get('/admin/daily-orders-report-settings'),
  save:   (data) => API.put('/admin/daily-orders-report-settings', data),
  runNow: () => API.post('/admin/daily-orders-report/run'),
};

// Admin field monitoring
export const fieldAdmin = {
  geofenceAlerts: () => API.get('/admin/geofence-alerts'),
  loginLogs: () => API.get('/admin/login-logs'),
};

// Sales targets (monthly quotas)
export const salesTargets = {
  myProgress:  (month_year) => API.get('/sales/targets/progress', { params: { month_year } }),
  getAll:      (month_year) => API.get('/admin/sales-targets', { params: { month_year } }),
  set:         (data)       => API.post('/admin/sales-targets', data),
};

// Auth location update (post-login geo ping)
export const authLocationUpdate = (lat, lng) => API.post('/auth/login-location', { lat, lng });

// Punch Clock
export const punchApi = {
  punch:              (data)   => API.post('/attendance/punch', data),
  todayPunches:       ()       => API.get('/attendance/today-punches'),
  geofenceExit:       (data)   => API.post('/attendance/geofence-exit', data),
  geofenceFieldAlert: (data)   => API.post('/attendance/geofence-field-alert', data),
  punchReport:        (params) => API.get('/admin/punch-report', { params }),
};

export const wfhApi = {
  get: ()     => API.get('/profile/wfh-location'),
  set: (data) => API.put('/profile/wfh-location', data),
};

// Trusted Device Management (admin)
export const deviceApi = {
  list:       (status = 'all', user_email = '') => API.get('/admin/devices', { params: { status, user_email } }),
  approve:    (id) => API.post(`/admin/devices/${id}/approve`),
  revoke:     (id) => API.post(`/admin/devices/${id}/revoke`),
  remove:     (id) => API.delete(`/admin/devices/${id}`),
  getPolicy:  ()   => API.get('/admin/devices/policy'),
  savePolicy: (data) => API.put('/admin/devices/policy', data),
};

// Packages
export const packages = {
  getAll: () => API.get('/packages'),
  create: (data) => API.post('/packages', data),
  update: (id, data) => API.put(`/packages/${id}`, data),
  delete: (id) => API.delete(`/packages/${id}`),
};

// Company Settings
export const currencyRates = {
  get: () => API.get('/settings/currency-rates'),
  upsert: (data) => API.post('/settings/currency-rates', data),
};

export const companySettings = {
  get: () => API.get('/settings/company'),
  save: (data) => API.post('/settings/company', data),
};

// Sales Persons
export const salesPersons = {
  getAll: () => API.get('/salespersons'),
  create: (data) => API.post('/salespersons', data),
};

// Quotations
export const quotations = {
  getAll: (salesPersonId) => API.get('/quotations', { params: { sales_person_id: salesPersonId } }),
  create: (data) => API.post('/quotations', data),
  update: (id, data) => API.put(`/quotations/${id}`, data),
  delete: (id) => API.delete(`/quotations/${id}`),
  sendCatalogue: (id) => API.post(`/quotations/${id}/send-catalogue`),
  updateStatus: (id, status) => API.put(`/quotations/${id}/status`, null, { params: { status } }),
  newVersion: (id) => API.post(`/quotations/${id}/new-version`),
  getVersions: (id) => API.get(`/quotations/${id}/versions`),
  downloadPdf: (id) => {
    fetch(`${process.env.REACT_APP_BACKEND_URL}/api/quotations/${id}/pdf?t=${Date.now()}`, { credentials: 'include', cache: 'no-store' })
      .then(async r => {
        // The server names the file "<School Name>_<Quote No>.pdf"
        const cd = r.headers.get('Content-Disposition') || '';
        const star = /filename\*=UTF-8''([^;]+)/i.exec(cd);
        const plain = /filename="?([^";]+)"?/i.exec(cd);
        let name = `Quotation_${id}.pdf`;
        try { name = star ? decodeURIComponent(star[1]) : (plain ? plain[1] : name); } catch { /* keep fallback */ }
        return { blob: await r.blob(), name };
      })
      .then(({ blob, name }) => { const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; document.body.appendChild(a); a.click(); document.body.removeChild(a); });
  },
  backfillLeads: () => API.post('/quotations/backfill-leads'),
  uploadPo: (id, file, { po_number = '', po_date = '' } = {}) => {
    const fd = new FormData();
    fd.append('file', file);
    if (po_number) fd.append('po_number', po_number);
    if (po_date) fd.append('po_date', po_date);
    return API.post(`/quotations/${id}/upload-po`, fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  updatePoStatus: (id, po_status, notes = '') => API.put(`/quotations/${id}/po-status`, { po_status, notes }),
  removePo: (id) => API.delete(`/quotations/${id}/po`),
};

// Schools
export const schools = {
  getAll: () => API.get('/schools'),
  create: (data) => API.post('/schools', data),
  update: (id, data) => API.put(`/schools/${id}`, data),
  delete: (id, force = false) => API.delete(`/schools/${id}`, { params: { force } }),
  getProfile: (id) => API.get(`/schools/${id}/profile`),
  assign: (id, data) => API.post(`/schools/${id}/assign`, data),
  bulkAssign: (data) => API.post('/schools/bulk-assign', data),
  // {school_ids, tag_ids, action: 'add'|'remove', include_people}. The Schools
  // bar used to call `schools.bulkTagSchools`, which only ever existed on
  // `mailRuns` — so its "Add tag" failed every time.
  bulkTag: (data) => API.post('/schools/bulk-tag', data),
  backfillOwners: () => API.post('/schools/backfill-owners'),
  // Owner-only (info@smartshape.in): cascade hard-delete + preview
  cascadePreview: (id) => API.get(`/schools/${id}/cascade-preview`),
  cascadeDelete: (id, reason = '') => API.delete(`/schools/${id}/cascade`, { params: { reason } }),
};

// CRM data-cleanup / maintenance (O19-O20) — admin-readable audit, superadmin-only
// guarded bulk-delete. Every delete call defaults dry_run:true server-side too;
// the caller must pass dry_run explicitly to actually delete.
export const crmMaintenance = {
  blankSchoolsAudit: () => API.get('/crm/maintenance/blank-schools-audit'),
  bulkDeleteSchools: (data) => API.post('/crm/maintenance/schools/bulk-delete', data),
  deleteBlankChildlessSchools: (data) => API.post('/crm/maintenance/schools/delete-blank-childless', data),
  // CRM Data Health (integrity suite) — read-only scan + guarded, dry-run-first
  // migrations/repairs. Every write endpoint here defaults dry_run:true
  // server-side too; the caller must pass dry_run explicitly to write.
  integrityDetect: () => API.get('/crm/maintenance/integrity-detect'),
  duplicateSchools: () => API.get('/crm/maintenance/duplicate-schools'),
  duplicateSchoolsFuzzy: () => API.get('/crm/maintenance/duplicate-schools/fuzzy'),
  dismissDuplicatePair: (a_id, b_id) => API.post('/crm/maintenance/duplicate-schools/dismiss', { a_id, b_id }),
  exportDuplicatesXlsx: () => API.get('/crm/maintenance/duplicate-schools/export.xlsx', { responseType: 'blob' }),
  applyDuplicateReview: (formData) => API.post('/crm/maintenance/duplicate-schools/apply', formData, { headers: { 'Content-Type': 'multipart/form-data' } }),
  mergeSchools: (data) => API.post('/crm/maintenance/schools/merge', data),
  mergeLog: () => API.get('/crm/maintenance/schools/merge-log'),
  undoMerge: (id) => API.post(`/crm/maintenance/schools/merge/${id}/undo`),
  repairPhones: (data) => API.post('/crm/maintenance/repair/phones', data),
  unifyLinks: (data) => API.post('/crm/maintenance/migrate/unify-links', data),
  repairDanglingContactLinks: (data) => API.post('/crm/maintenance/repair/dangling-contact-links', data),
};

// Contacts
export const contacts = {
  getAll: () => API.get('/contacts'),
  create: (data) => API.post('/contacts', data),
  update: (id, data) => API.put(`/contacts/${id}`, data),
  delete: (id) => API.delete(`/contacts/${id}`),
  // Owner-only (info@smartshape.in): cascade hard-delete + preview
  cascadePreview: (id) => API.get(`/contacts/${id}/cascade-preview`),
  cascadeDelete: (id, reason = '') => API.delete(`/contacts/${id}/cascade`, { params: { reason } }),
  convertToLead: (id, data) => API.post(`/contacts/${id}/convert-to-lead`, data),
  addTag: (contactId, tagId) => API.post(`/contacts/${contactId}/tags`, { tag_id: tagId }),
  removeTag: (contactId, tagId) => API.delete(`/contacts/${contactId}/tags/${tagId}`),
  getActivity: (id) => API.get(`/contacts/${id}/activity`),
  logCall: (id, data) => API.post(`/contacts/${id}/calls`, data),
  addFollowup: (id, data) => API.post(`/contacts/${id}/followups`, data),
  completeFollowup: (id, followupId, data = {}) =>
    API.patch(`/contacts/${id}/followups/${followupId}/complete`, data),
  listFollowups: (id) => API.get('/followups', { params: { contact_id: id } }),
  bulkTag: (data) => API.post('/contacts/bulk-tag', data),
  bulkAssign: (data) => API.post('/contacts/bulk-assign', data),
  importCsv: (file, { tagIds = [], globalNotes = '' } = {}) => {
    const fd = new FormData();
    fd.append('file', file);
    if (tagIds.length > 0) fd.append('tag_ids', tagIds.join(','));
    if (globalNotes) fd.append('global_notes', globalNotes);
    return API.post('/contacts/import', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
};

// Groups
export const groups = {
  getAll: () => API.get('/groups'),
  create: (data) => API.post('/groups', data),
  update: (id, data) => API.put(`/groups/${id}`, data),
  delete: (id) => API.delete(`/groups/${id}`),
};

// Sources
export const sources = {
  getAll: () => API.get('/sources'),
  create: (data) => API.post('/sources', data),
  update: (id, data) => API.put(`/sources/${id}`, data),
  delete: (id) => API.delete(`/sources/${id}`),
};

export const dealTypes = {
  getAll: () => API.get('/deal-types'),
  create: (data) => API.post('/deal-types', data),
  update: (id, data) => API.put(`/deal-types/${id}`, data),
  delete: (id) => API.delete(`/deal-types/${id}`),
};

export const brochures = {
  share: (data) => API.post('/brochures/share', data),
  listShares: (params = {}) => API.get('/brochures/shares', { params }),
  library: () => API.get('/brochures'),
  upload: (formData) => API.post('/brochures', formData, { headers: { 'Content-Type': 'multipart/form-data' } }),
  remove: (id) => API.delete(`/brochures/${id}`),
};

export const engagement = {
  dashboard: (days = 30) => API.get('/engagement/dashboard', { params: { days } }),
  attribution: (days = 90) => API.get('/engagement/attribution', { params: { days } }),
  drill: (metric, value = '', days = 30, extra = {}) => API.get('/engagement/drill', { params: { metric, value, days, ...extra } }),
};

export const mailAreas = {
  getAll: () => API.get('/mail-areas'),
  create: (data) => API.post('/mail-areas', data),
  delete: (id) => API.delete(`/mail-areas/${id}`),
  autoAssign: (id) => API.post(`/mail-areas/${id}/auto-assign`),
  schools: (id) => API.get(`/mail-areas/${id}/schools`),
};

// D3: one shared Materials list behind the drip step editor AND the mail-run
// piece picker. `remove` is a soft delete — legacy steps keep working. Pass
// `{ all: 1 }` to `list` for the admin editor, which must also show retired
// materials so they can be brought back.
export const mailMaterials = {
  list: (params = {}) => API.get('/mail-materials', { params }),
  create: (data) => API.post('/mail-materials', data),
  update: (id, data) => API.put(`/mail-materials/${id}`, data),
  remove: (id) => API.delete(`/mail-materials/${id}`),
};
// Plan-era aliases: the same calls under the names the plan and its tests use.
mailMaterials.getAll = mailMaterials.list;
mailMaterials.deactivate = mailMaterials.remove;

export const mailRuns = {
  getAll: () => API.get('/mail-runs'),
  get: (id) => API.get(`/mail-runs/${id}`),
  create: (data) => API.post('/mail-runs', data),
  updateStatus: (id, status) => API.put(`/mail-runs/${id}/status`, { status }),
  addresses: (id) => API.get(`/mail-runs/${id}/addresses`),
  remove: (id) => API.delete(`/mail-runs/${id}`),
  syncSchools: (id, rows) => API.post(`/mail-runs/${id}/sync-schools`, { rows }),
  // _ts cache-buster: force a fresh PDF each print (browsers/PWA cache identical blob URLs,
  // which made a re-print keep an old logo-less sticker).
  stickers: (id, params = {}) => API.get(`/mail-runs/${id}/stickers.pdf`, { params: { ...params, _ts: Date.now() }, responseType: 'blob' }),
  exportCsv: (id) => API.get(`/mail-runs/${id}/export.csv`, { responseType: 'blob' }),
  analytics: () => API.get('/mail-runs/analytics'),
  // Plan vs actual: what really went into the post
  verify: (id, payload) => API.post(`/mail-runs/${id}/verify`, payload),
  undoVerify: (id, touch_ids) => API.post(`/mail-runs/${id}/verify`, { undo: true, touch_ids }),
  replan: (id, payload) => API.post(`/mail-runs/${id}/replan`, payload),
  gapReport: (params = {}) => API.get('/mail-runs/gap-report', { params }),
  // D5: everything owed to the post office, across every run and every drip.
  // params: {status, sequence_id, owner, from, to, q}
  toPost: (params = {}) => API.get('/mail-runs/to-post', { params }),
  // Tick a cross-run selection in ONE call: the server groups the touches by the
  // run each one really belongs to and walks the same _do_verify path per run.
  // rows: [{touch_id, verify_status, posted_date?, reason?}]
  verifyTouches: (rows, posted_date = '') => API.post('/mail-runs/verify-touches', { rows, posted_date }),
  undoTouches: (touch_ids) => API.post('/mail-runs/verify-touches', { undo: true, touch_ids }),
  bulkTagSchools: (data) => API.post('/schools/bulk-tag', data),
  // Thin cross-owner search for the lead and quotation pickers: name, city and
  // owner only. getAll() is own-scoped, which is right for the CRM list and is
  // what made reps create a duplicate rather than find the school.
  lookup: (q) => API.get('/schools/lookup', { params: { q } }),
  // Classify every school prospect/customer/dormant from its orders. Kept
  // current on each order event; this fills in the history that predates that.
  backfillLifecycle: () => API.post('/schools/backfill-lifecycle'),
  // Schools whose usual gap between orders has elapsed again. Derived on read
  // from order history, so it is never stale and creates nothing.
  reorderDue: () => API.get('/crm/reorder-due'),
  recordWaConsent: (data) => API.post('/schools/wa-consent', data),
  todayQueue: (date) => API.get('/mail-runs/today-queue', { params: date ? { date } : {} }),
  queueStickers: (params = {}) => API.get('/mail-runs/queue-stickers.pdf', { params: { ...params, _ts: Date.now() }, responseType: 'blob' }),
  import: (file, { name = '', piece_type = 'brochure', send_date = '' } = {}) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('name', name);
    fd.append('piece_type', piece_type);
    fd.append('send_date', send_date);
    return API.post('/mail-runs/import', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
};

export const activityTypes = {
  getAll: () => API.get('/activity-types'),
  create: (data) => API.post('/activity-types', data),
  update: (id, data) => API.put(`/activity-types/${id}`, data),
  delete: (id) => API.delete(`/activity-types/${id}`),
};

export const activities = {
  list: (params = {}) => API.get('/activities', { params }),
  scorecard: () => API.get('/activities/scorecard'),
  hotLeads: () => API.get('/activities/hot-leads'),
  bulk: (data) => API.post('/activities/bulk', data),
  update: (id, data) => API.put(`/activities/${id}`, data),
  delete: (id) => API.delete(`/activities/${id}`),
};

// Contact Roles
export const contactRoles = {
  getAll: () => API.get('/contact-roles'),
  create: (data) => API.post('/contact-roles', data),
  update: (id, data) => API.put(`/contact-roles/${id}`, data),
  delete: (id) => API.delete(`/contact-roles/${id}`),
};

// Greeting Rules
export const greetingRules = {
  getAll: () => API.get('/greetings/rules'),
  create: (data) => API.post('/greetings/rules', data),
  update: (id, data) => API.put(`/greetings/rules/${id}`, data),
  delete: (id) => API.delete(`/greetings/rules/${id}`),
  logs: (params) => API.get('/greetings/logs', { params }),
};

// Demo seeder
export const demo = {
  seedMarketing: () => API.post('/demo/marketing'),
  clearMarketing: () => API.delete('/demo/marketing'),
};

// WhatsApp Marketing
export const whatsApp = {
  // Templates
  getTemplates:   ()       => API.get('/whatsapp/templates'),
  createTemplate: (data)   => API.post('/whatsapp/templates', data),
  updateTemplate: (id, d)  => API.put(`/whatsapp/templates/${id}`, d),
  deleteTemplate: (id)     => API.delete(`/whatsapp/templates/${id}`),
  // Campaigns
  getCampaigns:   ()       => API.get('/whatsapp/campaigns'),
  createCampaign: (data)   => API.post('/whatsapp/campaigns', data),
  updateCampaign: (id, d)  => API.put(`/whatsapp/campaigns/${id}`, d),
  deleteCampaign: (id)     => API.delete(`/whatsapp/campaigns/${id}`),
  launchCampaign: (id)     => API.post(`/whatsapp/campaigns/${id}/launch`),
  // Analytics & queue
  getAnalytics:   ()       => API.get('/whatsapp/analytics'),
  getQueue:       (params) => API.get('/whatsapp/queue', { params }),
  getProvider:    ()       => API.get('/whatsapp/provider'),
  saveProvider:   (data)   => API.post('/whatsapp/provider', data),
  // Company number's state, read-only ({state: open|connecting|close}). Numbers are managed
  // through `waNumbers` (Settings → WhatsApp and My WhatsApp) since W1.
  instanceStatus:  ()           => API.get('/whatsapp/instance/status'),
  // ── Attachments ───────────────────────────────────────────────────────────
  uploadAttachment: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return API.post('/whatsapp/attachments/upload', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  listAttachments: () => API.get('/whatsapp/attachments'),
};

// WhatsApp team numbers (spec 2026-09-24, W1): my own number, and admin control of every number.
export const waNumbers = {
  me:              ()             => API.get('/wa/me'),
  link:            (data)         => API.post('/wa/me/link', data),
  relink:          ()             => API.post('/wa/me/relink'),
  unlink:          ()             => API.post('/wa/me/unlink'),
  instances:       ()             => API.get('/wa/instances'),
  linkCompany:     (data)         => API.post('/wa/instances/company', data),
  pause:           (name, reason) => API.post(`/wa/instances/${encodeURIComponent(name)}/pause`, { reason }),
  resume:          (name)         => API.post(`/wa/instances/${encodeURIComponent(name)}/resume`),
  unlinkInstance:  (name)         => API.post(`/wa/instances/${encodeURIComponent(name)}/unlink`),
  setProxy:        (name, data)   => API.put(`/wa/instances/${encodeURIComponent(name)}/proxy`, data),
  updateInstance:  (name, data)   => API.put(`/wa/instances/${encodeURIComponent(name)}`, data),
  getSettings:     ()             => API.get('/wa/settings'),
  saveSettings:    (data)         => API.put('/wa/settings', data),
  getDefaultProxy: ()             => API.get('/whatsapp/proxy-config'),
  saveDefaultProxy:(data)         => API.post('/whatsapp/proxy-config', data),
};

// WhatsApp team inbox (W2)
export const waInbox = {
  chats:        (params)            => API.get('/wa/chats', { params }),
  messages:     (chatId, params)    => API.get(`/wa/chats/${encodeURIComponent(chatId)}/messages`, { params }),
  send:         (chatId, data)      => API.post(`/wa/chats/${encodeURIComponent(chatId)}/send`, data),
  read:         (chatId)            => API.post(`/wa/chats/${encodeURIComponent(chatId)}/read`),
  resolve:      (chatId)            => API.post(`/wa/chats/${encodeURIComponent(chatId)}/resolve`),
  reopen:       (chatId)            => API.post(`/wa/chats/${encodeURIComponent(chatId)}/reopen`),
  assign:       (chatId, email)     => API.post(`/wa/chats/${encodeURIComponent(chatId)}/assign`, { email }),
  addNote:      (chatId, text)      => API.post(`/wa/chats/${encodeURIComponent(chatId)}/notes`, { text }),
  link:         (chatId, data)      => API.post(`/wa/chats/${encodeURIComponent(chatId)}/link`, data),
  byRecord:     (params)            => API.get('/wa/messages', { params }),
  unreadCount:  ()                  => API.get('/wa/unread-count'),
  streamUrl:    ()                  => `${BACKEND_URL}/api/wa/stream`,
  templates:    ()                  => API.get('/whatsapp-templates'),
  // {template_id, contact_id?, school_id?, lead_id?} -> {body, phone, context}; the composer
  // pre-fills the textarea with `body` so the rep can edit before sending.
  renderTemplate: (data)            => API.post('/whatsapp/render-template', data),
  uploadAttachment: (file) => { const fd = new FormData(); fd.append('file', file);
    return API.post('/whatsapp/attachments/upload', fd, { headers: { 'Content-Type': 'multipart/form-data' } }); },
};

// Email Marketing
export const email = {
  getTemplates:   ()       => API.get('/email/templates'),
  createTemplate: (data)   => API.post('/email/templates', data),
  updateTemplate: (id, d)  => API.put(`/email/templates/${id}`, d),
  deleteTemplate: (id)     => API.delete(`/email/templates/${id}`),
  getCampaigns:   ()       => API.get('/email/campaigns'),
  createCampaign: (data)   => API.post('/email/campaigns', data),
  updateCampaign: (id, d)  => API.put(`/email/campaigns/${id}`, d),
  deleteCampaign: (id)     => API.delete(`/email/campaigns/${id}`),
  launchCampaign: (id)     => API.post(`/email/campaigns/${id}/launch`),
  getAnalytics:   ()       => API.get('/email/analytics'),
  getQueue:       (params) => API.get('/email/queue', { params }),
  sendNow:        (payload) => API.post('/email/send-now', payload),
  sendTest:       (payload) => API.post('/email/send-test', payload),
  previewAudience:    (audience_filter) => API.post('/email/audience/preview', { audience_filter }),
  getAudienceOptions: ()                => API.get('/email/audience/options'),
};

// Drip Sequences
export const dripSequences = {
  getAll: () => API.get('/drip/sequences'),
  create: (data) => API.post('/drip/sequences', data),
  update: (id, data) => API.put(`/drip/sequences/${id}`, data),
  delete: (id) => API.delete(`/drip/sequences/${id}`),
  enroll: (data) => API.post('/drip/enroll', data),
  enrollSchools: (data) => API.post('/drip/enroll-schools', data),
  // Contacts directly — {sequence_id, contact_ids} or {sequence_id, tag_id}. No
  // lead is created. Returns {requested, enrolled, skipped_duplicate,
  // skipped_not_visible, skipped_missing, no_channel, starting_now}.
  enrollContacts: (data) => API.post('/drip/enroll-contacts', data),
  // params: {lead_id} | {contact_id} | {sequence_id} | {status}
  enrollments: (params) => API.get('/drip/enrollments', { params }),
  cancelEnrollment: (id) => API.put(`/drip/enrollments/${id}/cancel`),
  resumeEnrollment: (id) => API.put(`/drip/enrollments/${id}/resume`),
  deliveries: (id, params = {}) => API.get(`/drip/sequences/${id}/deliveries`, { params }),
  forSchool: (schoolId) => API.get(`/schools/${schoolId}/drips`),
};

// Tags
export const tags = {
  getAll: () => API.get('/tags'),
  create: (data) => API.post('/tags', data),
  update: (id, data) => API.put(`/tags/${id}`, data),
  delete: (id) => API.delete(`/tags/${id}`),
};

// Leads / CRM
export const leads = {
  getAll: () => API.get('/leads'),
  // Paginated envelope — pass page/limit (+ stage/owner/tag/search/sort) to get
  // {leads, total, page, pages, limit, facets} back from GET /leads. Omitting
  // page/limit entirely hits the legacy bare-array branch on the backend; this
  // client method always sends at least one of them, so callers always get the
  // envelope shape. See routes/crm_routes.py get_leads() for the contract.
  list: (params = {}) => API.get('/leads', { params: { page: 1, limit: 50, ...params } }),
  search: (params) => API.get('/leads/search', { params }),
  create: (data) => API.post('/leads', data),
  update: (id, data) => API.put(`/leads/${id}`, data),
  delete: (id) => API.delete(`/leads/${id}`),
  getNotes: (id) => API.get(`/leads/${id}/notes`),
  addNote: (id, data) => API.post(`/leads/${id}/notes`, data),
  forecast: () => API.get('/leads/forecast'),
  funnel: (params) => API.get('/leads/funnel', { params }),
  needsAttention: () => API.get('/leads/needs-attention'),
  scheduleDemo: (id, data) => API.post(`/leads/${id}/schedule-demo`, data),
  autoAssign: (leadIds) => API.post('/leads/auto-assign', leadIds ? { lead_ids: leadIds } : {}),
  backfillContacts: () => API.post('/leads/backfill-contacts'),
  reassign: (data) => API.post('/leads/reassign', data),
  bulkAssign: (data) => API.post('/leads/bulk-assign', data),
  bulkTag: (data) => API.post('/leads/bulk-tag', data),
  bulkStage: (data) => API.post('/leads/bulk-stage', data),
  lock: (id, isLocked) => API.post(`/leads/${id}/lock`, { is_locked: isLocked }),
  importCsv: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return API.post('/leads/import', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
};

// Pipeline settings (probabilities, idle limits, lost reasons, digest)
export const pipelineSettings = {
  get: () => API.get('/pipeline-settings'),
  update: (data) => API.put('/pipeline-settings', data),
};

// School type master (CBSE, ICSE, Cambridge, ...)
export const schoolTypes = {
  getAll: () => API.get('/school-types'),
  create: (data) => API.post('/school-types', data),
  update: (id, data) => API.put(`/school-types/${id}`, data),
  delete: (id) => API.delete(`/school-types/${id}`),
};

// Interested-product master (custom/individual entries; packages are the primary options)
// Product offers (promotions with a discount %) a quote for this package can apply
export const offersApi = {
  forPackage: (packageId) => API.get(`/offers/package/${packageId}`),
};

// Catalogue Master — saved catalogues emailed without a quotation
export const catalogues = {
  list: () => API.get('/catalogues'),
  create: (data) => API.post('/catalogues', data),
  update: (id, data) => API.put(`/catalogues/${id}`, data),
  remove: (id) => API.delete(`/catalogues/${id}`),
  preview: (id) => API.get(`/catalogues/${id}/preview`),
  send: (id, data) => API.post(`/catalogues/${id}/send`, data),
  publicGet: (token) => API.get(`/public/catalogue-share/${token}`),
  publicSubmit: (token, data) => API.post(`/public/catalogue-share/${token}/submit`, data),
};

// Quotation Requests — public form + team list
export const quoteRequests = {
  publicCatalogue: () => API.get('/public/quote-request/catalogue'),
  submit: (data) => API.post('/public/quote-request', data),
  list: (status) => API.get('/quotation-requests', { params: status ? { status } : {} }),
  get: (id) => API.get(`/quotation-requests/${id}`),
  update: (id, data) => API.put(`/quotation-requests/${id}`, data),
};

// Past purchases (old orders before / outside the app) + merged purchase history
export const pastPurchases = {
  history: (schoolId) => API.get(`/schools/${schoolId}/purchase-history`),
  create: (data) => API.post('/past-purchases', data),
  update: (id, data) => API.put(`/past-purchases/${id}`, data),
  remove: (id) => API.delete(`/past-purchases/${id}`),
  template: () => API.get('/past-purchases/template', { responseType: 'blob' }),
  importFile: (file, dryRun) => {
    const fd = new FormData();
    fd.append('file', file);
    return API.post('/past-purchases/import', fd, { params: { dry_run: dryRun } });
  },
};

// Generic lookup masters — School Category, Product Category, Package Type, …
// MIS Reports — catalogue, run, and download (Excel / PDF) with the server's file name
export const misReports = {
  catalogue: () => API.get('/mis/reports'),
  dashboard: (params) => API.get('/mis/dashboard', { params }),
  getSchedule: () => API.get('/mis/schedule'),
  saveSchedule: (data) => API.put('/mis/schedule', data),
  sendNow: (kind) => API.post('/mis/schedule/send-now', { kind }),
  run: (key, params) => API.get(`/mis/reports/${key}`, { params }),
  download: (key, params) => API.get(`/mis/reports/${key}`, { params: { ...params, t: Date.now() }, responseType: 'blob' }).then(res => {
    const cd = res.headers['content-disposition'] || '';
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd) || /filename="?([^";]+)"?/i.exec(cd);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(res.data);
    a.download = m ? decodeURIComponent(m[1]) : `${key}.${params.format}`;
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
  }),
};

// Service desk — complaints & returns
export const service = {
  meta: () => API.get('/service/meta'),
  list: (params) => API.get('/service/tickets', { params }),
  summary: () => API.get('/service/summary'),
  get: (id) => API.get(`/service/tickets/${id}`),
  create: (data) => API.post('/service/tickets', data),
  act: (id, data) => API.post(`/service/tickets/${id}/action`, data),
  schoolOrders: (schoolId) => API.get(`/service/school-orders/${schoolId}`),
  saveSettings: (data) => API.put('/service/settings', data),
  links: (schoolId) => API.get('/service/links', { params: schoolId ? { school_id: schoolId } : {} }),
  statusLink: (id) => API.get(`/service/tickets/${id}/status-link`),
  addPhotos: (id, files) => { const fd = new FormData(); [...files].forEach(f => fd.append('files', f)); return API.post(`/service/tickets/${id}/photos`, fd); },
};

// Customer complaint link — public, no login
export const servicePublic = {
  form: (token) => API.get('/public/complaint/form', { params: token ? { s: token } : {} }),
  submit: (data) => API.post('/public/complaint', data),
  status: (track) => API.get(`/public/complaint/status/${track}`),
  addPhotos: (track, files) => { const fd = new FormData(); [...files].forEach(f => fd.append('files', f)); return API.post(`/public/complaint/${track}/photos`, fd); },
};

export const dataEntry = {
  save: (rows) => API.post('/data-entry/rows', { rows }),
  check: (rows) => API.post('/data-entry/check', { rows }),
  existing: (q, incomplete) => API.get('/data-entry/existing', { params: { q: q || '', limit: incomplete ? 300 : 100, incomplete: !!incomplete } }),
  incompleteSummary: () => API.get('/data-entry/incomplete/summary'),
  markVerified: (schoolId) => API.post(`/data-entry/schools/${schoolId}/verified`),
  createIncompleteTasks: () => API.post('/data-entry/incomplete/create-tasks'),
};

export const lookups = {
  lists: () => API.get('/lookups'),
  getAll: (key) => API.get(`/lookups/${key}`),
  create: (key, data) => API.post(`/lookups/${key}`, data),
  update: (key, id, data) => API.put(`/lookups/${key}/${id}`, data),
  remove: (key, id) => API.delete(`/lookups/${key}/${id}`),
};

export const interestedProducts = {
  getAll: () => API.get('/interested-products'),
  create: (data) => API.post('/interested-products', data),
  delete: (id) => API.delete(`/interested-products/${id}`),
};

// Follow-ups
export const followups = {
  getAll: (leadId) => API.get('/followups', { params: { lead_id: leadId } }),
  create: (data) => API.post('/followups', data),
  update: (id, data) => API.put(`/followups/${id}`, data),
};

// Training / Workshop sessions
export const training = {
  sessions:      ()       => API.get('/training/sessions'),
  updateSession: (id, d)  => API.put(`/training/sessions/${id}`, d),
};

// Tasks / Follow-ups
export const tasks = {
  getAll: () => API.get('/tasks'),
  create: (data) => API.post('/tasks', data),
  update: (id, data) => API.put(`/tasks/${id}`, data),
  delete: (id) => API.delete(`/tasks/${id}`),
};

// Stock
export const stock = {
  createMovement: (data) => API.post('/stock/movement', data),
  quickAdjust: (data) => API.post('/stock/quick-adjust', data),
  getMovements: () => API.get('/stock/movements'),
  deleteMovement: (id) => API.delete(`/stock/movements/${id}`),
};

// Purchase Alerts
export const alerts = {
  getAll: (status) => API.get('/purchase-alerts', { params: { status } }),
  updateStatus: (id, status) => API.put(`/purchase-alerts/${id}/status`, null, { params: { status } }),
};

// Analytics
export const analytics = {
  getDashboard:  () => API.get('/analytics/dashboard'),
  getCharts:     () => API.get('/analytics/charts'),
  getConversion: () => API.get('/analytics/conversion'),
};

// Sales - Attendance
export const attendance = {
  checkIn: (data) => API.post('/sales/attendance/check-in', data),
  checkOut: (lat, lng) => API.post('/sales/attendance/check-out', null, { params: { lat, lng } }),
  getAll: () => API.get('/sales/attendance'),
  getToday: () => API.get('/sales/attendance/today'),
  summary: (params = {}) => API.get('/sales/attendance/summary', { params }),
};

// Sales - Visits
export const visits = {
  getAll: () => API.get('/sales/visits'),
  create: (data) => API.post('/sales/visits', data),
  checkIn: (id, lat, lng) => API.post(`/sales/visits/${id}/check-in`, null, { params: { lat, lng } }),
  update: (id, data) => API.put(`/sales/visits/${id}`, data),
  scanCard: (image_base64, media_type) => API.post('/sales/scan-card', { image_base64, media_type }),
};

export const journeyApi = {
  start:   (data)              => API.post('/sales/journey/start', data),
  active:  ()                  => API.get('/sales/journey/active'),
  arrive:  (id, data)          => API.post(`/sales/journey/${id}/arrive`, data),
  depart:  (id, data)          => API.post(`/sales/journey/${id}/depart`, data),
  end:     (id, data)          => API.post(`/sales/journey/${id}/end`, data),
  history: (date = '')         => API.get('/sales/journeys', { params: date ? { date } : {} }),
};

// Sales - Expenses
export const expenses = {
  getAll: (monthYear) => API.get('/sales/expenses', { params: { month_year: monthYear } }),
  create: (data) => API.post('/sales/expenses', data),
  submitReimbursement: (monthYear) => API.post('/sales/expenses/submit-reimbursement', null, { params: { month_year: monthYear } }),
};

// Payroll
export const payroll = {
  getReimbursements: (monthYear) => API.get('/payroll/reimbursements', { params: { month_year: monthYear } }),
  approve: (id) => API.put(`/payroll/reimbursements/${id}/approve`),
  reject: (id, notes) => API.put(`/payroll/reimbursements/${id}/reject`, null, { params: { notes } }),
};

// Catalogue (public)
export const catalogue = {
  get: (token) => axios.get(`${process.env.REACT_APP_BACKEND_URL}/api/catalogue/${token}`),
  // selections: [{ die_id, quantity }]
  submit: (token, selections) => axios.post(`${process.env.REACT_APP_BACKEND_URL}/api/catalogue/${token}/submit`, { selections }),
};

// AI
export const ai = {
  getInsights: (query) => API.post('/ai/insights', null, { params: { query } }),
};

// Notifications
export const notifications = {
  getAll: () => API.get('/notifications'),
  markAllRead: () => API.put('/notifications/read-all'),
};

// Conversion Analytics
export const conversionAnalytics = {
  get: () => API.get('/analytics/conversion'),
};

// Orders
export const orders = {
  getAll: () => API.get('/orders'),
  get: (id) => API.get(`/orders/${id}`),
  create: (data) => API.post('/orders', data),
  updateStatus: (id, data) => API.put(`/orders/${id}/status`, data),
  updateProductionStage: (id, stage, note) => API.put(`/orders/${id}/production-stage`, { production_stage: stage, note }),
  recordPayment: (id, data) => API.post(`/orders/${id}/payment`, data),
  getPayments: (id) => API.get(`/orders/${id}/payments`),
  // Manage Selection (staff, pre-dispatch)
  addItem: (id, data) => API.post(`/orders/${id}/items`, data),
  updateItemQty: (id, itemId, quantity) => API.put(`/orders/${id}/items/${itemId}`, { quantity }),
  removeItem: (id, itemId) => API.delete(`/orders/${id}/items/${itemId}`),
  exportOne: (id, fmt) => API.get(`/orders/${id}/export`, { params: { format: fmt }, responseType: 'blob' }),
  exportBulk: (ids, fmt) => API.post('/orders/export', { order_ids: ids, format: fmt }, { responseType: 'blob' }),
  // Soft cancel / reopen (admin + accounts) — 'not finalising', reversible
  cancel: (id, reason = '') => API.post(`/orders/${id}/cancel`, { reason }),
  reopen: (id) => API.post(`/orders/${id}/reopen`),
  // Owner-only (info@smartshape.in): permanent delete
  delete: (id, reason = '') => API.delete(`/orders/${id}`, { params: { reason } }),
  // Awaiting-confirmation lifecycle (school/teacher submitted, staff review)
  confirm: (id) => API.post(`/orders/${id}/confirm`),
  reject: (id, reason) => API.post(`/orders/${id}/reject`, { reason }),
  logCall: (id, data) => API.post(`/orders/${id}/calls`, data),
  getCalls: (id) => API.get(`/orders/${id}/calls`),
};

// Invoices — bulk JSON/XML import auto-mapped to school + sales order
export const invoices = {
  list: (params) => API.get('/invoices', { params }),
  bulkImport: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return API.post('/invoices/bulk-import', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  map: (id, data) => API.post(`/invoices/${id}/map`, data),
  remove: (id) => API.delete(`/invoices/${id}`),
  receivables: () => API.get('/invoices/receivables'),
  templateUrl: (fmt) => `${process.env.REACT_APP_BACKEND_URL}/api/invoices/import-template?format=${fmt}`,
};

// Trigger a browser download from an axios blob response (uses server filename).
export function downloadBlob(res, fallbackName) {
  const blob = new Blob([res.data], { type: res.headers?.['content-type'] || 'application/octet-stream' });
  const cd = res.headers?.['content-disposition'] || '';
  const m = cd.match(/filename="?([^";]+)"?/);
  const name = (m && m[1]) || fallbackName || 'download';
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export const adminAnalytics = {
  funnel: () => API.get('/admin/funnel'),
};

let todayInflight = null;
export const todayActions = {
  // one request even when several listeners ask at the same moment
  get: () => (todayInflight || (todayInflight = API.get('/today/actions').finally(() => { todayInflight = null; }))),
  markDone: (data) => API.post('/today/mark-done', data),
};

// Holds
export const holds = {
  getAll: () => API.get('/holds'),
  release: (itemId) => API.post(`/holds/${itemId}/release`),
  confirm: (itemId) => API.post(`/holds/${itemId}/confirm`),
  bulkRelease: (itemIds) => API.post('/holds/bulk-release', { item_ids: itemIds }),
  recomputeReservations: () => API.post('/stock/recompute-reservations'),
};

// School Portal Auth
export const schoolAuth = {
  login: (data) => API.post('/school/auth/login', data),
  me: () => API.get('/school/me'),
  orders: () => API.get('/school/orders'),
  orderDetail: (id) => API.get(`/school/orders/${id}`),
  quotations: () => API.get('/school/quotations'),
  notifications: () => API.get('/school/notifications'),
  markRead: () => API.put('/school/notifications/read'),
  // Phase 1 — Access
  methods: (email) => API.get('/school/auth/methods', { params: { email } }),
  activateVerify: (token) => API.post('/school/auth/activate/verify', { token }),
  setPassword: (token, password) => API.post('/school/auth/set-password', { token, password }),
  requestMagic: (email) => API.post('/school/auth/magic-link/request', { email }),
  forgot: (email) => API.post('/school/auth/forgot', { email }),
  googleStartUrl: () => `${API.defaults.baseURL}/school/auth/google/start`,
  // Phase 2 — Customer portal
  payments: () => API.get('/school/payments'),
  documents: () => API.get('/school/documents'),
  getProfile: () => API.get('/school/profile'),
  updateProfile: (data) => API.put('/school/profile', data),
  addContact: (data) => API.post('/school/contacts', data),
  reorder: (data) => API.post('/school/reorder', data),
  uploadPO: (quotationId, file) => {
    const fd = new FormData();
    fd.append('file', file);
    return API.post(`/school/quotations/${quotationId}/po`, fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  // Portal Reorder — real item-picker (alongside the free-text box for anything not in the catalogue)
  browseCatalogue: () => API.get('/school/catalogue'),
  submitCatalogue: (selections) => API.post('/school/catalogue/submit', { selections }),
};

// Full URL for a school document download path (path already starts with /api)
export const schoolDocUrl = (downloadUrl) =>
  downloadUrl?.startsWith('http') ? downloadUrl : `${process.env.REACT_APP_BACKEND_URL}${downloadUrl}`;

// School manages its teacher sub-accounts (uses the school session)
export const schoolTeachers = {
  list: () => API.get('/school/teachers'),
  create: (data) => API.post('/school/teachers', data),
  update: (id, data) => API.put(`/school/teachers/${id}`, data),
  resendInvite: (id) => API.post(`/school/teachers/${id}/resend-invite`),
};

// Teacher (school sub-account) auth + session
export const teacherAuth = {
  login: (data) => API.post('/teacher/auth/login', data),
  activateVerify: (token) => API.post('/teacher/auth/activate/verify', { token }),
  setPassword: (token, password) => API.post('/teacher/auth/set-password', { token, password }),
  forgot: (email) => API.post('/teacher/auth/forgot', { email }),
  me: () => API.get('/teacher/me'),
};

// Phase 3 — Training calendar + videos (shared by school & teacher portals)
export const portalTraining = {
  sessions: () => API.get('/portal/training'),
  register: (id) => API.post(`/portal/training/${id}/register`),
  unregister: (id) => API.delete(`/portal/training/${id}/register`),
  videos: () => API.get('/portal/training-videos'),
  viewVideo: (id) => API.post(`/portal/training-videos/${id}/view`),
};
// 1:1 meetings: school vs teacher fetchers, + admin scheduler
export const portalMeetings = {
  forSchool: () => API.get('/school/meetings'),
  forTeacher: () => API.get('/teacher/meetings'),
};
export const adminMeetings = {
  create: (data) => API.post('/admin/portal-meetings', data),
  list: (params = {}) => API.get('/admin/portal-meetings', { params }),
  update: (id, data) => API.put(`/admin/portal-meetings/${id}`, data),
};

// Teacher videos + portal-shared gallery/competitions
export const teacherVideos = {
  sign: (data) => API.post('/teacher/videos/sign', data),
  create: (data) => API.post('/teacher/videos', data),
  list: () => API.get('/teacher/videos'),
  remove: (id) => API.delete(`/teacher/videos/${id}`),
  notifications: () => API.get('/teacher/notifications'),
};
export const portal = {
  gallery: (params = {}) => API.get('/gallery', { params }),
  competitions: () => API.get('/competitions'),
  competition: (id) => API.get(`/competitions/${id}`),
};

// Admin: School Portal inbox (school/teacher submissions + activity feed)
export const portalInbox = {
  get: () => API.get('/admin/portal-inbox'),
  summary: () => API.get('/admin/portal-inbox/summary'),
  markRead: (id) => API.put(`/admin/portal-inbox/notifications/${id}/read`),
  markAllRead: () => API.put('/admin/portal-inbox/notifications/read-all'),
  updateRequest: (id, status) => API.put(`/admin/school-requests/${id}`, { status }),
};

// Admin: teacher-content review + competitions
export const adminContent = {
  videos: (status = 'pending') => API.get('/admin/teacher-videos', { params: { status } }),
  approve: (id) => API.post(`/admin/teacher-videos/${id}/approve`),
  reject: (id, reason) => API.post(`/admin/teacher-videos/${id}/reject`, { reason }),
  createCompetition: (data) => API.post('/admin/competitions', data),
  listCompetitions: () => API.get('/admin/competitions'),
  updateCompetition: (id, data) => API.put(`/admin/competitions/${id}`, data),
  competitionEntries: (id) => API.get(`/admin/competitions/${id}/entries`),
  setWinners: (id, winner_video_ids) => API.post(`/admin/competitions/${id}/winners`, { winner_video_ids }),
};

/**
 * Upload a video file straight to Cloudinary using a backend-issued signature.
 * Returns { public_id, secure_url, thumbnail_url, duration, bytes }.
 */
export async function uploadVideoToCloudinary(file, onProgress) {
  const { data: sig } = await teacherVideos.sign({});
  const url = `https://api.cloudinary.com/v1_1/${sig.cloud_name}/${sig.resource_type}/upload`;
  const fd = new FormData();
  fd.append('file', file);
  fd.append('api_key', sig.api_key);
  fd.append('timestamp', sig.timestamp);
  fd.append('signature', sig.signature);
  fd.append('folder', sig.folder);
  const res = await new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100)); };
    xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve(JSON.parse(xhr.responseText)) : reject(new Error(xhr.responseText)));
    xhr.onerror = () => reject(new Error('Upload failed'));
    xhr.send(fd);
  });
  const thumb = res.secure_url ? res.secure_url.replace(/\.[^./]+$/, '.jpg') : '';
  return { public_id: res.public_id, secure_url: res.secure_url, thumbnail_url: thumb, duration: res.duration, bytes: res.bytes };
}

// Dispatches
export const dispatches = {
  getAll: () => API.get('/dispatches'),
  create: (data) => API.post('/dispatches', data),
  markDelivered: (id) => API.put(`/dispatches/${id}/delivered`),
  updateTracking: (id, data) => API.put(`/dispatches/${id}/tracking`, data),
};

// Import System
export const importSystem = {
  logs: () => API.get('/import/logs'),
};

// Dynamic master-data import (distinct paths to avoid the legacy /import shadow)
export const masterImport = {
  preview: (file, entityType) => {
    const fd = new FormData();
    fd.append('file', file);
    return API.post(`/master-import/preview?entity_type=${entityType}`, fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  execute: (payload) => API.post('/master-import/execute', payload),
  template: (withIds) => API.get(`/master-import/template?with_ids=${withIds ? 'true' : 'false'}`),
  exportJson: () => API.get('/master-import/export'),
  exportXlsx: () => API.get('/master-import/export.xlsx', { responseType: 'blob' }),
};

// CRM reports derived from order history — conversion by segment.
export const crmReports = {
  segmentPerformance: (attribute) =>
    API.get('/crm/segment-performance', { params: { attribute } }),
};

// Dynamic field definitions (used by master-data import)
export const fields = {
  list:   (entity) => API.get(`/fields${entity ? `?entity=${entity}` : ''}`),
  create: (body)   => API.post('/fields', body),
  update: (id, patch) => API.put(`/fields/${id}`, patch),
  remove: (id)     => API.delete(`/fields/${id}`),
};

// Activity Logs
export const activityLogs = {
  getAll: (params = {}) => API.get('/activity-logs', { params }),
};

// School password (admin)
export const schoolAdmin = {
  setPassword: (schoolId, password) => API.put(`/schools/${schoolId}/set-password`, { password }),
  resendInvite: (schoolId) => API.post(`/school/${schoolId}/resend-invite`),
};

// School Portal login-method settings (admin)
export const schoolPortalSettings = {
  get: () => API.get('/settings/school-portal'),
  save: (data) => API.post('/settings/school-portal', data),
};

// Settings
export const settingsApi = {
  getMenuLayout: () => API.get('/settings/menu-layout'),
  saveMenuLayout: (data) => API.put('/settings/menu-layout', data),
  getMyQuickMenu: () => API.get('/settings/my-quick-menu'),
  saveMyQuickMenu: (data) => API.put('/settings/my-quick-menu', data),
  getCompany: () => API.get('/settings/company'),
  saveCompany: (data) => API.post('/settings/company', data),
  uploadLogo: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return API.post('/settings/company/upload-logo', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  getEmail: () => API.get('/settings/email'),
  saveEmail: (data) => API.post('/settings/email', data),
  getWhatsApp: () => API.get('/settings/whatsapp'),
  saveWhatsApp: (data) => API.post('/settings/whatsapp', data),
  getAI: () => API.get('/settings/ai'),
  saveAI: (data) => API.post('/settings/ai', data),
  getDialler: () => API.get('/settings/ai-dialler'),
  saveDialler: (data) => API.put('/settings/ai-dialler', data),
};

// Integrations hub
export const integrationsApi = {
  status: () => API.get('/settings/integrations/status'),
  test: (which) => API.post(`/settings/integrations/${which}/test`),
};

// Telephony (Bonvoice click-to-call)
export const telephonyApi = {
  getConfig:    ()        => API.get('/settings/telephony'),
  saveConfig:   (body)    => API.put('/settings/telephony', body),
  rotateSecret: ()        => API.post('/settings/telephony/rotate-secret'),
  placeCall:    (body)    => API.post('/telephony/call', body),
  getCall:      (id)      => API.get(`/telephony/calls/${id}`),
  listCalls:    ()        => API.get('/telephony/calls'),
  forward:      (id, body)=> API.post(`/telephony/calls/${id}/forward`, body),
};

// Cloudinary
export const cloudinaryApi = {
  get: () => API.get('/settings/cloudinary'),
  save: (data) => API.post('/settings/cloudinary', data),
};

// Google Sheets
export const sheetsApi = {
  get: () => API.get('/settings/sheets'),
  save: (data) => API.post('/settings/sheets', data),
};

// Notification preferences
export const notifPrefsApi = {
  get: () => API.get('/settings/notifications'),
  save: (data) => API.post('/settings/notifications', data),
};

// Zoom (meeting creation; credentials reuse certsApi.zoomConfig*)
export const zoomApi = {
  createMeeting: (data) => API.post('/zoom/meetings', data),
};

// WhatsApp Send
export const whatsappApi = {
  send: (data) => API.post('/whatsapp/send', data),
  sendFile: (data) => API.post('/whatsapp/send-file', data),
};

// Email Send
export const emailApi = {
  send: (data) => API.post('/email/send', data),
};

// Dispatch PDF
export const dispatchApi = {
  downloadPdf: (id) => {
    const url = `${API.defaults.baseURL}/dispatches/${id}/pdf`;
    window.open(url, '_blank');
  },
};

// Leave Management
export const leaves = {
  getAll: () => API.get('/leaves'),
  apply: (data) => API.post('/leaves', data),
  approve: (id, data) => API.put(`/leaves/${id}/approve`, data),
  cancel: (id) => API.delete(`/leaves/${id}`),
  getBalance: (email) => API.get('/leaves/balance', { params: { email } }),
  onLeaveToday: () => API.get('/leaves/on-leave-today'),
};

// Modules
export const modules = {
  getAll: () => API.get('/modules'),
  update: (moduleId, data) => API.put(`/modules/${moduleId}`, data),
};

// Designations
export const reports = {
  hub: () => API.get('/reports/hub'),
  // D6: one endpoint, three roll-ups. params: {group_by, from, to, sequence_id, owner, channel}
  marketingSent: (params = {}) => API.get('/reports/marketing-sent', { params }),
  marketingSentCsv: (params = {}) => API.get('/reports/marketing-sent',
    { params: { ...params, format: 'csv' }, responseType: 'blob' }),
};

export const designations = {
  getAll: () => API.get('/designations'),
  create: (data) => API.post('/designations', data),
  update: (id, data) => API.put(`/designations/${id}`, data),
  delete: (id) => API.delete(`/designations/${id}`),
};

// Admin User Management
export const adminUsers = {
  getAll: () => API.get('/admin/users'),
  create: (data) => API.post('/admin/users', data),
  update: (userId, data) => API.put(`/admin/users/${userId}`, data),
  delete: (userId, transferTo) => API.delete(`/admin/users/${userId}`, { params: transferTo ? { transfer_to: transferTo } : {} }),
  dataSummary: (userId) => API.get(`/admin/users/${userId}/data-summary`),
};

// Merged default module_permissions for a set of roles (admin only)
export const rolePresets = {
  get: (roles) => API.get('/admin/role-presets', { params: { roles: roles.join(',') } }),
};

// Flow Management System
export const fms = {
  dashboard:       (p)    => API.get('/fms/dashboard', { params: p }),
  createFlow:      (d)    => API.post('/fms/flows', d),
  listFlows:       (p)    => API.get('/fms/flows', { params: p }),
  getFlow:         (id)   => API.get(`/fms/flows/${id}`),
  completeStage:   (id,d) => API.post(`/fms/stages/${id}/complete`, d),
  approveStage:    (id)   => API.post(`/fms/stages/${id}/approve`, {}),
  rejectStage:     (id,d) => API.post(`/fms/stages/${id}/reject`, d),
  submitQC:        (d)    => API.post('/fms/qc', d),
  getChecklist:    (fid)  => API.get(`/fms/checklist/${fid}`),
  submitChecklist: (d)    => API.post('/fms/checklist', d),
  getPayments:     (fid)  => API.get(`/fms/payments/${fid}`),
  addPayment:      (d)    => API.post('/fms/payments', d),
  scores:          ()     => API.get('/fms/reports/scores'),
  settings:        ()     => API.get('/fms/settings'),
  updateSettings:  (d)    => API.put('/fms/settings', d),
  calendar:        (p)    => API.get('/fms/calendar', { params: p }),
  pauseStage:      (id,d) => API.post(`/fms/stages/${id}/pause`, d),
  resumeStage:     (id)   => API.post(`/fms/stages/${id}/resume`, {}),
  getFlowLogs:     (fid)  => API.get(`/fms/flows/${fid}/logs`),
  templates: {
    list:   ()     => API.get('/fms/templates'),
    create: (d)    => API.post('/fms/templates', d),
    update: (id,d) => API.put(`/fms/templates/${id}`, d),
    delete: (id)   => API.delete(`/fms/templates/${id}`),
  },
};

// Certificates Pipeline
export const certsApi = {
  listTemplates:    ()              => API.get('/certs/templates'),
  uploadBackground: (formData)      => API.post('/certs/templates/background', formData, { headers: { 'Content-Type': 'multipart/form-data' } }),
  uploadPdfPreview: (formData)      => API.post('/certs/templates/pdf-preview', formData, { headers: { 'Content-Type': 'multipart/form-data' } }),
  listFonts:        ()              => API.get('/certs/fonts'),
  createTemplate:   (body)          => API.post('/certs/templates', body),
  updateTemplate:   (id, body)      => API.put(`/certs/templates/${id}`, body),
  deleteTemplate:   (id)            => API.delete(`/certs/templates/${id}`),
  listBatches:      ()              => API.get('/certs/batches'),
  getBatch:         (id)            => API.get(`/certs/batches/${id}`),
  createBatch:      (body)          => API.post('/certs/batches', body),
  addAttendees:     (id, attendees) => API.post(`/certs/batches/${id}/attendees`, { attendees }),
  generate:         (id)            => API.post(`/certs/batches/${id}/generate`, {}),
  send:             (id)            => API.post(`/certs/batches/${id}/send`, {}),
  stop:             (id)            => API.post(`/certs/batches/${id}/stop`, {}),
  clearGenerated:   (id)            => API.delete(`/certs/batches/${id}/generated`),
  deleteBatch:      (id)            => API.delete(`/certs/batches/${id}`),
  previewUrl:       (itemId)        => `${API.defaults.baseURL}/certs/items/${itemId}/preview`,
  downloadUrl:      (batchId)       => `${API.defaults.baseURL}/certs/batches/${batchId}/download`,
  zoomConfigGet:    ()              => API.get('/certs/zoom/config'),
  zoomConfigSave:   (body)          => API.post('/certs/zoom/config', body),
  zoomParticipants: (meetingId)     => API.get('/certs/zoom/participants', { params: { meeting_id: meetingId } }),
};

// Zoom -> CRM mapping import (shares Zoom creds with certsApi.zoomConfig*)
export const crmZoom = {
  fetch:   (meetingId) => API.get('/crm-zoom/fetch', { params: { meeting_id: meetingId } }),
  suggest: (rows)      => API.post('/crm-zoom/suggest', { rows }),
  import:  (body)      => API.post('/crm-zoom/import', body),
};

// Delegation System
export const delegation = {
  departments: {
    list:   ()       => API.get('/delegation/departments'),
    create: (data)   => API.post('/delegation/departments', data),
    update: (id, d)  => API.put(`/delegation/departments/${id}`, d),
    delete: (id)     => API.delete(`/delegation/departments/${id}`),
  },
  employees: {
    list:   ()       => API.get('/delegation/employees'),
    create: (data)   => API.post('/delegation/employees', data),
    update: (id, d)  => API.put(`/delegation/employees/${id}`, d),
    delete: (id)     => API.delete(`/delegation/employees/${id}`),
  },
  syncUsers:   ()    => API.post('/delegation/sync-users', {}),
  teamSummary: ()    => API.get('/delegation/team-summary'),
  tasks: {
    list:       (p)    => API.get('/delegation/tasks', { params: p }),
    create:     (data) => API.post('/delegation/tasks', data),
    bulkCreate: (arr)  => API.post('/delegation/tasks/bulk', arr),
    update:     (id,d) => API.put(`/delegation/tasks/${id}`, d),
    delete:     (id,data) => API.delete(`/delegation/tasks/${id}`, { data }),
  },
  taskDeletions: () => API.get('/delegation/task-deletions'),
  instances: {
    list:             (p)    => API.get('/delegation/instances', { params: p }),
    patch:            (id,d) => API.patch(`/delegation/instances/${id}`, d),
    complete:         (id,d) => API.post(`/delegation/instances/${id}/complete`, d),
    completeWithImage:(id,fd)=> API.post(`/delegation/instances/${id}/complete-with-image`, fd),
    report:           (id,d) => API.post(`/delegation/instances/${id}/report`, d),
    verify:           (id)   => API.post(`/delegation/instances/${id}/verify`, {}),
    reopen:           (id)   => API.post(`/delegation/instances/${id}/reopen`, {}),
    bulkComplete:     (data) => API.post('/delegation/instances/bulk-complete', data),
    team:             (id)   => API.get(`/delegation/instances/${id}/team`),
    reassignRequest:  (id,d) => API.post(`/delegation/instances/${id}/reassign-request`, d),
  },
  reassignRequests: {
    list:   (p)    => API.get('/delegation/reassign-requests', { params: p }),
    decide: (id,d) => API.post(`/delegation/reassign-requests/${id}/decide`, d),
  },
  notifications: {
    list:    (p)  => API.get('/delegation/notifications', { params: p }),
    read:    (id) => API.post(`/delegation/notifications/${id}/read`, {}),
    readAll: ()   => API.post('/delegation/notifications/read-all', {}),
  },
  calendar:   (p)  => API.get('/delegation/calendar', { params: p }),
  agenda:     (p)  => API.get('/delegation/agenda', { params: p }),
  planBlocks: {
    list:   (p)    => API.get('/delegation/plan-blocks', { params: p }),
    create: (d)    => API.post('/delegation/plan-blocks', d),
    update: (id,d) => API.patch(`/delegation/plan-blocks/${id}`, d),
    delete: (id)   => API.delete(`/delegation/plan-blocks/${id}`),
  },
  events: {
    create:  (d)    => API.post('/delegation/events', d),
    update:  (id,d) => API.patch(`/delegation/events/${id}`, d),
    delete:  (id)   => API.delete(`/delegation/events/${id}`),
    respond: (id,d) => API.post(`/delegation/events/${id}/respond`, d),
    invite:  (id,kind='request') => API.post(`/delegation/events/${id}/invite`, { kind }),
  },
  calendarFeed:       ()  => API.get('/delegation/calendar-feed'),
  rotateCalendarFeed: ()  => API.post('/delegation/calendar-feed/rotate', {}),
  calendarSettings:     () => API.get('/delegation/calendar-settings'),
  saveCalendarSettings: (d) => API.put('/delegation/calendar-settings', d),
  reminders: {
    list:   ()      => API.get('/delegation/reminders'),
    create: (d)     => API.post('/delegation/reminders', d),
    bulk:   (rows)  => API.post('/delegation/reminders/bulk', { rows }),
    update: (id, d) => API.patch(`/delegation/reminders/${id}`, d),
    pause:  (id)    => API.post(`/delegation/reminders/${id}/pause`, {}),
    resume: (id)    => API.post(`/delegation/reminders/${id}/resume`, {}),
    delete: (id)    => API.delete(`/delegation/reminders/${id}`),
  },
  dashboard:  (p)  => API.get('/delegation/dashboard', { params: p }),
  reports:    (p)  => API.get('/delegation/reports', { params: p }),
  myContext:  ()   => API.get('/delegation/my-context'),
};

// Export (CSV download)
//
// The response was piped straight to disk with no `res.ok` check, so a 401
// ("Not authenticated") or a 500 stack trace was saved AS `contacts_export.csv`
// — a file that opens in Excel, shows one nonsense row, and re-uploads as
// garbage. Nothing is written unless the server actually returned the file.
export const exportData = {
  download: async (type) => {
    const url = `${process.env.REACT_APP_BACKEND_URL}/api/export/${type}`;
    try {
      const res = await fetch(url, { credentials: 'include' });   // cookies
      if (!res.ok) {
        let detail = '';
        try {
          const body = await res.text();
          try { detail = JSON.parse(body)?.detail || ''; } catch { detail = ''; }
        } catch { /* body unreadable — fall through to the status message */ }
        toast.error(detail || `Export failed (${res.status}) — nothing was downloaded`);
        return false;
      }
      const blob = await res.blob();
      const blobUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = `${type}_export.csv`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(blobUrl);
      return true;
    } catch (e) {
      toast.error('Export failed — could not reach the server');
      return false;
    }
  },
};

// Upload
export const upload = async (file) => {
  const formData = new FormData();
  formData.append('file', file);
  const response = await axios.post(`${process.env.REACT_APP_BACKEND_URL}/api/upload`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    withCredentials: true,
  });
  return response.data;
};

// WhatsApp Templates + Send (FMS Phase 4)
export const whatsappTemplates = {
  getAll: (params) => API.get('/whatsapp-templates', { params }),
  create: (data) => API.post('/whatsapp-templates', data),
  update: (id, data) => API.put(`/whatsapp-templates/${id}`, data),
  delete: (id) => API.delete(`/whatsapp-templates/${id}`),
};

export const whatsappSend = {
  render: (data) => API.post('/whatsapp/render-template', data),
  sendVia: (data) => API.post('/whatsapp/send-via-template', data),
  logs: (params) => API.get('/whatsapp/logs', { params }),
};

// WhatsApp Scheduler
export const whatsappScheduled = {
  getAll: (params = {}) => API.get('/whatsapp/schedule', { params }),
  create: (data) => API.post('/whatsapp/schedule', data),
  cancel: (id) => API.delete(`/whatsapp/schedule/${id}`),
};

// Physical Dispatches (admin-level all-dispatches view)
export const physicalDispatches = {
  getAll: (params = {}) => API.get('/physical-dispatches', { params }),
  update: (id, data) => API.put(`/physical-dispatches/${id}`, data),
  delete: (id) => API.delete(`/physical-dispatches/${id}`),
};

// Broadcast Campaigns.
// WhatsApp-by-tag only. Mass EMAIL goes through Marketing -> Email campaign,
// which already targets tags (and source, stage, city, ...) via the audience
// builder, queues its sends, and attaches List-Unsubscribe headers. A second
// path would be a worse one.
export const broadcastApi = {
  byTag: (data) => API.post('/whatsapp/broadcast-by-tag', data),
  // Who byTag would message — {deals, unique_recipients, skipped_no_phone,
  // capped_at, over_cap}. Sends nothing.
  previewByTag: (tagId) => API.get('/whatsapp/broadcast-by-tag/preview', { params: { tag_id: tagId } }),
};

// Admin — Security & System
export const adminApi = {
  getLockouts: () => API.get('/admin/lockouts'),
  revokeLockout: (email) => API.delete(`/admin/lockouts/${encodeURIComponent(email)}`),
  clearCache: (categories) => API.post('/admin/cache/clear', { categories }),
  backfillSchools: () => API.post('/admin/backfill-schools'),
  backfillContactOwners: () => API.post('/contacts/backfill-owners'),
  dbIntegrity: () => API.post('/admin/db-integrity'),
  // Owner-only (info@smartshape.in): cascade-delete backups + restore
  listAuditBackups: (limit = 100) => API.get('/admin/audit-backups', { params: { limit } }),
  restoreAuditBackup: (backupId) => API.post(`/admin/audit-backups/${backupId}/restore`),
};

// In-app notifications
export const notificationsApi = {
  getAll: () => API.get('/notifications'),
  markAllRead: () => API.put('/notifications/read-all'),
  markOneRead: (id) => API.put(`/notifications/${id}/read`),
};

// ── Procurement ────────────────────────────────────────────────────────────
const uploadCfg = { headers: { 'Content-Type': 'multipart/form-data' } };
const fileForm = (file) => { const fd = new FormData(); fd.append('file', file); return fd; };

export const procurement = {
  // Vendor Master
  vendors: {
    getAll: (includeInactive) => API.get('/vendors', { params: includeInactive ? { include_inactive: true } : {} }),
    get: (id) => API.get(`/vendors/${id}`),
    create: (data) => API.post('/vendors', data),
    update: (id, data) => API.put(`/vendors/${id}`, data),
    delete: (id) => API.delete(`/vendors/${id}`),
    uploadLogo: (id, file) => API.post(`/vendors/${id}/upload-logo`, fileForm(file), uploadCfg),
  },
  // Purchase Item Master (raw materials / supplies)
  purchaseItems: {
    getAll: (includeInactive) => API.get('/purchase-items', { params: includeInactive ? { include_inactive: true } : {} }),
    create: (data) => API.post('/purchase-items', data),
    update: (id, data) => API.put(`/purchase-items/${id}`, data),
    delete: (id) => API.delete(`/purchase-items/${id}`),
    uploadImage: (id, file) => API.post(`/purchase-items/${id}/upload-image`, fileForm(file), uploadCfg),
  },
  // Unified item catalog (dies + purchase_items) for the image picker
  itemCatalog: (params = {}) => API.get('/procurement/item-catalog', { params }),
  // Dashboard KPIs
  summary: () => API.get('/procurement/summary'),
  poReport: (onlyOpen = true) => API.get('/procurement/po-report', { params: { only_open: onlyOpen } }),
  demand: (shortfallOnly = false) => API.get('/procurement/demand', { params: { shortfall_only: shortfallOnly } }),
  demandDetail: (dieId) => API.get(`/procurement/demand/${dieId}`),
  // Vendor price list
  vendorItems: {
    getAll: (params = {}) => API.get('/vendor-items', { params }),
    create: (data) => API.post('/vendor-items', data),
    update: (id, data) => API.put(`/vendor-items/${id}`, data),
    delete: (id) => API.delete(`/vendor-items/${id}`),
  },
  // QC checklist templates
  qcTemplates: {
    getAll: () => API.get('/qc-templates'),
    create: (data) => API.post('/qc-templates', data),
    update: (id, data) => API.put(`/qc-templates/${id}`, data),
    delete: (id) => API.delete(`/qc-templates/${id}`),
  },
  // Requisitions (Path A: request -> approve -> PO)
  requisitions: {
    getAll: (status) => API.get('/requisitions', { params: status ? { status } : {} }),
    get: (id) => API.get(`/requisitions/${id}`),
    create: (data) => API.post('/requisitions', data),
    update: (id, data) => API.put(`/requisitions/${id}`, data),
    submit: (id) => API.post(`/requisitions/${id}/submit`),
    approve: (id, remark) => API.post(`/requisitions/${id}/approve`, { remark }),
    reject: (id, remark) => API.post(`/requisitions/${id}/reject`, { remark }),
    convertToPo: (id, data) => API.post(`/requisitions/${id}/convert-to-po`, data),
  },
  // Purchase Orders (Path B: Direct Order Planning -> PO immediately)
  purchaseOrders: {
    getAll: (params = {}) => API.get('/purchase-orders', { params }),
    get: (id) => API.get(`/purchase-orders/${id}`),
    create: (data) => API.post('/purchase-orders', data),
    update: (id, data) => API.put(`/purchase-orders/${id}`, data),
    approve: (id) => API.post(`/purchase-orders/${id}/approve`),
    send: (id) => API.post(`/purchase-orders/${id}/send`),
    cancel: (id) => API.post(`/purchase-orders/${id}/cancel`),
    close: (id) => API.post(`/purchase-orders/${id}/close`),
    pdfUrl: (id) => `${process.env.REACT_APP_BACKEND_URL}/api/purchase-orders/${id}/pdf`,
    downloadPdf: (id, poNo) => downloadFile(`/purchase-orders/${id}/pdf`, `${poNo || 'PO'}.pdf`),
    downloadPackingList: (id, poNo) => downloadFile(`/purchase-orders/${id}/packing-list-pdf`, `${poNo || 'PO'}-packing-list.pdf`),
    receive: (id) => API.post(`/purchase-orders/${id}/receive`),
    remove: (id) => API.delete(`/purchase-orders/${id}`),
  },
  // Goods Receipts (verification) + QC checklist
  goodsReceipts: {
    getAll: (params = {}) => API.get('/goods-receipts', { params }),
    get: (id) => API.get(`/goods-receipts/${id}`),
    update: (id, data) => API.put(`/goods-receipts/${id}`, data),
    submitQc: (id, data) => API.post(`/goods-receipts/${id}/qc`, data),
    createReturn: (id) => API.post(`/goods-receipts/${id}/create-return`),
    remove: (id) => API.delete(`/goods-receipts/${id}`),
  },
  // Vendor returns / debit notes
  vendorReturns: {
    getAll: (params = {}) => API.get('/vendor-returns', { params }),
    downloadPdf: (id, retNo) => downloadFile(`/vendor-returns/${id}/pdf`, `${retNo || 'RETURN'}.pdf`),
    remove: (id) => API.delete(`/vendor-returns/${id}`),
  },
  challans: {
    getAll: (params = {}) => API.get('/challans', { params }),
    get: (id) => API.get(`/challans/${id}`),
    create: (data) => API.post('/challans', data),
    recordReturn: (id, lines) => API.post(`/challans/${id}/record-return`, { lines }),
    fromVendorReturn: (returnId) => API.post(`/vendor-returns/${returnId}/challan`),
    downloadPdf: (id, no) => downloadFile(`/challans/${id}/pdf`, `${no || 'challan'}.pdf`),
    remove: (id) => API.delete(`/challans/${id}`),
  },
};

// Authenticated file download helper (blob) — used for PO / return PDFs.
// Routed through the axios instance so a 401 triggers the same refresh/redirect
// flow as every other request (a raw fetch would bypass it).
function downloadFile(path, filename) {
  return API.get(path, { responseType: 'blob', params: { t: Date.now() } })
    .then(res => {
      const url = URL.createObjectURL(res.data);
      const a = document.createElement('a');
      a.href = url; a.download = filename; document.body.appendChild(a); a.click();
      a.remove(); URL.revokeObjectURL(url);
    });
}

// Web Push (PWA)
export const pushApi = {
  getPublicKey: () => API.get('/push/public-key'),
  subscribe: (subscription) => API.post('/push/subscribe', { subscription }),
  unsubscribe: (endpoint) => API.delete('/push/unsubscribe', { data: { endpoint } }),
  test: () => API.post('/push/test'),
};

// ── Forms builder ───────────────────────────────────────────────────────────
export const forms = {
  list: () => API.get('/forms'),
  create: (data) => API.post('/forms', data),
  get: (id) => API.get(`/forms/${id}`),
  update: (id, data) => API.put(`/forms/${id}`, data),
  remove: (id) => API.delete(`/forms/${id}`),
  setStatus: (id, status) => API.post(`/forms/${id}/status`, { status }),
  responses: (id) => API.get(`/forms/${id}/responses`),
  schoolSuggestions: (id) => API.get(`/forms/${id}/school-suggestions`),
  createZoomMeeting: (id, registration) => API.post(`/forms/${id}/zoom-meeting`, { registration }),
  linkSchools: (id, links) => API.post(`/forms/${id}/responses/link-school`, { links }),
  remind: (id) => API.post(`/forms/${id}/remind`),
  shareResponses: (id, recipients, note) =>
    API.post(`/forms/${id}/share-responses`, { recipients, note }),
  exportUrl: (id, fmt) => `${BACKEND_URL}/api/forms/${id}/export.${fmt}`,
};

// Public registration page — plain axios, no credentials (catalogue pattern)
export const publicForms = {
  get: (token) => axios.get(`${BACKEND_URL}/api/forms/public/${token}`),
  submit: (token, payload) => axios.post(`${BACKEND_URL}/api/forms/public/${token}/submit`, payload),
};

export default API;