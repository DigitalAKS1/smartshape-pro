import { useState, useEffect, useRef } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { packages, salesPersons, quotations, companySettings, contacts as contactsApi, schools as schoolsApi, schoolPortalSettings, dealTypes, pastPurchases, quoteRequests } from '../lib/api';

export default function useCreateQuotation() {
  const navigate = useNavigate();

  // ── Wizard step ──────────────────────────────────────────────────────────
  const [step, setStep] = useState(1);
  const [submitting, setSubmitting] = useState(false);

  // ── Remote data ──────────────────────────────────────────────────────────
  const [packagesList, setPackagesList]     = useState([]);
  const [salesPersonsList, setSalesPersonsList] = useState([]);
  const [contactsList, setContactsList]     = useState([]);
  const [schoolsList, setSchoolsList]       = useState([]);
  const [dealTypesList, setDealTypesList]   = useState([]);
  const [company, setCompany]               = useState({});

  // ── Step 1 — Contact ─────────────────────────────────────────────────────
  const [contactQuery, setContactQuery]     = useState('');
  const [selectedContact, setSelectedContact] = useState(null);
  const [showNewContact, setShowNewContact] = useState(false);
  const [savingContact, setSavingContact]   = useState(false);
  const [newContactData, setNewContactData] = useState({
    name: '', phone: '', email: '', company: '', school_id: null, designation: '',
  });

  // School autocomplete inside New Contact form
  const [schoolQuery, setSchoolQuery]         = useState('');
  const [showSchoolDrop, setShowSchoolDrop]   = useState(false);
  const [addSchoolOpen, setAddSchoolOpen]     = useState(false);
  const [savingSchool, setSavingSchool]       = useState(false);
  const [newSchoolData, setNewSchoolData]     = useState({
    school_name: '', school_type: 'CBSE', city: '', phone: '',
  });
  const schoolDropRef = useRef(null);

  // ── Step 3 — Add product ─────────────────────────────────────────────────
  const [showAddProduct, setShowAddProduct] = useState(false);
  const [newProduct, setNewProduct] = useState({
    description: '', product_type: 'custom', qty: 1, unit_price: 0, gst_pct: 18,
  });

  // ── Main form ────────────────────────────────────────────────────────────
  const [formData, setFormData] = useState({
    package_id: '', principal_name: '', school_name: '', school_id: '', deal_type: '', address: '',
    city: '', state: '', pincode: '', lead_id: '',
    // billing = address/city/state/pincode above; goods go there unless unticked
    shipping_same_as_billing: true, shipping_name: '', shipping_address: '', shipping_city: '',
    shipping_state: '', shipping_pincode: '', shipping_phone: '',
    customer_email: '', customer_phone: '', customer_gst: '',
    sales_person_id: '', discount1_pct: 0, discount2_pct: 0,
    freight_amount: 0, lines: [],
    bank_details_override: '', terms_override: '',
    font_size_mode: 'medium',
    currency: 'INR',
    currency_symbol: '₹',
    valid_until: '',
    portal_login_methods: { email_link: false, magic_link: false, google: false },
  });
  const [selectedPackage, setSelectedPackage] = useState(null);

  // ── Initial data fetch ───────────────────────────────────────────────────
  useEffect(() => {
    const fetchData = async () => {
      try {
        const [pkgsRes, spRes, compRes, ctRes, schRes, dtRes] = await Promise.all([
          packages.getAll(), salesPersons.getAll(), companySettings.get(),
          contactsApi.getAll(), schoolsApi.getAll(), dealTypes.getAll(),
        ]);
        setPackagesList(pkgsRes.data || []);
        setSalesPersonsList(spRes.data || []);
        setContactsList(ctRes.data || []);
        setSchoolsList(schRes.data || []);
        setDealTypesList(dtRes.data || []);
        const comp = compRes.data || {};
        setCompany(comp);
        setFormData(prev => ({
          ...prev,
          bank_details_override: prev.bank_details_override || comp.bank_details || '',
          terms_override: prev.terms_override || comp.terms_conditions || '',
        }));
        // Seed per-quote portal login methods from the global defaults.
        try {
          const sp = await schoolPortalSettings.get();
          const g = sp.data || {};
          setFormData(prev => ({
            ...prev,
            portal_login_methods: {
              email_link: !!g.email_link_enabled,
              magic_link: !!g.magic_link_enabled,
              google: !!g.google_enabled,
            },
          }));
        } catch { /* keep defaults */ }
      } catch {
        toast.error('Failed to load data');
      }
    };
    fetchData();
  }, []);

  // Prefill from ?school_id=&lead_id= (e.g. "Create Quote" launched from a School profile)
  const [searchParams] = useSearchParams();
  const prefillDone = useRef(false);
  useEffect(() => {
    if (prefillDone.current) return;
    const sid = searchParams.get('school_id');
    const lid = searchParams.get('lead_id');
    if (!sid && !lid) return;
    if (sid && schoolsList.length) {
      const sch = schoolsList.find(s => s.school_id === sid);
      if (sch) {
        prefillDone.current = true;
        setFormData(prev => ({
          ...prev,
          school_name: sch.school_name || prev.school_name,
          school_id: sch.school_id || prev.school_id,
          city: sch.city || prev.city, state: sch.state || prev.state, pincode: sch.pincode || prev.pincode,
          address: sch.address || prev.address,
          // a ship-to remembered from this school's last quote
          ...(sch.shipping_address && !prev.shipping_address ? {
            shipping_same_as_billing: false, shipping_name: sch.shipping_name || '', shipping_address: sch.shipping_address,
            shipping_city: sch.shipping_city || '', shipping_state: sch.shipping_state || '',
            shipping_pincode: sch.shipping_pincode || '', shipping_phone: sch.shipping_phone || '',
          } : {}),
          customer_phone: sch.phone || prev.customer_phone,
          principal_name: sch.primary_contact_name || prev.principal_name,
          lead_id: lid || prev.lead_id,
        }));
      }
    } else if (lid && !sid) {
      prefillDone.current = true;
      setFormData(prev => ({ ...prev, lead_id: lid }));
    }
  }, [schoolsList, searchParams]); // eslint-disable-line react-hooks/exhaustive-deps

  // Close school dropdown on outside click
  useEffect(() => {
    const handler = (e) => {
      if (schoolDropRef.current && !schoolDropRef.current.contains(e.target)) {
        setShowSchoolDrop(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, []);

  // ── Contact helpers ──────────────────────────────────────────────────────
  const filteredContacts = contactQuery.trim()
    ? contactsList.filter(c =>
        c.name?.toLowerCase().includes(contactQuery.toLowerCase()) ||
        c.phone?.includes(contactQuery) ||
        c.company?.toLowerCase().includes(contactQuery.toLowerCase()) ||
        c.email?.toLowerCase().includes(contactQuery.toLowerCase())
      )
    : contactsList.slice(0, 12);

  // Resolve the School record behind a contact: first by the linked school_id,
  // then (fallback) by matching the contact's company text to a school name —
  // so a contact that was never formally linked still inherits the address.
  const findSchoolForContact = (contact) => {
    if (!contact) return null;
    if (contact.school_id) {
      const byId = schoolsList.find(s => s.school_id === contact.school_id);
      if (byId) return byId;
    }
    const name = (contact.company || '').trim().toLowerCase();
    if (name) {
      return schoolsList.find(s => (s.school_name || '').trim().toLowerCase() === name) || null;
    }
    return null;
  };

  // Pull address/email/phone/gst from a School record into the main quote form.
  // Only fills BLANK fields so a user's manual edits are never clobbered.
  const applySchoolToForm = (sch) => {
    if (!sch) return;
    setFormData(prev => ({
      ...prev,
      // Concrete school picked → link by FK (identity), so the backend never
      // forks a duplicate on a fuzzy name match.
      school_id:      sch.school_id       || prev.school_id,
      school_name:    prev.school_name    || sch.school_name          || '',
      principal_name: prev.principal_name || sch.primary_contact_name || '',
      address:        prev.address        || sch.address             || '',
      city:           prev.city           || sch.city                || '',
      state:          prev.state          || sch.state               || '',
      pincode:        prev.pincode        || sch.pincode             || '',
      customer_phone: prev.customer_phone || sch.phone               || '',
      customer_email: prev.customer_email || sch.email               || '',
      customer_gst:   prev.customer_gst   || sch.gstin               || '',
    }));
  };

  const selectContact = (contact) => {
    setSelectedContact(contact);
    // Cross-link Contact → School so the quote inherits the full address.
    // Address/city/state/pincode/gst live on the School record, not the Contact,
    // so look the linked school up (by school_id, else by company name).
    const sch = findSchoolForContact(contact);
    setFormData(prev => ({
      ...prev,
      // Link to the contact's resolved school by id; clear a stale id if the
      // contact has no linked school (backend then falls back to name).
      school_id:      (sch && sch.school_id) || '',
      principal_name: contact.name || (sch && sch.primary_contact_name) || prev.principal_name,
      school_name:    contact.company || (sch && sch.school_name) || prev.school_name,
      customer_phone: contact.phone || (sch && sch.phone) || prev.customer_phone,
      customer_email: contact.email || (sch && sch.email) || prev.customer_email,
      ...(sch ? {
        address:      prev.address || sch.address || '',
        city:         prev.city    || sch.city    || '',
        state:        prev.state   || sch.state   || '',
        pincode:      prev.pincode || sch.pincode || '',
        customer_gst: prev.customer_gst || sch.gstin || '',
      } : {}),
    }));
    setShowNewContact(false);
  };

  const handleCreateContact = async () => {
    if (!newContactData.name || !newContactData.phone) {
      toast.error('Name and phone are required');
      return;
    }
    // Root-cause guard: if the user typed a company that matches an existing
    // school but never picked it from the dropdown, link it now so the contact
    // (and every future quote) inherits the school's full address.
    const payload = { ...newContactData };
    if (!payload.school_id && payload.company) {
      const match = schoolsList.find(
        s => (s.school_name || '').trim().toLowerCase() === payload.company.trim().toLowerCase());
      if (match) payload.school_id = match.school_id;
    }
    setSavingContact(true);
    try {
      const res = await contactsApi.create(payload);
      const created = res.data;
      setContactsList(prev => [created, ...prev]);
      selectContact(created);
      setNewContactData({ name: '', phone: '', email: '', company: '', school_id: null, designation: '' });
      setShowNewContact(false);
      toast.success('Contact created & selected');
    } catch {
      toast.error('Failed to create contact');
    } finally {
      setSavingContact(false);
    }
  };

  // ── School autocomplete helpers ──────────────────────────────────────────
  //
  // schoolsList is own-scoped, so a school belonging to another rep never
  // appeared here — and the only door left was "add a new school", which is how
  // a second copy of it gets created. The cross-owner lookup adds those schools
  // back, thinly: name, city and owner, nothing else.
  const [crossOwnerSchools, setCrossOwnerSchools] = useState([]);
  useEffect(() => {
    const q = schoolQuery.trim();
    if (q.length < 2) { setCrossOwnerSchools([]); return; }
    const id = setTimeout(async () => {
      try {
        const r = await schoolsApi.lookup(q);
        setCrossOwnerSchools((Array.isArray(r.data) ? r.data : []).filter(x => !x.is_mine));
      } catch { setCrossOwnerSchools([]); }
    }, 250);
    return () => clearTimeout(id);
  }, [schoolQuery]);

  const ownMatches = schoolQuery.trim()
    ? schoolsList.filter(s =>
        s.school_name?.toLowerCase().includes(schoolQuery.toLowerCase()) ||
        s.city?.toLowerCase().includes(schoolQuery.toLowerCase())
      ).slice(0, 8)
    : [];
  const ownIds = new Set(ownMatches.map(s => s.school_id));
  const filteredSchools = [
    ...ownMatches,
    ...crossOwnerSchools.filter(s => !ownIds.has(s.school_id)).slice(0, 6),
  ];

  const pickSchool = (school) => {
    const name = school.school_name;
    setSchoolQuery(name);
    setNewContactData(prev => ({ ...prev, company: name, school_id: school.school_id || null }));
    setShowSchoolDrop(false);
    // Also pull the school's address/email/phone/gst into the quote form so the
    // Contact step isn't left blank when a school is picked here.
    applySchoolToForm(school);
  };

  // Manual edit of the school text invalidates a previously-picked school_id, so
  // a quote can never be linked to the wrong school. Backend falls back to name.
  const handleSchoolQueryChange = (v) => {
    setSchoolQuery(v);
    setNewContactData(prev => ({ ...prev, company: v }));
    setShowSchoolDrop(true);
    setFormData(prev => (prev.school_id ? { ...prev, school_id: '' } : prev));
  };
  const clearSchoolPick = () => {
    setSchoolQuery('');
    setNewContactData(prev => ({ ...prev, company: '' }));
    setShowSchoolDrop(false);
    setFormData(prev => (prev.school_id ? { ...prev, school_id: '' } : prev));
  };

  const handleCreateSchool = async () => {
    if (!newSchoolData.school_name.trim() || !newSchoolData.city.trim()) {
      toast.error('School name and city are required');
      return;
    }
    setSavingSchool(true);
    try {
      const res = await schoolsApi.create(newSchoolData);
      const created = res.data;
      setSchoolsList(prev => [created, ...prev]);
      pickSchool(created);
      setAddSchoolOpen(false);
      setNewSchoolData({ school_name: '', school_type: 'CBSE', city: '', phone: '' });
      toast.success('School added & selected');
    } catch {
      toast.error('Failed to create school');
    } finally {
      setSavingSchool(false);
    }
  };

  // ── Package helpers ──────────────────────────────────────────────────────
  const handlePackageSelect = (pkg) => {
    setSelectedPackage(pkg);
    const items = pkg.items || [];
    const lines = items.map((item, idx) => ({
      description: `${item.name} (${item.qty} units)`,
      product_type: item.type,
      qty: item.qty,
      unit_price: item.unit_price,
      gst_pct: item.gst_pct || 18,
      line_subtotal: item.qty * item.unit_price,
      line_gst: item.qty * item.unit_price * (item.gst_pct || 18) / 100,
      line_total: item.qty * item.unit_price * (1 + (item.gst_pct || 18) / 100),
      sort_order: idx + 1,
    }));
    setFormData(prev => ({ ...prev, package_id: pkg.package_id, lines }));
  };

  // ── Line helpers ─────────────────────────────────────────────────────────
  const recalcLine = (line) => {
    const sub = line.qty * line.unit_price;
    const gst = sub * (line.gst_pct / 100);
    return { ...line, line_subtotal: sub, line_gst: gst, line_total: sub + gst };
  };

  const updateLine = (idx, field, value) => {
    const lines = [...formData.lines];
    lines[idx] = {
      ...lines[idx],
      [field]: field === 'description' || field === 'product_type'
        ? value
        : parseFloat(value) || 0,
    };
    lines[idx] = recalcLine(lines[idx]);
    setFormData(prev => ({ ...prev, lines }));
  };

  const handleAddCustomProduct = () => {
    if (!newProduct.description) { toast.error('Product name required'); return; }
    const line = recalcLine({ ...newProduct, line_subtotal: 0, line_gst: 0, line_total: 0, sort_order: formData.lines.length + 1 });
    setFormData(prev => ({ ...prev, lines: [...prev.lines, line] }));
    setNewProduct({ description: '', product_type: 'custom', qty: 1, unit_price: 0, gst_pct: 18 });
    setShowAddProduct(false);
    toast.success('Item added');
  };

  const handleRemoveLine = (idx) => {
    setFormData(prev => ({ ...prev, lines: prev.lines.filter((_, i) => i !== idx) }));
  };

  // ── Totals ───────────────────────────────────────────────────────────────
  const calcTotals = () => {
    const lines        = formData.lines || [];
    const items_total  = lines.reduce((s, l) => s + (l.line_subtotal || 0), 0);
    const disc1_amount = items_total * ((formData.discount1_pct || 0) / 100);
    const after_d1     = items_total - disc1_amount;
    const disc2_amount = after_d1 * ((formData.discount2_pct || 0) / 100);
    const after_disc   = after_d1 - disc2_amount;
    const freight_base = Number(formData.freight_amount) || 0;
    const sub_total    = after_disc + freight_base;

    const discount_factor = items_total > 0 ? after_disc / items_total : 1;
    const raw_items_gst   = lines.reduce((s, l) => s + (l.line_subtotal || 0) * ((l.gst_pct || 18) / 100), 0);
    const items_gst       = raw_items_gst * discount_factor;
    const freight_gst     = freight_base * 0.18;
    const total_gst       = items_gst + freight_gst;
    const grand_total     = sub_total + total_gst;

    // GST grouped by rate slab (single line when all items are 18%)
    const slabs = {};
    lines.forEach((l) => {
      const rate = l.gst_pct || 18;
      if (!slabs[rate]) slabs[rate] = { rate, taxable: 0, amount: 0 };
      slabs[rate].taxable += (l.line_subtotal || 0) * discount_factor;
      slabs[rate].amount  += (l.line_subtotal || 0) * (rate / 100) * discount_factor;
    });
    if (freight_base > 0) {
      if (!slabs[18]) slabs[18] = { rate: 18, taxable: 0, amount: 0 };
      slabs[18].taxable += freight_base;
      slabs[18].amount  += freight_gst;
    }
    const gst_breakup = Object.keys(slabs)
      .map((r) => slabs[r])
      .filter((s) => s.amount > 0)
      .sort((a, b) => b.rate - a.rate);

    // Foreign currency (USD/EUR/AED…) = export sale, no Indian GST.
    const isForeign = String(formData.currency || 'INR').toUpperCase() !== 'INR';
    if (isForeign) {
      return { items_total, disc1_amount, disc2_amount, after_disc, freight_base, sub_total,
        items_gst: 0, freight_gst: 0, total_gst: 0, gst_breakup: [], grand_total: sub_total };
    }
    return { items_total, disc1_amount, disc2_amount, after_disc, freight_base, sub_total, items_gst, freight_gst, total_gst, gst_breakup, grand_total };
  };

  // ── Submit ───────────────────────────────────────────────────────────────
  const handleSubmit = async () => {
    if (submitting) return; // guard against double-submit creating duplicate quotations
    if (!formData.principal_name || !formData.school_name) {
      toast.error('Principal name and school name are required');
      return;
    }
    setSubmitting(true);
    try {
      await quotations.create(formData);
      toast.success('Quotation created successfully!');
      navigate('/quotations'); // success → navigate away (button stays disabled until unmount)
    } catch {
      toast.error('Failed to create quotation');
      setSubmitting(false); // only re-enable on failure so the user can retry
    }
  };

  // Prefill from a Quotation Request (?request_id=) and remember the link, so saving
  // the quote marks that request "quoted".
  const requestPrefilled = useRef(false);
  useEffect(() => {
    const rid = searchParams.get('request_id');
    if (!rid || requestPrefilled.current) return;
    requestPrefilled.current = true;
    quoteRequests.get(rid).then(r => {
      const q = r.data || {};
      setFormData(prev => ({
        ...prev,
        quotation_request_id: rid,
        school_id: prev.school_id || q.school_id || '',
        school_name: prev.school_name || q.school_name || '',
        principal_name: prev.principal_name || q.principal_name || q.name || '',
        address: prev.address || q.address || '',
        city: prev.city || q.city || '',
        customer_email: prev.customer_email || q.email || '',
        customer_phone: prev.customer_phone || q.phone || '',
      }));
      if ((q.items || []).length) {
        toast.info(`Requested: ${q.items.map(i => `${i.die_code} ×${i.quantity}`).join(', ')}`, { duration: 10000 });
      }
    }).catch(() => toast.error('Could not load the quotation request'));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  // "This school has bought before" — once per school picked, show what it already
  // owns (app orders + old orders) so the quote offers new dies, not repeats.
  const [alreadyBought, setAlreadyBought] = useState(null);
  const shownForSchool = useRef(null);
  useEffect(() => {
    const sid = formData.school_id;
    if (!sid || shownForSchool.current === sid) return;
    shownForSchool.current = sid;
    let alive = true;
    pastPurchases.history(sid)
      .then(r => {
        const h = r.data || {};
        if (!alive || !(h.items || []).length) return;
        setAlreadyBought({
          schoolName: formData.school_name || 'This school',
          items: h.items,
          orderCount: (h.entries || []).length,
          lastDate: (h.entries || [])[0]?.date || '',
        });
      })
      .catch(() => { /* no access / no history: no popup */ });
    return () => { alive = false; };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [formData.school_id]);

  return {
    // Step
    step, setStep,
    alreadyBought, dismissAlreadyBought: () => setAlreadyBought(null),
    // Remote data
    packagesList, salesPersonsList, company, dealTypesList,
    // Step 1
    contactQuery, setContactQuery,
    selectedContact, setSelectedContact,
    showNewContact, setShowNewContact,
    savingContact,
    newContactData, setNewContactData,
    filteredContacts,
    selectContact, handleCreateContact,
    // School autocomplete
    schoolQuery, setSchoolQuery,
    showSchoolDrop, setShowSchoolDrop,
    addSchoolOpen, setAddSchoolOpen,
    savingSchool,
    newSchoolData, setNewSchoolData,
    schoolDropRef,
    filteredSchools, pickSchool, handleCreateSchool, handleSchoolQueryChange, clearSchoolPick,
    // Step 2
    selectedPackage, handlePackageSelect,
    // Step 3
    formData, setFormData,
    showAddProduct, setShowAddProduct,
    newProduct, setNewProduct,
    updateLine, handleAddCustomProduct, handleRemoveLine,
    calcTotals, handleSubmit, submitting,
  };
}
