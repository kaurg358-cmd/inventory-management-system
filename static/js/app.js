(function () {
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const CSRF_TOKEN = csrfMeta ? csrfMeta.getAttribute('content') : '';

  function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtCurrency(num) {
    const val = Number(num || 0);
    return new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(val);
  }

  function fmtNumber(num) {
    return new Intl.NumberFormat('en-GB').format(Number(num || 0));
  }

  function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    if (!container) return;
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 4000);
  }

  async function apiFetch(url, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    const headers = Object.assign({}, options.headers || {});
    if (options.body && typeof options.body !== 'string') {
      headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(options.body);
    }
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      headers['X-CSRF-Token'] = CSRF_TOKEN;
    }
    const resp = await fetch(url, Object.assign({}, options, { method, headers }));
    if (resp.status === 401) {
      window.location.href = '/login';
      throw new Error('Authentication required');
    }
    const contentType = resp.headers.get('Content-Type') || '';
    const data = contentType.includes('application/json') ? await resp.json() : await resp.text();
    if (!resp.ok) {
      const msg = (data && data.error) || `Request failed (${resp.status})`;
      throw new Error(msg);
    }
    return data;
  }

  function statusBadge(status) {
    const s = String(status || '').toLowerCase();
    if (['healthy', 'completed', 'active', 'sufficient', 'resolved', 'stock_in', 'purchase_receipt'].includes(s)) {
      return `<span class="badge badge-success">${escapeHtml(status)}</span>`;
    }
    if (['low stock', 'high', 'partially received', 'pending', 'reorder now', 'top-up recommended', 'adjustment'].includes(s)) {
      return `<span class="badge badge-warning">${escapeHtml(status)}</span>`;
    }
    if (['out of stock', 'critical', 'cancelled', 'inactive', 'stock_out'].includes(s)) {
      return `<span class="badge badge-danger">${escapeHtml(status)}</span>`;
    }
    if (['reorder required', 'approved', 'medium', 'covered by open po', 'recommended', 'po created'].includes(s)) {
      return `<span class="badge badge-info">${escapeHtml(status)}</span>`;
    }
    return `<span class="badge badge-neutral">${escapeHtml(status)}</span>`;
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.add('open');
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove('open');
  }

  async function confirmAction(message) {
    return window.confirm(message);
  }

  function initSidebar() {
    const toggle = document.getElementById('menu-toggle');
    const sidebar = document.getElementById('sidebar');
    const overlay = document.getElementById('sidebar-overlay');
    if (!toggle || !sidebar || !overlay) return;

    const close = () => {
      sidebar.classList.remove('open');
      overlay.classList.remove('open');
    };
    toggle.addEventListener('click', () => {
      sidebar.classList.toggle('open');
      overlay.classList.toggle('open');
    });
    overlay.addEventListener('click', close);
  }

  document.addEventListener('DOMContentLoaded', initSidebar);

  window.IMS = {
    CSRF_TOKEN,
    escapeHtml,
    fmtCurrency,
    fmtNumber,
    showToast,
    apiFetch,
    statusBadge,
    openModal,
    closeModal,
    confirmAction,
  };
})();
