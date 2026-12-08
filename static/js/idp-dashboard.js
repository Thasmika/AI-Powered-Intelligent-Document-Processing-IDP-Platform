/* =====================================================================
   EFL Global IDP — Multi-Warehouse Dashboard (v1.1.0)
   - Master dashboard (all warehouses)
   - 7 dedicated warehouse pages (3D KPI cards, monthly grid, PDF report)
   - Folder Explorer (Gate Pass search, inventory grid, inline PDF viewer)
   ===================================================================== */

const API_BASE = '/api/v1';

// ---------------------------------------------------------------------
// Authentication & Session Guard
// ---------------------------------------------------------------------
function getAuthToken() {
    return localStorage.getItem('efl_idp_token') || '';
}
function getAuthUser() {
    try {
        return JSON.parse(localStorage.getItem('efl_idp_user')) || null;
    } catch (e) {
        return null;
    }
}
function logoutUser() {
    localStorage.removeItem('efl_idp_token');
    localStorage.removeItem('efl_idp_user');
    window.location.href = '/login.html';
}

// Redirect immediately to login page if unauthenticated
(function enforceAuth() {
    const token = getAuthToken();
    if (!token) {
        window.location.href = '/login.html';
    }
})();

const TOKEN = getAuthToken();
const TZ = 'Asia/Colombo';
const WH_PAGE_SIZE = 25;
const MASTER_PAGE_SIZE = 25;
const EXPLORER_PAGE_SIZE = 24;
const POD_PAGE_SIZE = 25;

// Fallback registry — replaced by GET /api/v1/warehouses at start-up
let WAREHOUSES = [
    { page: 1, slug: 'orugodawatta', name: 'Orugodawatta', display_name: 'Orugodawatta Logistics Hub', short_label: 'Orugodawatta Hub', terminal_id: 'WH-01-ORU', description: 'Central Inland Container Depot & Multi-line Staging Hub' },
    { page: 2, slug: 'indiya', name: 'Indiya', display_name: 'Indiya Facility', short_label: 'Indiya Facility', terminal_id: 'WH-02-IND', description: 'Cross-Border Regional Transshipment & Logistics Center' },
    { page: 3, slug: 'peliyagoda', name: 'Peliyagoda', display_name: 'Peliyagoda Center', short_label: 'Peliyagoda Center', terminal_id: 'WH-03-PEL', description: 'Primary Dry Freight & Domestic Distribution Terminal' },
    { page: 4, slug: 'kandana', name: 'Kandana', display_name: 'Kandana Depot', short_label: 'Kandana Depot', terminal_id: 'WH-04-KAN', description: 'North-Corridor Heavy Freight & Bonded Container Yard' },
    { page: 5, slug: 'katunayake', name: 'Katunayake', display_name: 'Katunayake Terminal', short_label: 'Katunayake Terminal', terminal_id: 'WH-05-KAT', description: 'International Free-Trade Zone & Air/Sea Cargo Terminal' },
    { page: 6, slug: 'batapotha', name: 'Batapotha', display_name: 'Batapotha Logistics', short_label: 'Batapotha Logistics', terminal_id: 'WH-06-BAT', description: 'Bulk Packaging, Consolidation & Regional Transit Facility' },
    { page: 7, slug: 'ekala', name: 'Ekala', display_name: 'Ekala Facility', short_label: 'Ekala Warehouse', terminal_id: 'WH-07-EKA', description: 'Industrial Cluster Staging & Specialized Container Store' },
];
let CURRENT_MONTH = monthKeyOf(new Date());
let activeView = 'main-dashboard';

const whState = {};          // per-warehouse page state
const masterState = { page: 0, total: 0 };
const podState = { page: 0, total: 0 };
const driverPodState = { page: 0, total: 0, status: 'PENDING' };
const DRIVER_POD_PAGE_SIZE = 25;
const explorerState = { page: 0, total: 0, current: null, viewer: { name: null, zoom: 100, fit: true } };

/* ===================================================================== helpers */
function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function jsArg(v) { return esc(JSON.stringify(String(v ?? ''))); }   // safe inline onclick argument
function enc(v) { return encodeURIComponent(v ?? ''); }

function monthKeyOf(d) {
    const parts = new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit' }).formatToParts(d);
    const y = parts.find(p => p.type === 'year').value, m = parts.find(p => p.type === 'month').value;
    return `${y}-${m}`;
}
function monthLabel(key) {
    if (!key || key === 'ALL') return 'All Months';
    const [y, m] = key.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, 15)).toLocaleString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' });
}
function shortMonth(key) {
    if (!key || key === 'ALL') return '';
    const [y, m] = key.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, 15)).toLocaleString('en-US', { month: 'short', timeZone: 'UTC' });
}
function monthOptionsHtml(selected) {
    const [cy, cm] = CURRENT_MONTH.split('-').map(Number);
    let html = '';
    for (let i = 0; i < 12; i++) {
        const d = new Date(Date.UTC(cy, cm - 1 - i, 15));
        const key = `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`;
        const label = monthLabel(key) + (i === 0 ? ' (Current Month)' : '');
        html += `<option value="${key}" ${key === selected ? 'selected' : ''}>${label}</option>`;
    }
    html += `<option value="ALL" ${selected === 'ALL' ? 'selected' : ''}>All Months (Master History)</option>`;
    return html;
}
function warehouseOptionsHtml(selected, allLabel = 'All Warehouses') {
    let html = `<option value="ALL">${esc(allLabel)}</option>`;
    WAREHOUSES.forEach(w => {
        html += `<option value="${esc(w.name)}" ${w.name === selected ? 'selected' : ''}>🏢 ${String(w.page).padStart(2, '0')}. ${esc(w.short_label || w.display_name)}</option>`;
    });
    html += `<option value="General" ${selected === 'General' ? 'selected' : ''}>General / Unassigned (legacy)</option>`;
    return html;
}
function statusOptionsHtml() {
    return `<option value="ALL">All Statuses</option>
            <option value="SUCCESS">✅ Validated</option>
            <option value="PENDING">⏳ Processing / Queue</option>
            <option value="ERROR">❌ Exceptions</option>`;
}
function fmtDate(iso, withTime = true) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d)) return esc(iso);
    const opts = { timeZone: TZ, day: '2-digit', month: 'short', year: 'numeric' };
    if (withTime) Object.assign(opts, { hour: '2-digit', minute: '2-digit', hour12: false });
    return d.toLocaleString('en-GB', opts);
}
function timeAgo(iso) {
    if (!iso) return 'no scans yet';
    const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 60) return 'just now';
    if (s < 3600) return `${Math.floor(s / 60)}m ago`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
    return `${Math.floor(s / 86400)}d ago`;
}
function fmtSize(bytes) {
    if (bytes == null) return '—';
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
function gpLabel(gp) {
    const s = String(gp || '').trim();
    if (!s || s === 'Unknown' || s === 'Pending') return s || '—';
    return /^GP[-_ ]?/i.test(s) ? s : `GP-${s}`;
}
function statusInfo(status) {
    const s = String(status || 'UNKNOWN').toUpperCase();
    if (['VALID', 'SUCCESS', 'VERIFIED'].includes(s)) return { cls: 'ok', html: `✅ ${s}` };
    if (['PROCESSING', 'PENDING', 'QUEUED'].includes(s)) return { cls: 'wait', html: `<span class="spin"></span> ${s}` };
    if (s === 'WARNING' || s === 'MISMATCH') return { cls: 'err', html: `⚠️ ${s}` };
    if (s === 'ERROR') return { cls: 'err', html: `❌ ERROR` };
    return { cls: 'neutral', html: esc(s) };
}
function statusBadge(status) { const i = statusInfo(status); return `<span class="status ${i.cls}">${i.html}</span>`; }
function isQueued(s) { return ['PROCESSING', 'PENDING', 'QUEUED'].includes(String(s || '').toUpperCase()); }
function isProblem(s) { return ['WARNING', 'ERROR', 'UNKNOWN', 'MISMATCH'].includes(String(s || '').toUpperCase()); }
function whBySlug(slug) { return WAREHOUSES.find(w => w.slug === slug); }
function whByName(name) { return WAREHOUSES.find(w => w.name === name); }
function whTag(name) {
    const w = whByName(name);
    if (!w) return `<span class="wh-tag general">General</span>`;
    return `<span class="wh-tag" onclick="switchWarehouseView('${w.slug}')" title="Open Page ${w.page}">🏢 ${esc(w.name)}</span>`;
}
function fileUrl(key, name, download = false) {
    const curToken = getAuthToken();
    return `${API_BASE}/documents/${enc(key)}/files/${enc(name)}?token=${encodeURIComponent(curToken)}${download ? '&download=true' : ''}`;
}
function deepLink(gp) { return `/gatepass-viewer.html?${enc(gp)}`; }

/* ---- v1.3.0: OCR fields, downloads, search-by, admin-only actions ---- */
function isAdmin() { const u = getAuthUser(); return !!u && String(u.role || '').toLowerCase() === 'admin'; }
function gpOk(doc) { return !!doc.gate_pass_no && !['Unknown', 'Pending'].includes(doc.gate_pass_no); }
// kind = 'pdf' | 'excel' | 'zip'
function gpDownloadUrl(gp, kind) {
    return `${API_BASE}/gatepass/${enc(gp)}/download/${kind}?token=${encodeURIComponent(getAuthToken())}`;
}
function fmtDocDate(iso) {
    if (!iso) return '<span class="muted">—</span>';
    const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return esc(iso);
    const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
    return esc(d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', timeZone: 'UTC' }));
}
function dirCell(doc) {
    const v = doc.doc_direction;
    return v ? `<span class="dir-pill ${v === 'OUT' ? 'out' : 'in'}">${esc(v)}</span>` : '<span class="muted">—</span>';
}
function docTypeCell(doc) {
    return doc.doc_type ? `<span class="doc-pill" title="${esc(doc.doc_number || '')}">${esc(doc.doc_type)}</span>` : '<span class="muted">—</span>';
}
function textCell(v) { return v ? esc(v) : '<span class="muted">—</span>'; }
function downloadCell(doc) {
    // Row shows only "View"; PDF / Excel / Both downloads live inside the View popup.
    const ok = !!doc.folder_path && gpOk(doc);
    if (!ok) return `<div class="dl-actions"><span class="muted" style="font-size:.76rem">${isQueued(doc.status) ? 'In progress…' : 'Not filed'}</span></div>`;
    return `<div class="dl-actions">
        <button class="dl-btn view" title="View the document (PDF / Excel downloads inside)" onclick='openDocModal(${esc(JSON.stringify(doc))})'>👁 View</button>
    </div>`;
}
// Table title-bar export: the list currently on screen (same filters) as PDF / Excel
function exportList(kind, scope) {
    let f;
    if (scope === 'master') {
        f = {
            month: document.getElementById('master-month').value,
            warehouse: document.getElementById('master-warehouse').value,
            status: document.getElementById('master-status').value,
            q: document.getElementById('master-search').value.trim(),
            search_by: document.getElementById('master-searchby').value,
            date_from: document.getElementById('master-date-from').value,
            date_to: document.getElementById('master-date-to').value,
        };
    } else {
        f = whFilters(scope);
    }
    const qs = new URLSearchParams({ token: getAuthToken() });
    Object.entries(f).forEach(([k, v]) => { if (v) qs.set(k, v); });
    window.location.href = `${API_BASE}/documents/export/${kind}?${qs.toString()}`;
    toast(kind === 'pdf' ? 'Preparing the PDF report…' : 'Preparing the Excel sheet…', 'ok');
}
// v1.3.0 Processed-date range (From -> To). Overrides the Reporting Period month while set.
function dateRangeHtml(fromId, toId, onChange) {
    return `<div class="field input-field-group date-range-field">
                <label for="${fromId}">Processed date (From → To)</label>
                <div class="date-range">
                    <input type="date" id="${fromId}" class="input date-input" onchange="if (dateRangeChanged('${fromId}','${toId}')) { ${onChange} }">
                    <span class="date-sep">→</span>
                    <input type="date" id="${toId}" class="input date-input" onchange="if (dateRangeChanged('${fromId}','${toId}')) { ${onChange} }">
                    <button type="button" class="btn btn-ghost btn-sm btn-icon date-clear" title="Clear date range"
                            onclick="clearDateRange('${fromId}','${toId}'); ${onChange}">✕</button>
                </div>
            </div>`;
}
// Returns true when the dates are complete (or empty) -> safe to run the search.
// While a year is still being typed (e.g. 0002) the search waits.
function dateRangeChanged(fromId, toId) {
    const f = document.getElementById(fromId), t = document.getElementById(toId);
    const complete = v => !v || /^(19|20)\d{2}-\d{2}-\d{2}$/.test(v);
    if (!complete(f.value) || !complete(t.value)) return false;
    if (f.value && t.value && f.value > t.value) { const x = f.value; f.value = t.value; t.value = x; }
    if (f.value) t.min = f.value; else t.removeAttribute('min');
    if (t.value) f.max = t.value; else f.removeAttribute('max');
    syncRangeMonth(fromId);
    return true;
}
function clearDateRange(fromId, toId) {
    [fromId, toId].forEach(id => { const el = document.getElementById(id); el.value = ''; el.removeAttribute('min'); el.removeAttribute('max'); });
    syncRangeMonth(fromId);
}
// While a date range is set the month selector is not used -> show that clearly
function syncRangeMonth(fromId) {
    const toId = fromId.replace('-from', '-to');
    const active = !!(document.getElementById(fromId).value || document.getElementById(toId).value);
    const monthId = fromId === 'master-date-from' ? 'master-month' : fromId.replace('wh-date-from-', 'wh-month-select-');
    const m = document.getElementById(monthId);
    if (m) { m.disabled = active; m.title = active ? 'Using the date range (clear it to use the month again)' : ''; }
}
// v1.3.6: table subtitle reflects the active period + Search-by type
function filterLabel(f) {
    const period = (f.date_from || f.date_to)
        ? `Processed ${f.date_from ? fmtDocDate(f.date_from) : 'start'} → ${f.date_to ? fmtDocDate(f.date_to) : 'today'}`
        : monthLabel(f.month);
    const type = f.search_by === 'grn' ? ' · GRN documents' : f.search_by === 'gdn' ? ' · GDN documents' : '';
    return period + type;
}
// v1.3.6: clicking anywhere on a date box opens the calendar straight away
document.addEventListener('click', e => {
    const el = e.target;
    if (el && el.classList && el.classList.contains('date-input') && typeof el.showPicker === 'function') {
        try { el.showPicker(); } catch (err) { /* not allowed in this browser */ }
    }
});
function searchByOptionsHtml() {
    return `<option value="gatepass">Gate Pass ID</option><option value="grn">GRN No</option><option value="gdn">GDN No</option>`;
}
const SEARCH_PLACEHOLDERS = { gatepass: 'e.g. 721088 or GP-721088', grn: 'e.g. GRN-34686 or 34686', gdn: 'e.g. GDN0000012491 or 12491' };
function syncSearchPlaceholder(selectEl, inputId) {
    const inp = document.getElementById(inputId);
    if (inp && selectEl) inp.placeholder = SEARCH_PLACEHOLDERS[selectEl.value] || SEARCH_PLACEHOLDERS.gatepass;
}

async function api(path, params = {}, options = {}) {
    const curToken = getAuthToken();
    const qs = new URLSearchParams({ token: curToken });
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') qs.set(k, v); });
    const headers = { 'Authorization': `Bearer ${curToken}`, ...(options.headers || {}) };
    const res = await fetch(`${API_BASE}${path}?${qs}`, { ...options, headers });
    
    if (res.status === 401) {
        console.warn('Session expired or unauthorized. Redirecting to login.');
        localStorage.removeItem('efl_idp_token');
        localStorage.removeItem('efl_idp_user');
        window.location.href = '/login.html';
        return null;
    }
    
    let data = null;
    try { data = await res.json(); } catch (e) { /* non-JSON */ }
    if (!res.ok) {
        const err = new Error((data && data.detail) || res.statusText || `HTTP ${res.status}`);
        err.status = res.status; err.data = data;
        throw err;
    }
    return data;
}

function toast(msg, kind = '') {
    const box = document.getElementById('toasts');
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .3s'; setTimeout(() => el.remove(), 300); }, 4200);
}

const _debouncers = {};
function debounce(key, fn, ms = 350) {
    clearTimeout(_debouncers[key]);
    _debouncers[key] = setTimeout(fn, ms);
}

function animateNumber(el, to, suffix = '') {
    if (!el) return;
    const from = parseFloat(el.dataset.value || '0') || 0;
    el.dataset.value = to;
    const isFloat = !Number.isInteger(to);
    const start = performance.now(), dur = 650;
    const step = now => {
        const t = Math.min(1, (now - start) / dur), e = 1 - Math.pow(1 - t, 3);
        const v = from + (to - from) * e;
        el.textContent = (isFloat ? v.toFixed(1) : Math.round(v).toLocaleString()) + suffix;
        if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
}

/* 3D mouse-follow tilt for [data-tilt] cards */
function bindTilt(root = document) {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    root.querySelectorAll('[data-tilt]').forEach(card => {
        if (card._tilt) return;
        card._tilt = true;
        card.addEventListener('mousemove', e => {
            const r = card.getBoundingClientRect();
            const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
            card.style.transform = `translateY(-8px) rotateX(${(-y * 7).toFixed(2)}deg) rotateY(${(x * 7).toFixed(2)}deg)`;
        });
        card.addEventListener('mouseleave', () => { card.style.transform = ''; });
    });
}

/* ===================================================================== KPI cards */
function kpiCardsHtml(prefix) {
    // prefix = warehouse slug (DOM ids: kpi-total-{slug}, ...) or 'master'
    const cards = [
        ['blue', 'total', 'Monthly Total Scans', 'Total container document batches', '📦'],
        ['green', 'valid', 'Gate Passes Validated', 'Gate pass filed as one PDF', '✅'],
        ['amber', 'queue', 'AI Processing Queue', 'Active splitting & extraction', '⏳'],
        ['rose', 'error', 'Exceptions Flagged', 'Mismatches & unreadable QR', '⚠️'],
    ];
    return cards.map(([color, key, label, sub, icon]) => `
        <div class="card-3d-light card-${color}" data-tilt>
            <div class="card-accent-bar ${color}-bar"></div>
            <div class="card-content">
                <span class="card-label">${label}</span>
                <div class="card-metric" id="kpi-${key}-${prefix}">0</div>
                <div class="card-subtext" id="kpi-${key}-sub-${prefix}">${sub}</div>
            </div>
            <div class="card-icon-bubble">${icon}</div>
        </div>`).join('');
}
function applyKpis(prefix, k) {
    animateNumber(document.getElementById(`kpi-total-${prefix}`), k.total || 0);
    animateNumber(document.getElementById(`kpi-valid-${prefix}`), k.validated || 0);
    animateNumber(document.getElementById(`kpi-queue-${prefix}`), k.queue || 0);
    animateNumber(document.getElementById(`kpi-error-${prefix}`), k.exceptions || 0);
    const setSub = (key, html) => { const el = document.getElementById(`kpi-${key}-sub-${prefix}`); if (el) el.innerHTML = html; };
    if (k.date_from || k.date_to) {
        setSub('total', `Processed ${esc(k.date_from || '…')} → ${esc(k.date_to || 'today')}`);
    } else if (k.mom_change_pct === null || k.mom_change_pct === undefined) {
        setSub('total', k.month === 'ALL' ? 'All recorded batches' : `vs ${esc(k.previous_total ?? 0)} last month`);
    } else {
        const up = k.mom_change_pct >= 0;
        setSub('total', `<span class="${up ? 'up' : 'down'}">${up ? '+' : ''}${k.mom_change_pct}% MoM ${up ? '↗' : '↘'}</span> vs ${shortMonth(k.previous_month)}`);
    }
    setSub('valid', `${(k.success_rate ?? 0).toFixed(1)}% success rate`);
    setSub('queue', k.queue ? 'Active splitting & extraction' : 'Queue clear — all caught up');
    setSub('error', k.exceptions ? 'Review required' : 'No exceptions — all clear');
}

/* ===================================================================== layout bootstrap */
function renderNav(counts = {}) {
    document.getElementById('nav-warehouses').innerHTML = WAREHOUSES.map(w => `
        <button class="nav-item" data-view="wh-${w.slug}" onclick="switchWarehouseView('${w.slug}')" title="${esc(w.display_name)}">
            <span class="num">${String(w.page).padStart(2, '0')}</span> ${esc(w.name)}
            <span class="count" id="nav-count-${w.slug}">${counts[w.slug] ?? 0}</span>
        </button>`).join('');
}

function warehouseViewHtml(w) {
    const slug = w.slug;
    return `
<section id="view-wh-${slug}" class="view warehouse-view-page">
    <header class="wh-header">
        <div class="wh-title-group">
            <div class="wh-badge-icon">🏢</div>
            <div>
                <div class="wh-eyebrow">Page ${String(w.page).padStart(2, '0')} · ${esc(w.description)}</div>
                <h1 class="wh-title">${esc(w.display_name)}</h1>
                <p class="wh-subtitle">Real-time Container Document Intake &amp; Verification Console</p>
            </div>
        </div>
        <div class="wh-status-pills">
            <span class="pill pill-live"><span class="dot-pulse"></span> Live Sync</span>
            <span class="pill" id="wh-last-scan-${slug}">Last Scan: —</span>
            <span class="pill pill-station-id">ID: ${esc(w.terminal_id)}</span>
        </div>
    </header>

    <div class="wh-toolbar-card">
        <div class="toolbar-left">
            <div class="field input-field-group">
                <label for="wh-month-select-${slug}">Reporting Period</label>
                <select id="wh-month-select-${slug}" class="select wh-select month-select" onchange="filterWarehouseByMonth('${slug}')"></select>
            </div>
            <div class="field input-field-group">
                <label for="wh-status-select-${slug}">Status</label>
                <select id="wh-status-select-${slug}" class="select status-select" onchange="filterWarehouseByMonth('${slug}')"></select>
            </div>
            ${dateRangeHtml(`wh-date-from-${slug}`, `wh-date-to-${slug}`, `filterWarehouseByMonth('${slug}')`)}
            <div class="field input-field-group">
                <label for="wh-searchby-${slug}">Search by</label>
                <select id="wh-searchby-${slug}" class="select searchby-select"
                        onchange="syncSearchPlaceholder(this, 'wh-search-input-${slug}'); filterWarehouseByMonth('${slug}'); document.getElementById('wh-search-input-${slug}').focus()">${searchByOptionsHtml()}</select>
            </div>
            <div class="field input-field-group search-group">
                <label for="wh-search-input-${slug}">Search</label>
                <div class="input-icon"><span class="ico">🔍</span>
                    <input type="text" id="wh-search-input-${slug}" class="input wh-input-search"
                           placeholder="${SEARCH_PLACEHOLDERS.gatepass}" oninput="debounceWarehouseSearch('${slug}')">
                </div>
            </div>
        </div>
        <div class="toolbar-right">
            <button class="btn btn-export-pdf" id="btn-export-${slug}" onclick="exportWarehousePDF('${slug}')">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5"/><path d="M12 15V3"/></svg>
                Download Monthly Report (PDF)
            </button>
            <button class="btn btn-ghost btn-icon btn-refresh" onclick="refreshWarehouseData('${slug}')" title="Refresh Feed">🔄</button>
        </div>
    </div>

    <div class="wh-kpi-grid">${kpiCardsHtml(slug)}</div>

    <div class="wh-table-card">
        <div class="card-head">
            <div><h2>Document Dashboard — ${esc(w.name)} Records</h2><div class="sub" id="wh-table-sub-${slug}">—</div></div>
            <div class="export-actions">
                <button class="btn btn-ghost btn-sm" onclick="exportList('pdf', '${slug}')" title="Download this list as a PDF report">📥 PDF</button>
                <button class="btn btn-ghost btn-sm" onclick="exportList('excel', '${slug}')" title="Download this list as an Excel sheet">📊 Excel</button>
            </div>
        </div>
        <div class="table-responsive">
            <table class="wh-data-table" id="wh-table-${slug}">
                <thead><tr>
                    <th style="width:130px">Gate Pass ID</th>
                    <th style="width:70px">Type</th>
                    <th style="width:90px">Document</th>
                    <th style="width:110px">Date</th>
                    <th>Customer</th>
                    <th style="width:110px">Vehicle No</th>
                    <th style="width:150px">Processed</th>
                    <th style="width:100px; text-align:center">View</th>
                </tr></thead>
                <tbody id="wh-tbody-${slug}"></tbody>
            </table>
        </div>
        <footer class="wh-table-footer">
            <span class="pagination-info" id="wh-pagination-info-${slug}">Showing 0 to 0 of 0 entries</span>
            <div class="pagination-buttons">
                <button class="btn-page" id="btn-prev-${slug}" onclick="prevWarehousePage('${slug}')">Previous</button>
                <span class="current-page-badge" id="page-num-${slug}">Page 1</span>
                <button class="btn-page" id="btn-next-${slug}" onclick="nextWarehousePage('${slug}')">Next</button>
            </div>
        </footer>
    </div>
</section>`;
}

function renderWarehouseViews() {
    document.getElementById('warehouse-views').innerHTML = WAREHOUSES.map(warehouseViewHtml).join('');
    WAREHOUSES.forEach(w => { whState[w.slug] = whState[w.slug] || { page: 0, total: 0 }; });
}

function populateSelects() {
    document.querySelectorAll('.searchby-select').forEach(s => { if (!s.options.length) s.innerHTML = searchByOptionsHtml(); });
    document.querySelectorAll('.month-select').forEach(s => { s.innerHTML = monthOptionsHtml(CURRENT_MONTH); });
    document.querySelectorAll('.status-select').forEach(s => { s.innerHTML = statusOptionsHtml(); });
    document.querySelectorAll('.warehouse-select').forEach(s => { s.innerHTML = warehouseOptionsHtml('ALL'); });
    document.getElementById('explorer-warehouse-filter').innerHTML = warehouseOptionsHtml('ALL', 'All Warehouses (Global Search)');
    const mo = document.getElementById('explorer-month-filter');
    mo.innerHTML = monthOptionsHtml(CURRENT_MONTH).replace('All Months (Master History)', 'All Months (Historical Master Archive)');
    document.getElementById('master-kpis').innerHTML = kpiCardsHtml('master');
    document.getElementById('pod-month').innerHTML = monthOptionsHtml('ALL').replace('All Months (Master History)', 'All Months');
    const landing = document.getElementById('pref-landing');
    landing.innerHTML = `<option value="main-dashboard">Master Dashboard</option>` +
        WAREHOUSES.map(w => `<option value="wh-${w.slug}">Page ${String(w.page).padStart(2, '0')} — ${esc(w.name)}</option>`).join('') +
        `<option value="explorer">Folder Explorer</option><option value="pods">POD Documents</option><option value="driver-pods">Driver POD</option>`;
    landing.value = getLanding() || 'main-dashboard';
    bindTilt();
}

/* ===================================================================== routing */
const VIEW_TITLES = {
    'main-dashboard': 'Master Dashboard', 'explorer': 'Folder Explorer', 'exceptions': 'Exception Logs (DLQ)',
    'reports': 'AI Report Generator', 'profile': 'User Profile', 'pods': 'POD Documents (Proof of Delivery)',
    'driver-pods': 'Driver POD (Mobile Uploads)',
};

function switchView(viewName, { updateHash = true } = {}) {
    const el = document.getElementById(`view-${viewName}`);
    if (!el) viewName = 'main-dashboard';
    activeView = viewName;
    document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
    document.getElementById(`view-${viewName}`).classList.add('active');
    document.querySelectorAll('.nav-item').forEach(n => n.classList.toggle('active', n.dataset.view === viewName));
    document.body.classList.remove('nav-open');

    let title = VIEW_TITLES[viewName];
    if (viewName.startsWith('wh-')) {
        const w = whBySlug(viewName.slice(3));
        title = w ? `Page ${String(w.page).padStart(2, '0')} — ${w.display_name}` : 'Warehouse';
    }
    document.getElementById('page-title').textContent = title || 'EFL Global IDP';
    document.getElementById('content').scrollTop = 0;

    if (updateHash) {
        const hash = viewName.startsWith('wh-') ? `#/wh/${viewName.slice(3)}`
            : viewName === 'main-dashboard' ? '#/dashboard' : `#/${viewName}`;
        if (location.hash !== hash && !(viewName === 'explorer' && location.hash.startsWith('#/explorer'))) history.replaceState(null, '', hash);
    }
    refreshActiveView();
}

function switchWarehouseView(slug) { switchView(`wh-${slug}`); }

function refreshActiveView(silent = false) {
    if (activeView === 'main-dashboard') refreshMaster(silent);
    else if (activeView.startsWith('wh-')) loadWarehouse(activeView.slice(3), silent);
    else if (activeView === 'explorer') loadExplorerFolders(silent);
    else if (activeView === 'exceptions') fetchExceptions();
    else if (activeView === 'pods') loadPods(silent);
    else if (activeView === 'driver-pods') loadDriverPods(silent);
}

function routeFromHash() {
    const h = location.hash || '';
    let m;
    if ((m = h.match(/^#\/wh\/([a-z]+)/))) return switchWarehouseView(m[1]);
    if ((m = h.match(/^#\/explorer(?:\/(.+))?/))) {
        switchView('explorer', { updateHash: false });
        if (m[1]) { document.getElementById('explorer-gp-input').value = decodeURIComponent(m[1]); locateFolder(); }
        return;
    }
    if ((m = h.match(/^#\/(exceptions|reports|profile|dashboard|driver-pods|pods)/))) return switchView(m[1] === 'dashboard' ? 'main-dashboard' : m[1]);
    switchView(getLanding() || 'main-dashboard');
}
function getLanding() { try { return localStorage.getItem('idp.landing'); } catch (e) { return null; } }
function saveLanding(v) { try { localStorage.setItem('idp.landing', v); toast('Default landing page saved for this browser.', 'ok'); } catch (e) { /* storage blocked */ } }

/* ===================================================================== MASTER DASHBOARD */
// v1.3.6: any master filter change -> reset to page 1 and re-run the search (KPIs + table)
function applyMasterFilters() { masterState.page = 0; refreshMaster(); }
let _masterSeq = 0;
async function refreshMaster(silent = false) {
    const seq = ++_masterSeq;
    const month = document.getElementById('master-month').value || CURRENT_MONTH;
    document.getElementById('network-sub').textContent = `${monthLabel(month)} throughput per facility — click a warehouse to open its page`;
    fetchDocuments(silent);
    try {
        const [stats, summary] = await Promise.all([
            api('/documents/stats', {
                month,
                warehouse: document.getElementById('master-warehouse').value,
                date_from: document.getElementById('master-date-from').value,
                date_to: document.getElementById('master-date-to').value,
            }),
            api('/warehouses/summary', { month }),
        ]);
        if (seq !== _masterSeq) return; // a newer filter change is already loading
        applyKpis('master', stats);
        renderNetwork(summary);
    } catch (e) { if (!silent && seq === _masterSeq) toast(`Could not load dashboard KPIs: ${e.message}`, 'err'); }
}

function renderNetwork(summary) {
    document.getElementById('wh-network').innerHTML = summary.warehouses.map(w => {
        const t = w.total || 0, pct = n => t ? (n * 100 / t).toFixed(1) : 0;
        return `
        <button class="wh-tile" onclick="switchWarehouseView('${w.slug}')">
            <div class="wh-tile-top"><span class="pg">PAGE ${String(w.page).padStart(2, '0')}</span><span class="tid">${esc(w.terminal_id)}</span></div>
            <h3>${esc(w.display_name)}</h3>
            <div class="nums">
                <div><b>${t.toLocaleString()}</b>scans</div>
                <div><b>${(w.validated || 0).toLocaleString()}</b>valid</div>
                <div><b style="color:${w.exceptions ? 'var(--rose)' : 'inherit'}">${(w.exceptions || 0).toLocaleString()}</b>except.</div>
            </div>
            <div class="meter" title="${w.success_rate}% success">
                <i class="m-ok" style="width:${pct(w.validated)}%"></i><i class="m-wait" style="width:${pct(w.queue)}%"></i><i class="m-err" style="width:${pct(w.exceptions)}%"></i>
            </div>
        </button>`;
    }).join('');
    document.getElementById('general-count').textContent = `General / Unassigned: ${(summary.general.total || 0).toLocaleString()}`;
}

let _docsSeq = 0;
async function fetchDocuments(silent = false) {
    const seq = ++_docsSeq;
    const tbody = document.getElementById('dashboard-table-body');
    const params = {
        skip: masterState.page * MASTER_PAGE_SIZE, limit: MASTER_PAGE_SIZE,
        month: document.getElementById('master-month').value,
        warehouse: document.getElementById('master-warehouse').value,
        status: document.getElementById('master-status').value,
        q: document.getElementById('master-search').value.trim(),
        search_by: document.getElementById('master-searchby').value,
        date_from: document.getElementById('master-date-from').value,
        date_to: document.getElementById('master-date-to').value,
    };
    if (!silent && !tbody.children.length) tbody.innerHTML = skeletonRows(9, 5);
    try {
        const data = await api('/documents/paginated', params);
        if (seq !== _docsSeq || !data) return; // stale response — a newer search replaced it
        masterState.total = data.total;
        renderMasterRows(data.documents);
        updatePagination('master', data.total, masterState.page, MASTER_PAGE_SIZE);
        document.getElementById('last-updated').textContent = `Updated ${fmtDate(new Date().toISOString())} · ${data.total.toLocaleString()} record(s) in view`;
    } catch (e) {
        if (seq !== _docsSeq) return;
        tbody.innerHTML = `<tr class="empty-row"><td colspan="9"><span class="big">⚠️</span>Could not load documents: ${esc(e.message)}</td></tr>`;
    }
}

function renderMasterRows(docs) {
    const tbody = document.getElementById('dashboard-table-body');
    if (!docs.length) { tbody.innerHTML = emptyRow(9, 'No documents match these filters.'); return; }
    tbody.innerHTML = docs.map(doc => `
        <tr>
            <td>${gpCell(doc)}</td>
            <td>${dirCell(doc)}</td>
            <td>${docTypeCell(doc)}</td>
            <td style="white-space:nowrap">${fmtDocDate(doc.doc_date)}</td>
            <td class="cell-strong">${textCell(doc.customer)}</td>
            <td class="mono" style="white-space:nowrap">${textCell(doc.vehicle_no)}</td>
            <td>${whTag(doc.warehouse)}</td>
            <td style="white-space:nowrap">${fmtDate(doc.created_at)}</td>
            <td>${downloadCell(doc)}</td>
        </tr>`).join('');
}

function prevPage() { if (masterState.page > 0) { masterState.page--; fetchDocuments(); } }
function nextPage() { if ((masterState.page + 1) * MASTER_PAGE_SIZE < masterState.total) { masterState.page++; fetchDocuments(); } }

function updatePagination(prefix, total, page, size) {
    const ids = prefix === 'master'
        ? { info: 'pagination-info', prev: 'btn-prev-page', next: 'btn-next-page', num: 'master-page-num' }
        : { info: `wh-pagination-info-${prefix}`, prev: `btn-prev-${prefix}`, next: `btn-next-${prefix}`, num: `page-num-${prefix}` };
    const start = total === 0 ? 0 : page * size + 1, end = Math.min((page + 1) * size, total);
    const pages = Math.max(1, Math.ceil(total / size));
    document.getElementById(ids.info).textContent = `Showing ${start.toLocaleString()}–${end.toLocaleString()} of ${total.toLocaleString()} records`;
    document.getElementById(ids.prev).disabled = page === 0;
    document.getElementById(ids.next).disabled = end >= total;
    document.getElementById(ids.num).textContent = `Page ${page + 1} of ${pages}`;
}

function skeletonRows(cols, rows) {
    return Array.from({ length: rows }, () => `<tr>${Array.from({ length: cols }, () => '<td><span class="skel"></span></td>').join('')}</tr>`).join('');
}
function emptyRow(cols, msg) { return `<tr class="empty-row"><td colspan="${cols}"><span class="big">🗂️</span>${esc(msg)}</td></tr>`; }

function gpCell(doc) {
    const gp = doc.gate_pass_no;
    if (!gp || gp === 'Unknown' || gp === 'Pending') return `<span class="muted">${esc(gp || '—')}</span>`;
    return `<button class="gp-link" onclick='openDocModal(${esc(JSON.stringify(doc))})' title="Open documents">${esc(gpLabel(gp))}</button>`;
}

function rowActions(doc, { allowDelete = false } = {}) {
    const hasFolder = !!doc.folder_path;
    const gpOk = doc.gate_pass_no && !['Unknown', 'Pending'].includes(doc.gate_pass_no);
    const canReprocess = !!doc.source_folder && (isProblem(doc.status) || !hasFolder) && !isQueued(doc.status);
    const docJson = esc(JSON.stringify(doc));
    return `<div class="row-actions">
        <button class="act" title="View sequenced documents" ${hasFolder ? '' : 'disabled'} onclick='openDocModal(${docJson})'>👁️</button>
        ${gpOk ? `<a class="act" title="Open Gate Pass deep-link viewer (new tab)" href="${deepLink(doc.gate_pass_no)}" target="_blank" rel="noopener">🔗</a>`
               : `<button class="act" disabled title="No Gate Pass number yet">🔗</button>`}
        <button class="act" title="${canReprocess ? 'Re-queue this scan through the AI pipeline' : 'Reprocess is available for failed scans'}" ${canReprocess ? '' : 'disabled'} onclick='reprocessDoc(${docJson})'>🔁</button>
        ${allowDelete ? `<button class="act danger" title="Delete record and folder" onclick="deleteDocument(${jsArg(doc.id)})">🗑️</button>` : ''}
    </div>`;
}

async function triggerIngestion() {
    try {
        const data = await api('/trigger-ingestion', {}, { method: 'POST' });
        toast(data.message, 'ok');
        setTimeout(() => refreshActiveView(true), 1200);
    } catch (e) { toast(`Could not start ingestion: ${e.message}`, 'err'); }
}

async function autoPollIngestion() {
    try { await api('/trigger-ingestion', {}, { method: 'POST' }); } catch (e) { /* silent */ }
    refreshActiveView(true);
    refreshNavCounts();
}

async function deleteDocument(id) {
    if (!isAdmin()) { toast('Only administrators can delete documents.', 'warn'); return false; }
    if (!id || !confirm('Delete this document record and its folder? This cannot be undone.')) return false;
    try {
        await api(`/documents/${enc(id)}`, {}, { method: 'DELETE' });
        toast('Document deleted.', 'ok');
        refreshActiveView(true);
        return true;
    } catch (e) { toast(`Failed to delete document: ${e.message}`, 'err'); return false; }
}

async function reprocessDoc(doc) {
    if (!isAdmin()) { toast('Only administrators can reprocess scans.', 'warn'); return; }
    if (!doc.source_folder) return;
    try {
        const data = await api(`/scanner-pdfs/${enc(doc.source_folder + '.pdf')}/reprocess`, { warehouse: doc.warehouse }, { method: 'POST' });
        toast(`${data.message} (${data.warehouse})`, 'ok');
        setTimeout(() => refreshActiveView(true), 800);
    } catch (e) { toast(e.message, e.status === 404 ? 'warn' : 'err'); }
}

/* ===================================================================== WAREHOUSE PAGES */
function whFilters(slug) {
    return {
        warehouse: whBySlug(slug).name,
        month: document.getElementById(`wh-month-select-${slug}`).value,
        status: document.getElementById(`wh-status-select-${slug}`).value,
        q: document.getElementById(`wh-search-input-${slug}`).value.trim(),
        search_by: document.getElementById(`wh-searchby-${slug}`).value,
        date_from: document.getElementById(`wh-date-from-${slug}`).value,
        date_to: document.getElementById(`wh-date-to-${slug}`).value,
    };
}

async function loadWarehouse(slug, silent = false) {
    const w = whBySlug(slug);
    if (!w) return;
    const st = whState[slug];
    const f = whFilters(slug);
    const tbody = document.getElementById(`wh-tbody-${slug}`);
    if (!silent && !tbody.children.length) tbody.innerHTML = skeletonRows(8, 6);
    const seq = st.seq = (st.seq || 0) + 1;
    try {
        const [stats, data] = await Promise.all([
            api('/documents/stats', { warehouse: f.warehouse, month: f.month, date_from: f.date_from, date_to: f.date_to }),
            api('/documents/paginated', { ...f, skip: st.page * WH_PAGE_SIZE, limit: WH_PAGE_SIZE, with_counts: true }),
        ]);
        if (seq !== st.seq || !stats || !data) return; // stale response — a newer search replaced it
        applyKpis(slug, stats);
        document.getElementById(`wh-last-scan-${slug}`).textContent = `Last Scan: ${timeAgo(stats.last_scan_at)}`;
        st.total = data.total;
        renderWarehouseRows(slug, data.documents);
        updatePagination(slug, data.total, st.page, WH_PAGE_SIZE);
        document.getElementById(`wh-table-sub-${slug}`).textContent =
            `${filterLabel(f)} · ${data.total.toLocaleString()} record(s) originating from ${w.name} only`;
    } catch (e) {
        if (seq !== st.seq) return;
        tbody.innerHTML = `<tr class="empty-row"><td colspan="8"><span class="big">⚠️</span>Could not load ${esc(w.name)} data: ${esc(e.message)}</td></tr>`;
    }
}

function renderWarehouseRows(slug, docs) {
    const tbody = document.getElementById(`wh-tbody-${slug}`);
    if (!docs.length) {
        tbody.innerHTML = emptyRow(8, `No ${whBySlug(slug).name} documents for this period yet. Scans from the ${whBySlug(slug).terminal_id} Bat Server will appear here automatically.`);
        return;
    }
    tbody.innerHTML = docs.map(doc => `
        <tr>
            <td>${gpCell(doc)}</td>
            <td>${dirCell(doc)}</td>
            <td>${docTypeCell(doc)}</td>
            <td style="white-space:nowrap">${fmtDocDate(doc.doc_date)}</td>
            <td class="cell-strong">${textCell(doc.customer)}</td>
            <td class="mono" style="white-space:nowrap">${textCell(doc.vehicle_no)}</td>
            <td style="white-space:nowrap">${fmtDate(doc.created_at)}<span class="cell-sub">${esc(timeAgo(doc.created_at))}</span></td>
            <td>${downloadCell(doc)}</td>
        </tr>`).join('');
}

function filterWarehouseByMonth(slug) { whState[slug].page = 0; loadWarehouse(slug); }
function debounceWarehouseSearch(slug) { debounce(`wh-${slug}`, () => { whState[slug].page = 0; loadWarehouse(slug); }); }
function refreshWarehouseData(slug) { loadWarehouse(slug); toast(`${whBySlug(slug).name} feed refreshed.`); }
function prevWarehousePage(slug) { if (whState[slug].page > 0) { whState[slug].page--; loadWarehouse(slug); } }
function nextWarehousePage(slug) { if ((whState[slug].page + 1) * WH_PAGE_SIZE < whState[slug].total) { whState[slug].page++; loadWarehouse(slug); } }

async function refreshNavCounts() {
    try {
        const s = await api('/warehouses/summary', { month: CURRENT_MONTH });
        s.warehouses.forEach(w => { const el = document.getElementById(`nav-count-${w.slug}`); if (el) el.textContent = w.total; });
        const ex = s.overall.exceptions || 0;
        document.getElementById('nav-count-exceptions').textContent = ex;
        document.getElementById('top-alerts').textContent = ex;
    } catch (e) { /* offline */ }
    try {
        const p = await api('/pods/stats');
        if (p) document.getElementById('nav-count-pods').textContent = p.total;
    } catch (e) { /* POD API unavailable */ }
    try {
        const d = await api('/driver-pods/stats');
        if (d) setDriverPodCounts(d);
    } catch (e) { /* Driver POD API unavailable */ }
}

/* ===================================================================== PDF REPORT EXPORT */
async function exportWarehousePDF(slug) {
    const w = whBySlug(slug);
    const f = whFilters(slug);
    const btn = document.getElementById(`btn-export-${slug}`);
    const original = btn.innerHTML;
    btn.disabled = true; btn.textContent = 'Preparing report…';
    try {
        const [stats, data] = await Promise.all([
            api('/documents/stats', { warehouse: f.warehouse, month: f.month }),
            api('/documents/paginated', { warehouse: f.warehouse, month: f.month, status: f.status, skip: 0, limit: 10000 }),
        ]);
        const rows = data.documents.slice().sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
        const generatedAt = new Date();
        const hash = sha256Hex(JSON.stringify({ warehouse: w.name, month: f.month, status: f.status, kpis: [stats.total, stats.validated, stats.queue, stats.exceptions],
            rows: rows.map(r => [r.gate_pass_no, r.container_no, r.status, r.created_at]) }));
        if (window.jspdf && window.jspdf.jsPDF) buildJsPdfReport(w, f, stats, rows, generatedAt, hash);
        else printFallbackReport(w, f, stats, rows, generatedAt, hash);
        toast(`${w.name} report for ${monthLabel(f.month)} generated (${rows.length} records).`, 'ok');
    } catch (e) {
        toast(`Report generation failed: ${e.message}`, 'err');
    } finally {
        btn.disabled = false; btn.innerHTML = original;
    }
}

function buildJsPdfReport(w, f, stats, rows, generatedAt, hash) {
    const { jsPDF } = window.jspdf;
    const doc = new jsPDF({ unit: 'pt', format: 'a4' });
    const W = doc.internal.pageSize.getWidth(), H = doc.internal.pageSize.getHeight(), M = 40;
    const blue = [29, 78, 216], slate = [15, 23, 42], muted = [100, 116, 139];
    const period = monthLabel(f.month);
    const genStr = fmtDate(generatedAt.toISOString()) + ' (Asia/Colombo)';

    // Header band + logotype
    doc.setFillColor(...blue); doc.rect(0, 0, W, 78, 'F');
    doc.setFillColor(255, 255, 255); doc.roundedRect(M, 20, 40, 40, 6, 6, 'F');
    doc.setTextColor(...blue); doc.setFont('helvetica', 'bold'); doc.setFontSize(13); doc.text('EFL', M + 20, 45, { align: 'center' });
    doc.setTextColor(255, 255, 255); doc.setFontSize(17); doc.text('EFL GLOBAL', M + 52, 38);
    doc.setFont('helvetica', 'normal'); doc.setFontSize(9); doc.text('Intelligent Document Processing - Warehouse Audit Report', M + 52, 53);
    doc.setFontSize(9); doc.text(`Terminal ID: ${w.terminal_id}`, W - M, 38, { align: 'right' });
    doc.text(`Dashboard Page ${String(w.page).padStart(2, '0')}`, W - M, 53, { align: 'right' });

    // Title block
    doc.setTextColor(...slate); doc.setFont('helvetica', 'bold'); doc.setFontSize(18);
    doc.text(`${w.display_name}`, M, 112);
    doc.setFont('helvetica', 'normal'); doc.setFontSize(10); doc.setTextColor(...muted);
    doc.text(w.description, M, 128);
    doc.setTextColor(...slate); doc.setFont('helvetica', 'bold');
    doc.text(`Reporting Period: ${period}`, M, 148);
    doc.setFont('helvetica', 'normal'); doc.setTextColor(...muted);
    doc.text(`Generated: ${genStr}${f.status && f.status !== 'ALL' ? `   |   Status filter: ${f.status}` : ''}`, M, 162);

    // KPI summary
    const mom = (stats.mom_change_pct === null || stats.mom_change_pct === undefined) ? 'n/a' : `${stats.mom_change_pct >= 0 ? '+' : ''}${stats.mom_change_pct}%`;
    doc.autoTable({
        startY: 178, margin: { left: M, right: M },
        head: [['Total Processed', 'Gate Passes Validated', 'AI Processing Queue', 'Exceptions Flagged', 'Success Rate', 'MoM Change']],
        body: [[stats.total, stats.validated, stats.queue, stats.exceptions, `${(stats.success_rate || 0).toFixed(1)}%`, mom]],
        theme: 'grid',
        headStyles: { fillColor: [239, 246, 255], textColor: blue, fontStyle: 'bold', fontSize: 8, halign: 'center' },
        bodyStyles: { fontSize: 13, fontStyle: 'bold', halign: 'center', textColor: slate, cellPadding: 8 },
        styles: { lineColor: [226, 232, 240], lineWidth: 0.6 },
    });

    // Full document audit table
    let y = doc.lastAutoTable.finalY + 26;
    doc.setFont('helvetica', 'bold'); doc.setFontSize(11); doc.setTextColor(...slate);
    doc.text(`Full Document Audit Table (${rows.length} record${rows.length === 1 ? '' : 's'})`, M, y);
    doc.autoTable({
        startY: y + 8, margin: { left: M, right: M, bottom: 54 },
        head: [['#', 'Gate Pass', 'Container No', 'Destination', 'Status', 'Processed (Colombo)']],
        body: rows.length ? rows.map((r, i) => [i + 1, gpLabel(r.gate_pass_no), r.container_no, r.destination_location || '-', r.status, fmtDate(r.created_at)])
                          : [[{ content: 'No documents recorded for this period.', colSpan: 6, styles: { halign: 'center', textColor: muted } }]],
        theme: 'striped',
        headStyles: { fillColor: blue, textColor: 255, fontSize: 8.5 },
        bodyStyles: { fontSize: 8.5, textColor: [51, 65, 85] },
        alternateRowStyles: { fillColor: [248, 250, 252] },
        columnStyles: { 0: { cellWidth: 28, halign: 'right' } },
        didParseCell: d => {
            if (d.section === 'body' && d.column.index === 4) {
                const s = String(d.cell.raw).toUpperCase();
                if (['VALID', 'SUCCESS', 'VERIFIED'].includes(s)) d.cell.styles.textColor = [6, 95, 70];
                else if (['WARNING', 'ERROR', 'UNKNOWN'].includes(s)) d.cell.styles.textColor = [153, 27, 27];
                else d.cell.styles.textColor = [146, 64, 14];
                d.cell.styles.fontStyle = 'bold';
            }
        },
    });

    // Signature & verification block
    y = doc.lastAutoTable.finalY + 30;
    if (y > H - 170) { doc.addPage(); y = 70; }
    doc.setDrawColor(226, 232, 240); doc.setFillColor(248, 250, 252);
    doc.roundedRect(M, y, W - 2 * M, 112, 8, 8, 'FD');
    doc.setFont('helvetica', 'bold'); doc.setFontSize(9.5); doc.setTextColor(...slate);
    doc.text('Authorisation & Verification', M + 14, y + 20);
    doc.setFont('helvetica', 'normal'); doc.setFontSize(8); doc.setTextColor(...muted);
    doc.text('Security verification hash (SHA-256 of report contents):', M + 14, y + 36);
    doc.setFont('courier', 'normal'); doc.setFontSize(7.5); doc.setTextColor(...slate);
    doc.text(hash, M + 14, y + 48);
    doc.setFont('helvetica', 'normal'); doc.setFontSize(8.5); doc.setTextColor(...slate);
    const colW = (W - 2 * M - 28) / 3;
    ['Prepared by (IDP Operator)', 'Verified by (Facility Supervisor)', 'Date'].forEach((label, i) => {
        const x = M + 14 + i * (colW + 7);
        doc.setDrawColor(148, 163, 184); doc.line(x, y + 88, x + colW - 10, y + 88);
        doc.setTextColor(...muted); doc.text(label, x, y + 101);
    });

    // Footer on every page
    const pages = doc.internal.getNumberOfPages();
    for (let p = 1; p <= pages; p++) {
        doc.setPage(p);
        doc.setDrawColor(226, 232, 240); doc.line(M, H - 36, W - M, H - 36);
        doc.setFont('helvetica', 'normal'); doc.setFontSize(7.5); doc.setTextColor(...muted);
        doc.text(`EFL Global IDP  |  ${w.name} (${w.terminal_id})  |  ${period}  |  Generated ${fmtDate(generatedAt.toISOString())}  |  SHA-256 ${hash.slice(0, 12)}`, M, H - 22);
        doc.text(`Page ${p} of ${pages}`, W - M, H - 22, { align: 'right' });
    }

    const fileMonth = f.month === 'ALL' ? 'All-Months' : f.month;
    doc.save(`EFL_${w.name}_Warehouse_Report_${fileMonth}.pdf`);
}

function printFallbackReport(w, f, stats, rows, generatedAt, hash) {
    const win = window.open('', '_blank');
    if (!win) { toast('Allow pop-ups to print the report.', 'warn'); return; }
    const period = monthLabel(f.month);
    win.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>EFL ${esc(w.name)} Report ${esc(period)}</title>
        <style>body{font-family:Inter,Arial,sans-serif;color:#0f172a;margin:32px}h1{margin:0;color:#1d4ed8}table{width:100%;border-collapse:collapse;margin-top:14px;font-size:12px}
        th,td{border:1px solid #e2e8f0;padding:6px 8px;text-align:left}th{background:#eff6ff;color:#1d4ed8}.k td{font-size:18px;font-weight:700;text-align:center}
        .muted{color:#64748b;font-size:12px}.sig{display:flex;gap:30px;margin-top:50px}.sig div{flex:1;border-top:1px solid #94a3b8;padding-top:6px;font-size:12px;color:#64748b}</style></head><body>
        <h1>EFL GLOBAL</h1><div class="muted">Intelligent Document Processing — Warehouse Audit Report · ${esc(w.terminal_id)}</div>
        <h2>${esc(w.display_name)}</h2><div><b>Reporting Period:</b> ${esc(period)}</div><div class="muted">Generated ${esc(fmtDate(generatedAt.toISOString()))}</div>
        <table class="k"><tr><th>Total Processed</th><th>Validated</th><th>Queue</th><th>Exceptions</th><th>Success Rate</th></tr>
        <tr><td>${stats.total}</td><td>${stats.validated}</td><td>${stats.queue}</td><td>${stats.exceptions}</td><td>${(stats.success_rate || 0).toFixed(1)}%</td></tr></table>
        <table><tr><th>#</th><th>Gate Pass</th><th>Container</th><th>Destination</th><th>Status</th><th>Processed</th></tr>
        ${rows.map((r, i) => `<tr><td>${i + 1}</td><td>${esc(gpLabel(r.gate_pass_no))}</td><td>${esc(r.container_no)}</td><td>${esc(r.destination_location || '-')}</td><td>${esc(r.status)}</td><td>${esc(fmtDate(r.created_at))}</td></tr>`).join('')}
        </table><p class="muted">Security verification hash (SHA-256): <code>${hash}</code></p>
        <div class="sig"><div>Prepared by (IDP Operator)</div><div>Verified by (Facility Supervisor)</div><div>Date</div></div>
        <script>window.onload=()=>window.print()<\/script></body></html>`);
    win.document.close();
}

/* SHA-256 (pure JS — crypto.subtle is unavailable on plain-HTTP origins) */
function sha256Hex(message) {
    const K = [0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2];
    const H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    const bytes = new TextEncoder().encode(message);
    const bitLen = bytes.length * 8;
    const total = Math.ceil((bytes.length + 9) / 64) * 64;
    const buf = new Uint8Array(total);
    buf.set(bytes); buf[bytes.length] = 0x80;
    const dv = new DataView(buf.buffer);
    dv.setUint32(total - 8, Math.floor(bitLen / 0x100000000)); dv.setUint32(total - 4, bitLen >>> 0);
    const Wd = new Uint32Array(64);
    const rotr = (x, n) => (x >>> n) | (x << (32 - n));
    for (let off = 0; off < total; off += 64) {
        for (let i = 0; i < 16; i++) Wd[i] = dv.getUint32(off + i * 4);
        for (let i = 16; i < 64; i++) {
            const s0 = rotr(Wd[i - 15], 7) ^ rotr(Wd[i - 15], 18) ^ (Wd[i - 15] >>> 3);
            const s1 = rotr(Wd[i - 2], 17) ^ rotr(Wd[i - 2], 19) ^ (Wd[i - 2] >>> 10);
            Wd[i] = (Wd[i - 16] + s0 + Wd[i - 7] + s1) >>> 0;
        }
        let [a, b, c, d, e, f, g, h] = H;
        for (let i = 0; i < 64; i++) {
            const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25), ch = (e & f) ^ (~e & g);
            const t1 = (h + S1 + ch + K[i] + Wd[i]) >>> 0;
            const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22), maj = (a & b) ^ (a & c) ^ (b & c);
            const t2 = (S0 + maj) >>> 0;
            h = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
        }
        H[0] = (H[0] + a) >>> 0; H[1] = (H[1] + b) >>> 0; H[2] = (H[2] + c) >>> 0; H[3] = (H[3] + d) >>> 0;
        H[4] = (H[4] + e) >>> 0; H[5] = (H[5] + f) >>> 0; H[6] = (H[6] + g) >>> 0; H[7] = (H[7] + h) >>> 0;
    }
    return H.map(x => x.toString(16).padStart(8, '0')).join('');
}

/* ===================================================================== DOCUMENT VIEWER MODAL */
let modalCtx = null;
async function openDocModal(doc) {
    const key = doc.id || doc.gate_pass_no;
    modalCtx = { key, doc, files: [] };
    document.getElementById('doc-modal-title').innerHTML =
        `📂 ${esc(gpLabel(doc.gate_pass_no))} ${doc.doc_type ? `<span class="doc-pill">${esc(doc.doc_type)}</span>` : ''} ${dirCell(doc)} ${whTag(doc.warehouse)}`;
    const gpOk = doc.gate_pass_no && !['Unknown', 'Pending'].includes(doc.gate_pass_no);
    // v1.3.0 details strip (full GDN / GRN number lives here, not in the table)
    const det = document.getElementById('doc-modal-details');
    if (det) {
        const hist = doc.replace_count ? ` · Replaced ${doc.replace_count}× (last ${fmtDate(doc.last_replaced_at)})` : '';
        det.innerHTML = `
            <span>GDN / GRN No: <b class="mono">${doc.doc_number ? esc(doc.doc_number)
                : (doc.doc_source === 'gate-pass' ? '<span class="muted" style="font-weight:400">— (no GRN/GDN page — details read from gate pass)</span>' : textCell(''))}</b></span>
            ${(doc.po_numbers || []).length ? `<span>PO No: <b class="mono">${esc(doc.po_numbers.join(', '))}</b></span>` : ''}
            <span>Date: <b>${fmtDocDate(doc.doc_date)}</b></span>
            <span>Customer: <b>${textCell(doc.customer)}</b></span>
            <span>Vehicle No: <b class="mono">${textCell(doc.vehicle_no)}</b></span>
            <span>Processed: <b>${fmtDate(doc.created_at)}${esc(hist)}</b></span>
            ${isProblem(doc.status) && doc.error_message ? `<span class="det-warn">⚠️ ${esc(doc.error_message)}</span>` : ''}`;
    }
    const xl = document.getElementById('doc-modal-excel'), zp = document.getElementById('doc-modal-zip');
    [xl, zp].forEach(a => a && a.classList.toggle('hidden', !gpOk || !doc.folder_path));
    if (gpOk && xl) xl.href = gpDownloadUrl(doc.gate_pass_no, 'excel');
    if (gpOk && zp) zp.href = gpDownloadUrl(doc.gate_pass_no, 'zip');
    // Reprocess / Delete: admins only
    const adm = document.getElementById('doc-modal-admin');
    if (adm) {
        const canReprocess = !!doc.source_folder && (isProblem(doc.status) || !doc.folder_path) && !isQueued(doc.status);
        adm.classList.toggle('hidden', !isAdmin());
        adm.innerHTML = isAdmin() ? `
            <button class="btn btn-ghost btn-sm" ${canReprocess ? '' : 'disabled'} title="${canReprocess ? 'Re-queue this scan through the AI pipeline' : 'Reprocess is available for failed scans'}"
                    onclick='closeDocModal(); reprocessDoc(${esc(JSON.stringify(doc))})'>🔁 Reprocess</button>
            <button class="btn btn-danger-ghost btn-sm" title="Delete record and folder"
                    onclick="deleteDocument(${jsArg(doc.id)}).then(ok => { if (ok) closeDocModal(); })">🗑️ Delete</button>` : '';
    }
    const dl = document.getElementById('doc-modal-deeplink');
    dl.classList.toggle('hidden', !gpOk); dl.href = gpOk ? deepLink(doc.gate_pass_no) : '#';
    document.getElementById('doc-modal-explorer').classList.remove('hidden');
    document.getElementById('doc-modal-explorer').onclick = () => { closeDocModal(); openInExplorer(doc.gate_pass_no && gpOk ? doc.gate_pass_no : key); };
    document.getElementById('doc-modal-files').innerHTML = '<div class="muted" style="padding:10px">Loading documents…</div>';
    document.getElementById('doc-modal-iframe').src = 'about:blank';
    document.getElementById('doc-modal-download').classList.add('hidden');
    document.getElementById('doc-modal').classList.add('open');
    try {
        const data = await api(`/documents/${enc(key)}/files`);
        modalCtx.files = data.files || [];
        if (!modalCtx.files.length) {
            document.getElementById('doc-modal-files').innerHTML = '<div class="muted" style="padding:10px">No PDFs in this folder.</div>';
            return;
        }
        document.getElementById('doc-modal-files').innerHTML = modalCtx.files.map((f, i) => {
            const pod = isPodFile(f.name);
            return `
            <button class="modal-file ${i === 0 ? 'active' : ''}" data-name="${esc(f.name)}" onclick="modalSelect(${jsArg(f.name)})">
                <span class="doc-ico ${i === 0 || pod ? 'main' : ''}"></span>
                <span><b>${pod ? '📦 ' : ''}${esc(f.name)}</b><span>${fmtSize(f.size)}${i === 0 ? ' · Main document' : pod ? ' · POD (Proof of Delivery)' : ''}</span></span>
            </button>`;
        }).join('');
        if (det && modalCtx.files.some(f => isPodFile(f.name))) {
            det.insertAdjacentHTML('afterbegin', '<span class="pod-badge" title="Signed delivery note received">📦 POD received ✓</span>');
        }
        modalSelect(modalCtx.files[0].name);
    } catch (e) {
        document.getElementById('doc-modal-files').innerHTML = `<div style="padding:10px;color:var(--rose)">${esc(e.message)}</div>`;
    }
}
// If the PDF request fails (401/404/500) the iframe would just show raw error
// text.  Same-origin, so inspect what loaded and replace it with a clear message.
function watchPdfFrame(frame) {
    frame.onload = () => {
        let docEl;
        try { docEl = frame.contentDocument; } catch (e) { return; }
        if (!docEl || frame.dataset.errShown === '1') return;
        const ct = String(docEl.contentType || '').toLowerCase();
        const src = frame.getAttribute('src') || '';
        if (!src || src === 'about:blank' || ct.includes('pdf')) return;
        let detail = (docEl.body && docEl.body.innerText || '').trim();
        try { const j = JSON.parse(detail); if (j && j.detail) detail = j.detail; } catch (e) { /* not JSON */ }
        if (/401|unauthori|expired|credentials/i.test(detail)) detail += ' — please sign in again.';
        frame.dataset.errShown = '1';
        frame.srcdoc = `<div style="font:15px system-ui,sans-serif;padding:40px;color:#b91c1c">
            <h3 style="margin:0 0 8px">This document could not be displayed</h3>
            <div style="color:#444">${esc(detail || 'Unknown error')}</div></div>`;
    };
}
function setPdfFrameSrc(frame, url) {
    frame.removeAttribute('srcdoc');
    frame.dataset.errShown = '0';
    watchPdfFrame(frame);
    frame.src = url;
}
function modalSelect(name) {
    if (!modalCtx) return;
    document.querySelectorAll('#doc-modal-files .modal-file').forEach(b => b.classList.toggle('active', b.dataset.name === name));
    setPdfFrameSrc(document.getElementById('doc-modal-iframe'), fileUrl(modalCtx.key, name));
    const a = document.getElementById('doc-modal-download');
    a.classList.remove('hidden'); a.href = fileUrl(modalCtx.key, name, true); a.setAttribute('download', name);
    a.textContent = `📥 Download ${name}`;
}
function closeDocModal() {
    document.getElementById('doc-modal').classList.remove('open');
    const fr = document.getElementById('doc-modal-iframe');
    fr.removeAttribute('srcdoc'); fr.src = 'about:blank';
    document.getElementById('doc-modal-explorer').textContent = '📁 Open in Folder Explorer';
    clearTimeout(_drvOcrTimer);
    modalCtx = null;
}
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeDocModal(); });

/* ===================================================================== FOLDER EXPLORER */
function explorerScope() {
    return {
        warehouse: document.getElementById('explorer-warehouse-filter').value,
        month: document.getElementById('explorer-month-filter').value,
    };
}
function explorerFiltersChanged() { explorerState.page = 0; loadExplorerFolders(); }

async function loadExplorerFolders(silent = false) {
    const sc = explorerScope();
    const box = document.getElementById('folder-list-container');
    const whName = sc.warehouse === 'ALL' ? 'All warehouses' : (whByName(sc.warehouse)?.display_name || sc.warehouse);
    if (!silent) box.innerHTML = Array.from({ length: 6 }, () => '<div class="folder-chip"><span class="skel"></span></div>').join('');
    try {
        const data = await api('/documents/paginated', { ...sc, has_folder: true, skip: explorerState.page * EXPLORER_PAGE_SIZE, limit: EXPLORER_PAGE_SIZE });
        explorerState.total = data.total;
        document.getElementById('explorer-scope-label').textContent = `${whName} · ${monthLabel(sc.month)} · ${data.total.toLocaleString()} container folder(s)`;
        const currentKey = explorerState.current && explorerState.current.folder_key;
        box.innerHTML = data.documents.length ? data.documents.map(d => `
            <button class="folder-chip ${currentKey === d.id ? 'active' : ''}" data-key="${esc(d.id)}" onclick="locateFolder(${jsArg(d.gate_pass_no && d.gate_pass_no !== 'Unknown' ? d.gate_pass_no : d.id)})" title="${esc(d.folder_path)}">
                <span class="fi">📁</span>
                <span class="ft"><b>${esc(gpLabel(d.gate_pass_no))}</b><span>${esc(d.warehouse)} · ${fmtDate(d.created_at, false)}</span></span>
            </button>`).join('')
            : `<div class="muted" style="grid-column:1/-1;padding:18px;text-align:center">No container folders for ${esc(whName)} in ${esc(monthLabel(sc.month))}.</div>`;
        const pages = Math.max(1, Math.ceil(data.total / EXPLORER_PAGE_SIZE));
        document.getElementById('explorer-pagination-info').textContent = `Page ${explorerState.page + 1} of ${pages}`;
        document.getElementById('btn-prev-explorer').disabled = explorerState.page === 0;
        document.getElementById('btn-next-explorer').disabled = (explorerState.page + 1) * EXPLORER_PAGE_SIZE >= data.total;
    } catch (e) {
        box.innerHTML = `<div style="grid-column:1/-1;color:var(--rose);padding:14px">Failed to load folders: ${esc(e.message)}</div>`;
    }
}
function prevExplorerPage() { if (explorerState.page > 0) { explorerState.page--; loadExplorerFolders(); } }
function nextExplorerPage() { if ((explorerState.page + 1) * EXPLORER_PAGE_SIZE < explorerState.total) { explorerState.page++; loadExplorerFolders(); } }

// Backwards-compatible alias used by older links
function fetchExplorerData() { return loadExplorerFolders(); }

function openInExplorer(gp) {
    document.getElementById('explorer-gp-input').value = gp || '';
    switchView('explorer', { updateHash: false });
    if (gp) locateFolder(gp);
}

async function locateFolder(gpOverride) {
    const input = document.getElementById('explorer-gp-input');
    if (typeof gpOverride === 'string') input.value = gpOverride;
    const gp = input.value.trim();
    const sbSel = document.getElementById('explorer-searchby');
    if (typeof gpOverride === 'string' && sbSel) sbSel.value = 'gatepass';   // folder chips / deep-links are gate pass IDs
    const sbLabel = { gatepass: 'Gate Pass ID', grn: 'GRN No', gdn: 'GDN No' }[sbSel ? sbSel.value : 'gatepass'];
    if (!gp) { toast(`Type a ${sbLabel} first.`, 'warn'); input.focus(); return; }
    history.replaceState(null, '', `#/explorer/${enc(gp)}`);

    const card = document.getElementById('explorer-folder');
    document.getElementById('explorer-empty').classList.add('hidden');
    card.classList.remove('hidden');
    card.innerHTML = `<div class="state-card"><div class="big">🔎</div><h3>Locating ${esc(sbLabel === 'Gate Pass ID' ? gpLabel(gp) : `${sbLabel} ${gp}`)}…</h3><p>Searching every warehouse folder.</p></div>`;
    try {
        const data = await api('/explorer/locate', { gate_pass: gp, search_by: document.getElementById('explorer-searchby').value, ...explorerScope() });
        explorerState.current = data;
        renderExplorerFolder(data);
        document.querySelectorAll('#folder-list-container .folder-chip').forEach(c => c.classList.toggle('active', c.dataset.key === data.folder_key));
    } catch (e) {
        explorerState.current = null;
        card.innerHTML = e.status === 404
            ? `<div class="state-card"><div class="big">🗂️</div><h3>${esc(sbLabel === 'Gate Pass ID' ? `Gate Pass ${gpLabel(gp)}` : `${sbLabel} ${gp}`)} not found</h3>
                 <p>No container folder or record exists for this ID in any warehouse yet. Check the number, or the scan may still be on its way from the warehouse Bat Server.</p></div>`
            : `<div class="state-card"><div class="big">⚠️</div><h3>Search failed</h3><p>${esc(e.message)}</p></div>`;
    }
}

function expandExplorerScope() {
    document.getElementById('explorer-warehouse-filter').value = 'ALL';
    document.getElementById('explorer-month-filter').value = 'ALL';
    explorerFiltersChanged();
    if (explorerState.current) { explorerState.current.in_scope = true; renderExplorerFolder(explorerState.current); }
}
function matchExplorerScope() {
    const d = explorerState.current; if (!d) return;
    document.getElementById('explorer-warehouse-filter').value = whByName(d.warehouse) ? d.warehouse : 'General';
    if (d.month) document.getElementById('explorer-month-filter').value = d.month;
    explorerFiltersChanged();
    d.in_scope = true; renderExplorerFolder(d);
}

function renderExplorerFolder(data) {
    const card = document.getElementById('explorer-folder');
    const rec = data.record || {};
    const w = whByName(data.warehouse);
    const gp = rec.gate_pass_no && rec.gate_pass_no !== 'Unknown' ? rec.gate_pass_no : data.folder_name || data.query;
    const header = `
        <div class="folder-header">
            <div style="min-width:0">
                <h2>📂 ${esc(gpLabel(gp))}</h2>
                <div class="folder-meta">
                    <span>Origin Warehouse: <b>🏢 ${esc(w ? w.display_name : (data.warehouse || 'General'))}</b></span>
                    <span>Period: <b>📅 ${esc(monthLabel(data.month))}</b></span>
                    <span>Processed: <b>${fmtDate(rec.created_at)}</b></span>
                    <span>Type: <b>${esc(rec.doc_direction || data.metadata.doc_direction || '—')} ${esc(rec.doc_type || data.metadata.doc_type || '')}</b></span>
                    <span>GDN / GRN No: <b class="mono">${esc(rec.doc_number || data.metadata.doc_number || '—')}</b></span>
                    <span>Customer: <b>${esc(rec.customer || data.metadata.customer || '—')}</b></span>
                    <span>Vehicle No: <b class="mono">${esc(rec.vehicle_no || data.metadata.vehicle_no || '—')}</b></span>
                </div>
                <div class="folder-path">Path: <code>data/efl_documents/${esc(data.folder_path || '—')}/</code></div>
            </div>
            <div style="display:flex; gap:8px; flex-wrap:wrap">
                ${data.main_pdf && gp ? `<a class="btn btn-primary" href="${gpDownloadUrl(gp, 'pdf')}">📥 PDF</a>
                    <a class="btn btn-ghost" href="${gpDownloadUrl(gp, 'excel')}">📊 Excel</a>
                    <a class="btn btn-ghost" href="${gpDownloadUrl(gp, 'zip')}">📦 Both</a>` : ''}
                ${rec.gate_pass_no && rec.gate_pass_no !== 'Unknown' ? `<a class="btn btn-ghost" href="${deepLink(rec.gate_pass_no)}" target="_blank" rel="noopener">🔗 Deep-Link Viewer</a>` : ''}
            </div>
        </div>
        ${data.in_scope ? '' : `<div class="scope-banner"><span>⚠️ ${esc(data.scope_message)}</span>
            <span style="display:flex;gap:8px"><button class="btn btn-ghost btn-sm" onclick="matchExplorerScope()">Switch filters to this folder</button>
            <button class="btn btn-ghost btn-sm" onclick="expandExplorerScope()">Expand to all warehouses &amp; months</button></span></div>`}`;

    if (!data.folder_ready) {
        card.innerHTML = header + `<div class="state-card"><div class="big">⏳</div><h3>Folder Pending Processing</h3>
            <p>${rec.error_message ? esc(rec.error_message) : 'The AI pipeline has not filed any sequenced PDFs for this Gate Pass yet. This page refreshes automatically.'}</p></div>`;
        return;
    }

    const metaEntries = Object.entries(data.metadata || {}).filter(([, v]) => v !== null && v !== '' && typeof v !== 'object');
    const rows = data.files.map((f, i) => {
        const isJson = f.type === 'metadata';
        const isMain = !isJson && f.name === data.main_pdf;
        const isMerged = f.name === '00_FULL_DOCUMENT.pdf' || f.name === `${data.folder_name}.pdf`;
        return `<tr data-name="${esc(f.name)}" class="${i === 0 ? 'selected' : ''}">
            <td>${i + 1}</td>
            <td><div class="doc-name"><span class="doc-ico ${isJson ? 'json' : ''} ${isMain ? 'main' : ''}"></span>
                <span style="min-width:0"><span class="cell-strong" style="word-break:break-all">${esc(f.name)}</span>
                <span class="cell-sub">${isJson ? 'QR / OCR extracted data' : isMerged ? '📋 Full Package — Gate Pass first + all supporting documents' : isMain ? 'Main document · Gate Pass (sequenced #1)' : docType(f.name)}</span></span></div></td>
            <td style="white-space:nowrap">${fmtSize(f.size)}</td>
            <td><div class="row-actions">
                <button class="act" title="View" onclick="previewExplorerFile(${jsArg(f.name)})">👁️</button>
                ${isJson ? `<button class="act" disabled title="Only individual PDF documents can be downloaded">📥</button>`
                         : `<a class="act" title="Download this PDF" href="${fileUrl(data.folder_key, f.name, true)}" download="${esc(f.name)}">📥</a>`}
            </div></td></tr>`;
    }).join('');

    card.innerHTML = header + `
        <div class="explorer-split">
            <div class="inv-pane">
                <div class="pane-title"><span>Document Inventory</span><span>${data.files.filter(f => !f.type).length} PDF(s) · sequenced</span></div>
                <div class="table-responsive"><table class="wh-data-table inv-table">
                    <thead><tr><th>#</th><th>Document Name</th><th>Size</th><th style="text-align:center">Actions</th></tr></thead>
                    <tbody id="explorer-inv-body">${rows}</tbody>
                </table></div>
                ${metaEntries.length ? `<div class="pane-title" style="border-top:1px solid var(--border)"><span>Extracted Data Summary</span></div>
                <div class="meta-grid">${metaEntries.slice(0, 12).map(([k, v]) => `<div class="meta-item" title="${esc(v)}"><span>${esc(k.replace(/_/g, ' '))}</span><b>${esc(v)}</b></div>`).join('')}</div>` : ''}
            </div>
            <div class="viewer-pane">
                <div class="viewer-toolbar">
                    <span class="vt-name" id="explorer-viewer-name">—</span>
                    <button class="btn btn-ghost btn-sm btn-icon" title="Zoom out" onclick="explorerZoom(-25)">−</button>
                    <span class="zoom-val" id="explorer-zoom-val">Fit</span>
                    <button class="btn btn-ghost btn-sm btn-icon" title="Zoom in" onclick="explorerZoom(25)">+</button>
                    <button class="btn btn-ghost btn-sm" title="Fit to width" onclick="explorerFit()">↔ Fit</button>
                    <button class="btn btn-ghost btn-sm btn-icon" title="Print" onclick="explorerPrint()">🖨️</button>
                    <button class="btn btn-ghost btn-sm btn-icon" title="Open in new tab" onclick="explorerOpenTab()">↗</button>
                    <a class="btn btn-primary btn-sm" id="explorer-viewer-dl" title="Download this PDF">📥 Download</a>
                </div>
                <div class="viewer-frame" id="explorer-viewer-frame">
                    <div class="viewer-empty"><div class="big">📄</div>Select a document to preview it here.</div>
                </div>
            </div>
        </div>`;
    if (data.main_pdf) previewExplorerFile(data.merged_pdf || data.main_pdf);
}

function docType(name) {
    const n = name.toLowerCase();
    if (n === '00_full_document.pdf') return '📋 Full Package (All Documents Merged)';
    if (n.includes('gatepass') || n.startsWith('01_')) return 'Gate Pass';
    if (n.includes('invoice')) return 'Commercial Invoice';
    if (n.includes('packing')) return 'Packing List';
    if (n.includes('delivery')) return 'Delivery Order';
    if (n.includes('customs')) return 'Customs Declaration';
    return 'Supporting document';
}

function previewExplorerFile(name) {
    const d = explorerState.current; if (!d) return;
    const v = explorerState.viewer;
    v.name = name;
    document.querySelectorAll('#explorer-inv-body tr').forEach(r => r.classList.toggle('selected', r.dataset.name === name));
    document.getElementById('explorer-viewer-name').textContent = name;
    const frame = document.getElementById('explorer-viewer-frame');
    const dl = document.getElementById('explorer-viewer-dl');
    if (name.toLowerCase().endsWith('.json')) {
        frame.innerHTML = `<pre class="mono">${esc(JSON.stringify(d.metadata || {}, null, 2))}</pre>`;
        dl.classList.add('hidden');
        return;
    }
    dl.classList.remove('hidden'); dl.href = fileUrl(d.folder_key, name, true); dl.setAttribute('download', name);
    const fragment = v.fit ? '#view=FitH' : `#zoom=${v.zoom}`;
    frame.innerHTML = `<iframe id="explorer-iframe" title="${esc(name)}" src="${fileUrl(d.folder_key, name)}&v=${Date.now()}${fragment}"></iframe>`;
    watchPdfFrame(document.getElementById('explorer-iframe'));
    document.getElementById('explorer-zoom-val').textContent = v.fit ? 'Fit' : `${v.zoom}%`;
}
function explorerZoom(delta) {
    const v = explorerState.viewer;
    v.zoom = Math.min(400, Math.max(25, (v.fit ? 100 : v.zoom) + delta));
    v.fit = false;
    if (v.name) previewExplorerFile(v.name);
}
function explorerFit() { explorerState.viewer.fit = true; if (explorerState.viewer.name) previewExplorerFile(explorerState.viewer.name); }
function explorerPrint() {
    const f = document.getElementById('explorer-iframe');
    try { f.contentWindow.focus(); f.contentWindow.print(); } catch (e) { explorerOpenTab(); }
}
function explorerOpenTab() {
    const d = explorerState.current, n = explorerState.viewer.name;
    if (d && n && !n.endsWith('.json')) window.open(fileUrl(d.folder_key, n), '_blank', 'noopener');
}

/* ===================================================================== EXCEPTIONS */
async function fetchExceptions() {
    const tbody = document.getElementById('exceptions-table-body');
    try {
        const docs = await api('/documents/exceptions', {
            warehouse: document.getElementById('exceptions-warehouse').value,
            month: document.getElementById('exceptions-month').value,
        });
        if (!docs.length) { tbody.innerHTML = emptyRow(8, 'No exceptions — every scan in this scope was validated. 🎉'); return; }
        tbody.innerHTML = docs.slice().reverse().map(doc => `
            <tr>
                <td>${statusBadge(doc.status)}</td>
                <td><span class="mono" style="font-size:.78rem">${esc(doc.source_folder || doc.id)}</span></td>
                <td>${gpCell(doc)}</td>
                <td class="cell-strong">${esc(doc.container_no)}</td>
                <td>${whTag(doc.warehouse)}</td>
                <td style="color:var(--rose-tx);max-width:320px">${esc(doc.error_message || 'Validation failed — review required')}</td>
                <td>${fmtDate(doc.created_at)}</td>
                <td>${rowActions(doc, { allowDelete: true })}</td>
            </tr>`).join('');
    } catch (e) {
        tbody.innerHTML = `<tr class="empty-row"><td colspan="8">Could not load exceptions: ${esc(e.message)}</td></tr>`;
    }
}

/* ===================================================================== POD DOCUMENTS (Proof of Delivery) */
function isPodFile(name) { return /^POD_.*\.pdf$/i.test(String(name || '')); }
function podPdfUrl(id, download = false) {
    return `${API_BASE}/pods/${enc(id)}/pdf?token=${encodeURIComponent(getAuthToken())}${download ? '&download=true' : ''}`;
}
function podFilters() {
    return {
        warehouse: document.getElementById('pod-warehouse').value,
        month: document.getElementById('pod-month').value,
        linked: document.getElementById('pod-linked').value,
        search_by: document.getElementById('pod-searchby').value,
        q: document.getElementById('pod-search').value.trim(),
    };
}
function podFiltersChanged() { podState.page = 0; loadPods(); }
function prevPodPage() { if (podState.page > 0) { podState.page--; loadPods(); } }
function nextPodPage() { if ((podState.page + 1) * POD_PAGE_SIZE < podState.total) { podState.page++; loadPods(); } }

let _podSeq = 0;
async function loadPods(silent = false) {
    const seq = ++_podSeq;
    const tbody = document.getElementById('pod-table-body');
    const f = podFilters();
    if (!silent && !tbody.children.length) tbody.innerHTML = skeletonRows(7, 5);
    try {
        const [data, stats] = await Promise.all([
            api('/pods', { ...f, skip: podState.page * POD_PAGE_SIZE, limit: POD_PAGE_SIZE }),
            api('/pods/stats', { warehouse: f.warehouse, month: f.month }),
        ]);
        if (seq !== _podSeq || !data) return;
        podState.total = data.total;
        renderPodRows(data.pods);
        const start = data.total === 0 ? 0 : podState.page * POD_PAGE_SIZE + 1;
        const end = Math.min((podState.page + 1) * POD_PAGE_SIZE, data.total);
        document.getElementById('pod-pagination-info').textContent = `Showing ${start.toLocaleString()}–${end.toLocaleString()} of ${data.total.toLocaleString()} records`;
        document.getElementById('btn-prev-pods').disabled = podState.page === 0;
        document.getElementById('btn-next-pods').disabled = end >= data.total;
        document.getElementById('pod-page-num').textContent = `Page ${podState.page + 1} of ${Math.max(1, Math.ceil(data.total / POD_PAGE_SIZE))}`;
        document.getElementById('pod-updated').textContent = `Updated ${fmtDate(new Date().toISOString())} · ${data.total.toLocaleString()} POD(s) in view`;
        if (stats) {
            document.getElementById('pod-stat-total').textContent = `${stats.total.toLocaleString()} PODs`;
            document.getElementById('pod-stat-linked').textContent = `✓ ${stats.linked.toLocaleString()} linked`;
            document.getElementById('pod-stat-unlinked').textContent = `${stats.unlinked.toLocaleString()} gate pass not found`;
        }
    } catch (e) {
        if (seq !== _podSeq) return;
        tbody.innerHTML = `<tr class="empty-row"><td colspan="7"><span class="big">⚠️</span>Could not load PODs: ${esc(e.message)}</td></tr>`;
    }
}

function podGpCell(p) {
    if (!p.gate_pass_no) return '<span class="muted">— (not read)</span>';
    if (p.linked) return `<button class="gp-link" title="Open the gate pass documents" onclick="openPodGatePass(${jsArg(p.gate_pass_no)})">${esc(p.gate_pass_no)}</button> <span class="pod-link ok" title="Gate pass found — POD also saved in its folder">✓</span>`;
    return `<span class="mono">${esc(p.gate_pass_no)}</span> <span class="pod-link" title="This gate pass is not in the system (yet). The POD is saved anyway and is linked automatically when the gate pass is processed.">not in system</span>`;
}
function renderPodRows(pods) {
    const tbody = document.getElementById('pod-table-body');
    if (!pods.length) { tbody.innerHTML = emptyRow(7, 'No POD documents match these filters.'); return; }
    tbody.innerHTML = pods.map(p => `
        <tr>
            <td class="mono cell-strong" style="white-space:nowrap">${textCell(p.gdn_number)}</td>
            <td style="white-space:nowrap">${podGpCell(p)}</td>
            <td style="white-space:nowrap">${fmtDocDate(p.pod_date)}</td>
            <td class="cell-strong">${textCell(p.customer)}</td>
            <td>${whTag(p.warehouse)}</td>
            <td style="white-space:nowrap">${fmtDate(p.created_at)}</td>
            <td><div class="dl-actions"><button class="dl-btn view" onclick='openPodModal(${esc(JSON.stringify(p))})'>👁 View</button></div></td>
        </tr>`).join('');
}

async function openPodGatePass(gp) {
    try {
        const docs = await api('/documents/paginated', { q: gp, search_by: 'gatepass', month: 'ALL', limit: 5 });
        const doc = (docs && docs.documents || []).find(d => d.gate_pass_no === gp && d.folder_path);
        if (doc) return openDocModal(doc);
    } catch (e) { /* fall through to the explorer */ }
    openInExplorer(gp);
}

function openPodModal(p) {
    modalCtx = { key: null, doc: null, files: [], pod: p };
    const folder = p.folder_name || 'POD';
    document.getElementById('doc-modal-title').innerHTML =
        `📦 ${esc(folder)} <span class="doc-pill">POD</span> ${whTag(p.warehouse)}`;
    document.getElementById('doc-modal-details').innerHTML = `
        <span>GDN Number: <b class="mono">${textCell(p.gdn_number)}</b></span>
        <span>Gate Pass No: <b class="mono">${textCell(p.gate_pass_no)}</b>${p.gate_pass_no ? (p.linked ? ' <span class="pod-link ok">✓ in system</span>' : ' <span class="pod-link">not in system</span>') : ''}</span>
        <span>Date: <b>${fmtDocDate(p.pod_date)}</b></span>
        <span>Customer: <b>${textCell(p.customer)}</b></span>
        <span>Received: <b>${fmtDate(p.created_at)}</b></span>`;
    ['doc-modal-excel', 'doc-modal-zip', 'doc-modal-deeplink'].forEach(id => document.getElementById(id).classList.add('hidden'));
    const ex = document.getElementById('doc-modal-explorer');
    ex.classList.toggle('hidden', !p.linked);
    ex.onclick = () => { closeDocModal(); openPodGatePass(p.gate_pass_no); };
    const adm = document.getElementById('doc-modal-admin');
    adm.classList.toggle('hidden', !isAdmin());
    adm.innerHTML = isAdmin() ? `<button class="btn btn-danger-ghost btn-sm" title="Delete this POD (file, gate pass copy and record)"
        onclick="deletePod(${jsArg(p.id)}).then(ok => { if (ok) closeDocModal(); })">🗑️ Delete</button>` : '';
    const fileLabel = p.file_name && !p.file_name.startsWith('01_') ? `${folder}_${p.file_name}` : `${folder}.pdf`;
    document.getElementById('doc-modal-files').innerHTML = `
        <button class="modal-file active">
            <span class="doc-ico main"></span>
            <span><b>📦 ${esc(fileLabel)}</b><span>Proof of Delivery${p.gatepass_copy ? ' · also in gate pass folder' : ''}</span></span>
        </button>
        ${p.linked ? `<button class="modal-file" onclick="closeDocModal(); openPodGatePass(${jsArg(p.gate_pass_no)})">
            <span class="doc-ico"></span><span><b>📂 Gate Pass ${esc(p.gate_pass_no)}</b><span>Open the gate pass documents</span></span></button>` : ''}`;
    const dl = document.getElementById('doc-modal-download');
    dl.classList.remove('hidden'); dl.href = podPdfUrl(p.id, true); dl.setAttribute('download', fileLabel);
    dl.textContent = `📥 Download ${fileLabel}`;
    setPdfFrameSrc(document.getElementById('doc-modal-iframe'), podPdfUrl(p.id));
    document.getElementById('doc-modal').classList.add('open');
}

async function deletePod(id) {
    if (!confirm('Delete this POD? The PDF, its copy in the gate pass folder and the record are removed permanently.')) return false;
    try {
        await api(`/pods/${enc(id)}`, {}, { method: 'DELETE' });
        toast('POD deleted.', 'ok');
        loadPods(); refreshNavCounts();
        return true;
    } catch (e) { toast(`Could not delete POD: ${e.message}`, 'err'); return false; }
}

/* ===================================================================== DRIVER POD (mobile uploads from drivers) */
const DRV_STATUS_LABEL = { PENDING: '⏳ Pending', APPROVED: '✅ Approved', DECLINED: '❌ Declined' };
const DRV_TAB_TITLE = { PENDING: 'Pending driver PODs: waiting for approval', APPROVED: 'Approved driver PODs: saved in the main POD folder', DECLINED: 'Declined driver PODs: not linked to the main POD folder' };

function driverPodPdfUrl(id, download = false) {
    return `${API_BASE}/driver-pods/${enc(id)}/pdf?token=${encodeURIComponent(getAuthToken())}${download ? '&download=true' : ''}`;
}
function setDriverPodCounts(d) {
    document.getElementById('nav-count-driver-pods').textContent = d.pending;
    document.getElementById('drv-count-pending').textContent = d.pending;
    document.getElementById('drv-count-approved').textContent = d.approved;
    document.getElementById('drv-count-declined').textContent = d.declined;
}
function setDriverPodTab(status) {
    driverPodState.status = status; driverPodState.page = 0;
    document.querySelectorAll('.drv-tab').forEach(t => t.classList.toggle('active', t.dataset.status === status));
    loadDriverPods();
}
function driverPodFiltersChanged() { driverPodState.page = 0; loadDriverPods(); }
function prevDriverPodPage() { if (driverPodState.page > 0) { driverPodState.page--; loadDriverPods(); } }
function nextDriverPodPage() { if ((driverPodState.page + 1) * DRIVER_POD_PAGE_SIZE < driverPodState.total) { driverPodState.page++; loadDriverPods(); } }

let _drvSeq = 0;
let _drvRows = {};
async function loadDriverPods(silent = false) {
    const seq = ++_drvSeq;
    const tbody = document.getElementById('drv-table-body');
    const st = driverPodState.status;
    document.getElementById('drv-table-title').textContent = DRV_TAB_TITLE[st];
    if (isAdmin()) loadDriverLink();
    try {
        const [data, stats] = await Promise.all([
            api('/driver-pods', { status: st, q: document.getElementById('drv-search').value.trim(),
                skip: driverPodState.page * DRIVER_POD_PAGE_SIZE, limit: DRIVER_POD_PAGE_SIZE }),
            api('/driver-pods/stats'),
        ]);
        if (seq !== _drvSeq || !data) return;
        if (stats) setDriverPodCounts(stats);
        driverPodState.total = data.total;
        renderDriverPodRows(data.submissions);
        const start = data.total === 0 ? 0 : driverPodState.page * DRIVER_POD_PAGE_SIZE + 1;
        const end = Math.min((driverPodState.page + 1) * DRIVER_POD_PAGE_SIZE, data.total);
        document.getElementById('drv-pagination-info').textContent = `Showing ${start.toLocaleString()}–${end.toLocaleString()} of ${data.total.toLocaleString()} records`;
        document.getElementById('btn-prev-drv').disabled = driverPodState.page === 0;
        document.getElementById('btn-next-drv').disabled = end >= data.total;
        document.getElementById('drv-page-num').textContent = `Page ${driverPodState.page + 1} of ${Math.max(1, Math.ceil(data.total / DRIVER_POD_PAGE_SIZE))}`;
        document.getElementById('drv-updated').textContent = `Updated ${fmtDate(new Date().toISOString())}`;
    } catch (e) {
        if (seq !== _drvSeq) return;
        tbody.innerHTML = `<tr class="empty-row"><td colspan="8"><span class="big">⚠️</span>Could not load driver PODs: ${esc(e.message)}</td></tr>`;
    }
}

function renderDriverPodRows(rows) {
    const tbody = document.getElementById('drv-table-body');
    _drvRows = {};
    rows.forEach(r => { _drvRows[r.id] = r; });
    if (!rows.length) {
        const msg = driverPodState.status === 'PENDING' ? 'No driver PODs waiting for approval.' : 'No driver PODs match these filters.';
        tbody.innerHTML = emptyRow(8, msg); return;
    }
    tbody.innerHTML = rows.map(r => `
        <tr>
            <td class="mono cell-strong" style="white-space:nowrap">${esc(r.reference_no)}</td>
            <td class="mono">${textCell(r.pod_gate_pass_no)}</td>
            <td class="mono">${textCell(r.gdn_number)}</td>
            <td>${textCell(r.customer)}</td>
            <td style="text-align:center">${esc(r.page_count)}</td>
            <td style="white-space:nowrap">${fmtDate(r.created_at)}</td>
            <td><span class="drv-status ${esc(r.status)}">${DRV_STATUS_LABEL[r.status] || esc(r.status)}</span></td>
            <td><div class="dl-actions"><button class="dl-btn view" onclick="openDriverPodModal(${jsArg(r.id)})">👁 ${r.status === 'PENDING' && isAdmin() ? 'Review' : 'View'}</button></div></td>
        </tr>`).join('');
}

function _drvWarehouseOptions(selected) {
    return warehouseOptionsHtml(selected || 'General').replace(/<option value="ALL">[^<]*<\/option>/, '');
}

let _drvOcrTimer = null;
async function openDriverPodModal(id) {
    let s = _drvRows[id];
    try { s = await api(`/driver-pods/${enc(id)}`) || s; } catch (e) { if (!s) { toast(`Could not open driver POD: ${e.message}`, 'err'); return; } }
    modalCtx = { key: null, doc: null, files: [], driverPod: s };
    const canReview = isAdmin() && s.status !== 'APPROVED';
    document.getElementById('doc-modal-title').innerHTML =
        `🚚 ${esc(s.reference_no)} <span class="drv-status ${esc(s.status)}">${DRV_STATUS_LABEL[s.status] || esc(s.status)}</span>`;

    const driverInfo = `
        <span>Submitted: <b>${fmtDate(s.created_at)}</b></span>
        ${s.reviewed_at ? `<span>${s.status === 'DECLINED' ? 'Declined' : 'Approved'} by: <b>${textCell(s.reviewed_by)}</b> · ${fmtDate(s.reviewed_at)}</span>` : ''}
        ${s.decline_reason ? `<span class="det-warn">Decline reason: ${esc(s.decline_reason)}</span>` : ''}`;
    let fields;
    if (canReview) {
        fields = `
        <div class="drv-review">
            <div><label for="drv-f-gdn">GDN Number</label><input class="input mono" id="drv-f-gdn" value="${esc(s.gdn_number || '')}"></div>
            <div><label for="drv-f-gp">Gate Pass No</label><input class="input mono" id="drv-f-gp" value="${esc(s.pod_gate_pass_no || '')}"></div>
            <div><label for="drv-f-date">Date</label><input class="input" type="date" id="drv-f-date" value="${esc(s.pod_date || '')}"></div>
            <div><label for="drv-f-customer">Customer</label><input class="input" id="drv-f-customer" value="${esc(s.customer || '')}"></div>
            <div><label for="drv-f-wh">Warehouse</label><select class="select" id="drv-f-wh">${_drvWarehouseOptions(s.warehouse)}</select></div>
        </div>
        <div class="drv-review-note" id="drv-ocr-note">${s.ocr_status === 'PENDING' ? '⏳ Reading the document (OCR)… empty fields fill in automatically.'
            : 'Check the fields against the document, correct them if needed, then Approve or Decline.'}</div>`;
    } else {
        fields = `
        <span>GDN Number: <b class="mono">${textCell(s.gdn_number)}</b></span>
        <span>Gate Pass No: <b class="mono">${textCell(s.pod_gate_pass_no)}</b></span>
        <span>Date: <b>${fmtDocDate(s.pod_date)}</b></span>
        <span>Customer: <b>${textCell(s.customer)}</b></span>
        ${s.warehouse ? `<span>Warehouse: ${whTag(s.warehouse)}</span>` : ''}`;
    }
    document.getElementById('doc-modal-details').innerHTML = driverInfo + fields;

    ['doc-modal-excel', 'doc-modal-zip', 'doc-modal-deeplink'].forEach(x => document.getElementById(x).classList.add('hidden'));
    const ex = document.getElementById('doc-modal-explorer');
    ex.classList.toggle('hidden', s.status !== 'APPROVED' || !s.pod_id);
    ex.textContent = '📦 Open in POD Documents';
    ex.onclick = () => { closeDocModal(); switchView('pods'); };

    const adm = document.getElementById('doc-modal-admin');
    adm.classList.toggle('hidden', !canReview);
    adm.innerHTML = canReview ? `
        <button class="btn btn-primary btn-sm" onclick="approveDriverPod(${jsArg(s.id)})">✅ Approve</button>
        ${s.status === 'PENDING' ? `<button class="btn btn-danger-ghost btn-sm" onclick="declineDriverPod(${jsArg(s.id)})">❌ Decline</button>` : ''}` : '';

    document.getElementById('doc-modal-files').innerHTML = `
        <button class="modal-file active">
            <span class="doc-ico main"></span>
            <span><b>🚚 ${esc(s.reference_no)}.pdf</b><span>${esc(s.page_count)} page(s) · ${esc(s.file_count)} file(s) from driver</span></span>
        </button>
        ${(s.files || []).map(f => `<div class="modal-file" style="cursor:default"><span class="doc-ico"></span><span><b>${esc(f)}</b><span>Original file</span></span></div>`).join('')}`;
    const dl = document.getElementById('doc-modal-download');
    dl.classList.remove('hidden'); dl.href = driverPodPdfUrl(s.id, true); dl.setAttribute('download', `${s.reference_no}.pdf`);
    dl.textContent = `📥 Download ${s.reference_no}.pdf`;
    setPdfFrameSrc(document.getElementById('doc-modal-iframe'), driverPodPdfUrl(s.id));
    document.getElementById('doc-modal').classList.add('open');

    clearTimeout(_drvOcrTimer);
    if (canReview && s.ocr_status === 'PENDING') pollDriverPodOcr(s.id, 0);
}

// While OCR runs in the background, fill the empty review fields when it finishes
async function pollDriverPodOcr(id, n) {
    _drvOcrTimer = setTimeout(async () => {
        if (!modalCtx || !modalCtx.driverPod || modalCtx.driverPod.id !== id) return;
        let s;
        try { s = await api(`/driver-pods/${enc(id)}`); } catch (e) { return; }
        if (!s || !modalCtx || !modalCtx.driverPod || modalCtx.driverPod.id !== id) return;
        if (s.ocr_status === 'PENDING') { if (n < 20) pollDriverPodOcr(id, n + 1); return; }
        const fill = (elId, v) => { const el = document.getElementById(elId); if (el && !el.value && v) el.value = v; };
        fill('drv-f-gdn', s.gdn_number); fill('drv-f-gp', s.pod_gate_pass_no); fill('drv-f-date', s.pod_date); fill('drv-f-customer', s.customer);
        const note = document.getElementById('drv-ocr-note');
        if (note) note.textContent = s.ocr_status === 'DONE'
            ? 'Fields read from the document. Check them, correct if needed, then Approve or Decline.'
            : 'The document could not be read automatically. Please type the fields, then Approve or Decline.';
    }, 3000);
}

async function approveDriverPod(id) {
    const val = elId => (document.getElementById(elId) || {}).value || '';
    const body = { gdn_number: val('drv-f-gdn').trim(), gate_pass_no: val('drv-f-gp').trim(), pod_date: val('drv-f-date'),
                   customer: val('drv-f-customer').trim(), warehouse: val('drv-f-wh') };
    if (!body.gate_pass_no && !body.gdn_number) { toast('Enter at least the Gate Pass No or the GDN Number before approving.', 'warn'); return; }
    if (!confirm(`Approve this driver POD?\n\nIt will be saved in the main POD folder${body.gate_pass_no ? ` and linked to gate pass ${body.gate_pass_no} (if that gate pass exists)` : ''}.`)) return;
    try {
        await api(`/driver-pods/${enc(id)}/approve`, {}, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        toast('Driver POD approved and saved to POD Documents.', 'ok');
        closeDocModal(); loadDriverPods(); refreshNavCounts();
    } catch (e) { toast(`Could not approve: ${e.message}`, 'err'); }
}

async function declineDriverPod(id) {
    const reason = prompt('Reason for declining this driver POD (e.g. "Photo not clear", "Wrong document"):');
    if (reason === null) return;
    if (reason.trim().length < 3) { toast('Please enter a reason for declining.', 'warn'); return; }
    try {
        await api(`/driver-pods/${enc(id)}/decline`, {}, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reason: reason.trim() }) });
        toast('Driver POD declined. It is kept in the Declined section only.', 'ok');
        closeDocModal(); loadDriverPods(); refreshNavCounts();
    } catch (e) { toast(`Could not decline: ${e.message}`, 'err'); }
}

/* ---- driver link + QR (admin only) ---- */
let _drvLink = null;
function _showDriverLink(d) {
    _drvLink = `${location.origin}${d.path}`;
    document.getElementById('drv-link-card').classList.remove('hidden');
    document.getElementById('drv-link-url').value = _drvLink;
    document.getElementById('drv-link-open').href = _drvLink;
    document.getElementById('drv-link-regen').classList.toggle('hidden', !!d.from_env);
    document.getElementById('drv-link-note').textContent = d.from_env
        ? 'The link key is set by the DRIVER_LINK_KEY server setting.'
        : 'If the link is shared with the wrong people, press "New link". The old link stops working at once.';
    const qr = document.getElementById('drv-qr');
    qr.innerHTML = '';
    if (window.QRCode) new QRCode(qr, { text: _drvLink, width: 256, height: 256, correctLevel: QRCode.CorrectLevel.M });
    else qr.innerHTML = '<span class="muted" style="font-size:.75rem">QR unavailable offline</span>';
}
async function loadDriverLink() {
    if (_drvLink) return;
    try { const d = await api('/driver-pods/link'); if (d) _showDriverLink(d); } catch (e) { /* not admin / offline */ }
}
async function copyDriverLink() {
    if (!_drvLink) return;
    try { await navigator.clipboard.writeText(_drvLink); toast('Driver link copied.', 'ok'); }
    catch (e) { const i = document.getElementById('drv-link-url'); i.select(); document.execCommand('copy'); toast('Driver link copied.', 'ok'); }
}
async function regenerateDriverLink() {
    if (!confirm('Create a new driver link?\n\nThe current link and QR code stop working immediately. Drivers will need the new link.')) return;
    try {
        const d = await api('/driver-pods/link/regenerate', {}, { method: 'POST' });
        if (d) { _drvLink = null; _showDriverLink(d); toast('New driver link created.', 'ok'); }
    } catch (e) { toast(`Could not create a new link: ${e.message}`, 'err'); }
}
function printDriverQr() {
    const c = document.querySelector('#drv-qr canvas');
    const img = c ? c.toDataURL('image/png') : (document.querySelector('#drv-qr img') || {}).src;
    if (!img) { toast('QR code not available.', 'warn'); return; }
    const w = window.open('', '_blank');
    if (!w) { toast('Allow pop-ups to print the QR code.', 'warn'); return; }
    w.document.write(`<!DOCTYPE html><html><head><title>Driver POD Upload QR</title>
        <style>body{font-family:system-ui,sans-serif;text-align:center;padding:40px}img{width:320px;height:320px}h1{margin:0 0 6px}p{color:#475569}</style></head>
        <body><h1>EFL Global: Driver POD Upload</h1><p>Scan with your phone camera to send POD documents</p>
        <img src="${img}" alt="QR code"><p style="font-size:12px;word-break:break-all">${esc(_drvLink)}</p>
        <script>window.onload=function(){window.print();}<\/script></body></html>`);
    w.document.close();
}

/* ===================================================================== AI REPORTS & CHAT */
async function generateAIReport() {
    const input = document.getElementById('ai-report-input');
    const chat = document.getElementById('ai-report-chat');
    const msg = input.value.trim();
    if (!msg) return;
    chat.insertAdjacentHTML('beforeend', `<div class="ai-msg user"><div class="ai-bubble">${esc(msg)}</div></div>`);
    input.value = '';
    const loadingId = 'loading-' + Date.now();
    chat.insertAdjacentHTML('beforeend', `<div class="ai-msg" id="${loadingId}"><div class="ai-ava">🤖</div><div class="ai-bubble muted">✨ Analyzing data and generating your report...</div></div>`);
    chat.scrollTop = chat.scrollHeight;
    try {
        const res = await fetch(`${API_BASE}/report`, {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${getAuthToken()}` },
            body: JSON.stringify({ prompt: msg }),
        });
        const data = await res.json();
        document.getElementById(loadingId)?.remove();
        let html = 'Error generating report';
        if (data.response) { window.lastGeneratedReport = data.response; html = window.marked ? marked.parse(esc(data.response).replace(/&gt;/g, '>')) : esc(data.response); }
        chat.insertAdjacentHTML('beforeend', `<div class="ai-msg"><div class="ai-ava">🤖</div><div class="ai-bubble" style="width:100%"><div class="markdown-report">${html}</div></div></div>`);
    } catch (e) {
        document.getElementById(loadingId)?.remove();
        chat.insertAdjacentHTML('beforeend', `<div class="ai-msg"><div class="ai-ava">⚠️</div><div class="ai-bubble" style="color:var(--rose)">Sorry, an error occurred while communicating with the AI.</div></div>`);
    }
    chat.scrollTop = chat.scrollHeight;
}

/* Chat bot -> Folder Explorer: open the located Gate Pass folder with its main PDF */
async function openFolderFromChat(act) {
    // Match the explorer scope to the folder so it is highlighted in "Folders in Scope"
    const whSel = document.getElementById('explorer-warehouse-filter');
    whSel.value = whByName(act.warehouse) ? act.warehouse : (act.warehouse === 'General' ? 'General' : 'ALL');
    const moSel = document.getElementById('explorer-month-filter');
    moSel.value = act.month && [...moSel.options].some(o => o.value === act.month) ? act.month : 'ALL';
    explorerState.page = 0;
    explorerState.viewer.fit = true;
    document.getElementById('explorer-gp-input').value = act.gate_pass;
    switchView('explorer', { updateHash: false });
    // Minimise the chat so the main PDF is visible (history is kept — reopen with 🤖)
    setTimeout(() => {
        const w = document.getElementById('chatWidget');
        if (w.classList.contains('open')) { w.classList.remove('open'); toast(`Opened folder ${gpLabel(act.gate_pass)} — chat minimised (click 🤖 to continue).`, 'ok'); }
    }, window.innerWidth < 1024 ? 0 : 2500);
    await locateFolder(act.gate_pass);          // renders folder + previews the main PDF
    const card = document.getElementById('explorer-folder-card');
    if (card) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
    card?.classList.add('flash');
    setTimeout(() => card?.classList.remove('flash'), 1600);
}

function toggleChat() { document.getElementById('chatWidget').classList.toggle('open'); }
async function sendChatMessage() {
    const input = document.getElementById('chatInput');
    const msg = input.value.trim();
    if (!msg) return;
    const box = document.getElementById('chatMessages');
    box.insertAdjacentHTML('beforeend', `<div class="message user">${esc(msg)}</div>`);
    input.value = '';
    box.scrollTop = box.scrollHeight;
    try {
        const res = await fetch(`${API_BASE}/chat`, {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${getAuthToken()}` },
            body: JSON.stringify({ message: msg, report_context: window.lastGeneratedReport || null }),
        });
        const data = await res.json();
        box.insertAdjacentHTML('beforeend', `<div class="message bot">${esc(data.response || 'Error getting response')}</div>`);
        const act = data.action;
        if (act && act.type === 'open_folder') {
            const id = 'chat-act-' + Date.now();
            box.insertAdjacentHTML('beforeend', `<div class="message bot chat-actions" id="${id}">
                <button class="btn btn-primary btn-sm" data-act="open">📂 Open folder</button>
                ${act.main_pdf ? `<a class="btn btn-ghost btn-sm" href="${fileUrl(act.folder_key, act.main_pdf)}" target="_blank" rel="noopener">📄 Main PDF in new tab</a>` : ''}
                <a class="btn btn-ghost btn-sm" href="${deepLink(act.gate_pass)}" target="_blank" rel="noopener">🔗 Deep-link</a>
            </div>`);
            document.querySelector(`#${id} [data-act="open"]`).onclick = () => openFolderFromChat(act);
            openFolderFromChat(act);   // open it straight away
        }
    } catch (e) {
        box.insertAdjacentHTML('beforeend', `<div class="message bot">Sorry, an error occurred communicating with the server.</div>`);
    }
    box.scrollTop = box.scrollHeight;
}

function updateProfilePicture(input) {
    if (input.files && input.files[0]) {
        const reader = new FileReader();
        reader.onload = e => {
            document.getElementById('main-profile-img').src = e.target.result;
            document.getElementById('header-profile-img').src = e.target.result;
        };
        reader.readAsDataURL(input.files[0]);
    }
}

/* ===================================================================== realtime + init */
// Live updates come over the WebSocket. If the proxy blocks it (e.g. Apache without
// mod_proxy_wstunnel), fall back to a light refresh every 10 s and retry the socket every 60 s.
let wsLive = false;
let wsFails = 0;
function connectWebSocket() {
    let ws;
    try {
        ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${API_BASE}/ws`);
    } catch (e) { wsLive = false; return; }
    ws.onopen = () => { wsLive = true; wsFails = 0; };
    ws.onmessage = ev => {
        try { if (JSON.parse(ev.data).type === 'DOCUMENT_PROCESSED') { refreshActiveView(true); refreshNavCounts(); } } catch (e) { /* ignore */ }
    };
    ws.onclose = () => {
        wsLive = false;
        wsFails++;
        setTimeout(connectWebSocket, wsFails >= 3 ? 60000 : 5000);
    };
}

function fallbackRefresh() {
    if (wsLive || document.hidden) return;
    refreshActiveView(true);
    refreshNavCounts();
}

function syncUserProfileUI() {
    const user = getAuthUser();
    if (!user) return;

    // Topbar elements
    const headerName = document.getElementById('header-user-name');
    const headerRole = document.getElementById('header-user-role');
    const headerAvatar = document.getElementById('header-user-avatar');
    if (headerName) headerName.textContent = user.full_name || user.email;
    if (headerRole) headerRole.textContent = `${(user.role || 'USER').toUpperCase()} · Facility: ${user.warehouse || 'ALL'}`;
    if (headerAvatar) {
        const initials = (user.full_name || user.email || 'EU')
            .split(' ')
            .filter(Boolean)
            .map(p => p[0])
            .slice(0, 2)
            .join('')
            .toUpperCase();
        headerAvatar.textContent = initials || 'EU';
    }

    // Profile View elements
    const profileName = document.getElementById('profile-name-display');
    const profileRole = document.getElementById('profile-role-display');
    const profileInitials = document.getElementById('profile-avatar-initials');
    const inputName = document.getElementById('profile-input-name');
    const inputEmail = document.getElementById('profile-input-email');
    const inputRole = document.getElementById('profile-input-role');
    const inputWh = document.getElementById('profile-input-wh');

    if (profileName) profileName.textContent = user.full_name || 'Administrator';
    if (profileRole) profileRole.textContent = `${(user.role || 'Operator').toUpperCase()} · Facility: ${user.warehouse || 'ALL'}`;
    if (profileInitials) {
        profileInitials.textContent = (user.full_name || user.email || 'EU').split(' ').filter(Boolean).map(p => p[0]).slice(0, 2).join('').toUpperCase() || 'AD';
    }
    if (inputName) inputName.value = user.full_name || '';
    if (inputEmail) inputEmail.value = user.email || '';
    if (inputRole) inputRole.value = user.role || '';
    if (inputWh) inputWh.value = user.warehouse || 'ALL';
}

function startHeroCarousel() {
    let i = 0;
    setInterval(() => {
        const imgs = document.querySelectorAll('.hero-img');
        if (!imgs.length) return;
        imgs[i].classList.remove('on'); i = (i + 1) % imgs.length; imgs[i].classList.add('on');
    }, 5000);
}

function tickClock() {
    document.getElementById('sidebar-clock').textContent =
        new Date().toLocaleTimeString('en-GB', { timeZone: TZ, hour: '2-digit', minute: '2-digit' }) + ' LKT';
}

async function init() {
    syncUserProfileUI();
    try {
        const reg = await api('/warehouses');
        if (reg && reg.warehouses && reg.warehouses.length) WAREHOUSES = reg.warehouses;
        if (reg && reg.current_month) CURRENT_MONTH = reg.current_month;
    } catch (e) { /* use built-in registry */ }
    renderNav();
    renderWarehouseViews();
    populateSelects();
    window.addEventListener('hashchange', routeFromHash);
    routeFromHash();
    refreshNavCounts();
    connectWebSocket();
    startHeroCarousel();
    tickClock(); setInterval(tickClock, 30000);
    setInterval(autoPollIngestion, 30000);   // auto-scan + refresh every 30 s
    setInterval(fallbackRefresh, 10000);     // refresh every 10 s while the WebSocket is down
}

init();
