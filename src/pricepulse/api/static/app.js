// Loaded with `defer` after htmx; Chart.js (product page only) is also deferred and earlier.
// No inline handlers anywhere: the CSP has no 'unsafe-inline'.

const root = document.documentElement;
const storage = { get: k => { try { return localStorage.getItem(k); } catch { return null; } },
                  set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
                  remove: k => { try { localStorage.removeItem(k); } catch { /* private mode */ } } };
const cssVar = name => getComputedStyle(root).getPropertyValue(name).trim();

// Listeners sit on `document` and look elements up when they run: an htmx history restore
// (Back to an earlier filter state) replaces the page's elements, and anything bound to the
// old ones would go dead.

// Theme: theme.js put the stored choice on <html> before the first paint; this is the switch.
// `pp:theme` tells the price chart to redraw in the new colours.
function applyTheme(theme) {
  root.dataset.theme = theme;
  document.getElementById('theme-toggle')?.setAttribute('aria-pressed', String(theme === 'dark'));
  document.querySelector('meta[name=theme-color]')?.setAttribute('content', cssVar('--bg'));
}
applyTheme(root.dataset.theme === 'dark' ? 'dark' : 'light');
document.addEventListener('click', e => {
  if (!e.target.closest('#theme-toggle')) return;
  const theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
  storage.set('pp.theme', theme);
  applyTheme(theme);
  document.dispatchEvent(new Event('pp:theme'));
});

// <time data-rel> carries a UTC date as its text (what a visitor without scripts reads);
// with scripts it says how long ago that was, and the exact local time on hover.
function relativeTimes() {
  const now = Date.now();
  for (const el of document.querySelectorAll('time[data-rel]')) {
    const then = new Date(el.dateTime);
    if (Number.isNaN(then.getTime())) continue;
    const min = Math.max(0, Math.floor((now - then) / 60000));
    el.textContent = min < 60 ? `${min} min ago`
      : min < 24 * 60 ? `${Math.floor(min / 60)} h ago`
      : min < 48 * 60 ? 'yesterday'
      : min < 14 * 24 * 60 ? `${Math.floor(min / (24 * 60))} days ago`
      : then.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
    el.title = then.toLocaleString();
  }
}
relativeTimes();
document.addEventListener('htmx:afterSettle', relativeTimes);

// Thumbnail size (S/M/L) lives in localStorage and is applied as <html data-thumbs>; the CSS
// picks the size from that attribute.
const THUMBS_KEY = 'pp.thumbs';
const THUMBS = ['s', 'm', 'l'];

function applyThumbs(size) {
  root.dataset.thumbs = size;
  for (const b of document.querySelectorAll('button[data-thumbs]')) b.setAttribute('aria-pressed', String(b.dataset.thumbs === size));
}
applyThumbs(THUMBS.includes(storage.get(THUMBS_KEY)) ? storage.get(THUMBS_KEY) : 'm');

document.addEventListener('click', e => {
  const b = e.target.closest('button[data-thumbs]');
  if (!b) return;
  storage.set(THUMBS_KEY, b.dataset.thumbs);
  applyThumbs(b.dataset.thumbs);
});

// ---- retailer page: the toolbar (#filters) ----
const filtersForm = () => document.getElementById('filters');
const URL_DEFAULTS = { min_discount: '0', dropped_within: '14' };  // left out of the URL
const TOOLBAR_DEFAULTS = { sort: 'discount', ...URL_DEFAULTS };

// Copy the URL into the toolbar's controls: all of them, or the one named.
function syncToolbar(name) {
  const form = filtersForm();
  if (!form) return;

  const params = new URLSearchParams(location.search);
  const controls = name ? [form.elements.namedItem(name)] : form.elements;
  for (const control of controls) {
    if (!control?.name) continue;
    if (control.type === 'checkbox') control.checked = params.getAll(control.name).includes(control.value);
    else control.value = params.get(control.name) ?? TOOLBAR_DEFAULTS[control.name] ?? '';
  }
}

// Two filters are a visitor's own and are remembered per retailer on this device: "My sizes"
// and "In stock at" (pp.sizes.<retailer> and pp.stock.<retailer>, JSON arrays of the ticked
// values). PICKS maps each one's form field to its storage name.
const PICKS = { size: 'sizes', stock: 'stock' };
const pickKey = (name, retailer) => `pp.${PICKS[name]}.${retailer}`;
function storedPicks(name, retailer) {
  try {
    const values = JSON.parse(storage.get(pickKey(name, retailer)) ?? '[]');
    return Array.isArray(values) ? values.filter(v => typeof v === 'string' && v) : [];
  } catch { return []; }
}
function storePicks(name, retailer, values) {
  if (values.length) storage.set(pickKey(name, retailer), JSON.stringify(values));
  else storage.remove(pickKey(name, retailer));
}
const pickBoxes = (form, name) => [...form.querySelectorAll(`input[name=${name}]`)];

// Links to a retailer (tabs, home cards) carry that retailer's remembered picks, unless the
// page already put that filter on them. `data-picked` lists what an earlier pass added.
function decorateRetailerLinks() {
  for (const a of document.querySelectorAll('a[data-retailer]')) {
    const url = new URL(a.href);
    const added = new Set((a.dataset.picked ?? '').split(' ').filter(Boolean));
    for (const name of Object.keys(PICKS)) {
      if (added.has(name)) url.searchParams.delete(name);
      else if (url.searchParams.has(name)) continue;
      const values = storedPicks(name, a.dataset.retailer);
      for (const value of values) url.searchParams.append(name, value);
      if (values.length) added.add(name); else added.delete(name);
    }
    if (added.size) a.dataset.picked = [...added].join(' '); else delete a.dataset.picked;
    a.href = url.pathname + url.search;
  }
}

// Everything derived from the toolbar's state: the counters and, per remembered filter, the
// offer to tick what is remembered (shown while none of its boxes is ticked).
function refreshToolbar() {
  decorateRetailerLinks();
  const form = filtersForm();
  if (!form) return;
  const retailer = form.elements.namedItem('source').value;

  let active = 0;
  for (const name of Object.keys(PICKS)) {
    const boxes = pickBoxes(form, name);
    const ticked = boxes.filter(b => b.checked).length;
    active += ticked;
    const count = document.getElementById(`${name}-count`);
    if (count) count.textContent = ticked || '';

    const offer = document.querySelector(`button[data-use=${name}]`);
    if (!offer) continue;
    const mine = storedPicks(name, retailer);
    const labels = ticked ? [] : boxes.filter(b => mine.includes(b.value)).map(b => b.dataset.label ?? b.value);
    offer.hidden = labels.length === 0;
    offer.textContent = labels.length ? `${offer.dataset.text}: ${labels.join(', ')}` : '';
  }
  for (const name of ['category', 'dropped_within', 'label', 'min_discount', 'min_price', 'max_price']) {
    const value = form.elements.namedItem(name)?.value ?? '';
    if (value !== '' && value !== TOOLBAR_DEFAULTS[name]) active++;
  }
  for (const name of ['flagged_only', 'on_sale_only', 'include_sold_out']) if (form.elements.namedItem(name)?.checked) active++;
  const filtersCount = document.getElementById('filters-count');
  if (filtersCount) filtersCount.textContent = active || '';
}
refreshToolbar();

document.addEventListener('change', e => {
  const form = e.target.closest?.('#filters');
  if (!form) return;
  const name = e.target.name;
  if (Object.hasOwn(PICKS, name)) storePicks(name, form.elements.namedItem('source').value, pickBoxes(form, name).filter(b => b.checked).map(b => b.value));
  refreshToolbar();
});

document.addEventListener('click', e => {
  const form = filtersForm();
  if (!form) return;
  const retailer = form.elements.namedItem('source').value;

  // "Filters (n)" opens the rest of the toolbar on a phone, "More filters" the rarely used
  // controls at any width: each flips the attribute the stylesheet keys on.
  const toggle = e.target.closest('#filters-toggle, #more-toggle');
  if (toggle) toggle.setAttribute('aria-expanded', String(form.toggleAttribute(toggle.id === 'more-toggle' ? 'data-more' : 'data-open')));

  const use = e.target.closest('button[data-use]');
  if (use) {
    const mine = storedPicks(use.dataset.use, retailer);
    for (const box of pickBoxes(form, use.dataset.use)) if (mine.includes(box.value)) box.checked = true;
    htmx.trigger(form, 'change');
  }

  // Removing a pick's chip, or clearing all filters, also changes what is remembered: what
  // the chip's link still carries.
  const chip = e.target.closest('a[data-pick-remove], a[data-clear-picks]');
  if (chip) {
    const left = new URL(chip.href).searchParams;
    const names = 'clearPicks' in chip.dataset ? Object.keys(PICKS) : [chip.dataset.pickRemove];
    for (const name of names) storePicks(name, retailer, left.getAll(name));
  }

  // A picker's panel closes on a click elsewhere, as a select would.
  for (const picker of form.querySelectorAll('details.picker[open]')) if (!picker.contains(e.target)) picker.open = false;
});
document.addEventListener('keydown', e => {
  const picker = e.key === 'Escape' && filtersForm()?.querySelector('details.picker[open]');
  if (!picker) return;
  picker.open = false;
  picker.querySelector('summary').focus();
});

// The toolbar is outside #deals-wrap, so history snapshots can restore stale form attributes.
function restored() { syncToolbar(); refreshToolbar(); applyTheme(root.dataset.theme); relativeTimes(); }
document.addEventListener('htmx:historyRestore', restored);
window.addEventListener('popstate', restored);

// A swap started outside the form (column headers, filter chips, "show all") changed the URL
// without touching the controls: mirror all of it. The form's own requests only need the sort.
document.addEventListener('htmx:afterSwap', e => {
  const form = filtersForm(), from = e.detail.requestConfig?.elt;
  if (form && from && !form.contains(from)) syncToolbar(); else syncToolbar('sort');
  refreshToolbar();
});

// The response re-renders the size options, which only differ when the category changed. When
// they are the same, keep the ones on the page: replacing them would drop a tick made while the
// request was in flight.
document.addEventListener('htmx:oobBeforeSwap', e => {
  if (e.detail.target.id !== 'size-options') return;
  const names = scope => [...scope.querySelectorAll('input[name=size]')].map(b => b.value).join('\n');
  if (names(e.detail.fragment) === names(e.detail.target)) e.detail.shouldSwap = false;
});

// Keep pushed URLs shareable: blank inputs and the defaults (0 % off, the 14-day window) are
// "unset", not parameters.
document.addEventListener('htmx:configRequest', e => {
  const p = e.detail.parameters;
  for (const [k, v] of [...p.entries()]) if (v === '' || v === URL_DEFAULTS[k]) p.delete(k);
});

// Chart.js draws on a canvas, so it gets the theme's colours as values, read when it renders.
const chartColours = () => ({ accent: cssVar('--accent'), muted: cssVar('--muted'), hairline: cssVar('--hairline'), text: cssVar('--text'), bg: cssVar('--bg') });

const page = document.getElementById('product');
if (page) {
  const id = page.dataset.productId;

  // The stores ticked under "In stock at" for this retailer lead the stock list, each behind
  // its status mark. One the retailer gave no answer for has no entry and is left out.
  const mine = document.getElementById('my-stores');
  if (mine) {
    for (const place of storedPicks('stock', page.dataset.source)) {
      const entry = document.querySelector(`#stock li[data-place="${CSS.escape(place)}"]`);
      if (!entry) continue;
      const mark = document.createElement('span'), said = document.createElement('span');
      mark.className = entry.className;
      mark.title = entry.title || entry.textContent;
      mark.textContent = entry.dataset.name;
      said.className = 'sr-only';
      said.textContent = `: ${mark.title}`;
      mark.append(said);
      mine.append(mark);
    }
    mine.hidden = mine.children.length < 2;  // only its heading: none of them was checked
  }
  let chart = null;
  function renderChart(points) {
    const c = chartColours();
    // One check has no line to draw yet: mark it with a dot.
    const dot = points.length < 2 ? 3 : 0;
    chart?.destroy();
    chart = new Chart(document.getElementById('history'), {
      type: 'line',
      data: { labels: points.map(p => p.observed_at.slice(0, 10)), datasets: [
        // Stepped: a price holds until the check that found a new one, so the line is flat
        // between observations and jumps on the day it changed.
        { label: 'Price', data: points.map(p => Number(p.price)), borderColor: c.accent, backgroundColor: c.accent, pointRadius: dot, pointHitRadius: 8, borderWidth: 2, stepped: true },
        { label: 'List price', data: points.map(p => p.list_price === null ? null : Number(p.list_price)), borderColor: c.muted, backgroundColor: c.muted, pointRadius: dot, borderWidth: 1.5, borderDash: [4, 4], spanGaps: true, stepped: true },
      ]},
      options: {
        maintainAspectRatio: false,
        color: c.text,
        scales: {
          x: { grid: { color: c.hairline }, ticks: { color: c.text, maxTicksLimit: 8, maxRotation: 0 }, border: { color: c.hairline } },
          // toFixed: the scale's own steps are binary fractions ($2.8000000000000003).
          y: { grid: { color: c.hairline }, ticks: { color: c.text, callback: v => '$' + v.toFixed(2) }, border: { color: c.hairline } },
        },
        plugins: {
          legend: { position: 'bottom', labels: { color: c.text, boxWidth: 12, boxHeight: 2 } },
          tooltip: { backgroundColor: c.bg, titleColor: c.text, bodyColor: c.text, borderColor: c.hairline, borderWidth: 1 },
        },
      },
    });
  }
  fetch(`/v1/products/${id}/history?days=180`).then(r => r.json()).then(points => {
    renderChart(points);
    document.addEventListener('pp:theme', () => renderChart(points));
  });

  // Colour swatches: the server renders every colour (data-image, data-sizes = in-stock size
  // names when per-SKU stock was fetched) and every size; selecting a colour swaps the hero and
  // re-marks the size chips, all in-page.
  const swatches = [...document.querySelectorAll('#swatches .swatch')];
  if (swatches.length) {
    const hero = document.getElementById('hero');
    const name = document.getElementById('colour-name');
    const buy = document.getElementById('buy-colour');
    const chips = [...document.querySelectorAll('#sizes .chip')];
    const anyColour = chips.map(c => !c.classList.contains('out'));  // server-rendered `in_stock`
    const stockAt = document.querySelector('#sizes-note time');
    if (stockAt) stockAt.textContent = new Date(stockAt.dateTime).toLocaleDateString();
    const sizesOf = b => 'sizes' in b.dataset ? JSON.parse(b.dataset.sizes) : null;
    const buyUrl = new URL(buy.href);

    function select(b) {
      for (const s of swatches) s.setAttribute('aria-pressed', String(s === b));
      if (hero && b.dataset.image) hero.src = b.dataset.image;
      buyUrl.searchParams.set('colorDisplayCode', b.dataset.colour);
      buy.href = buyUrl.href;
      const sizes = sizesOf(b);  // null: no per-colour stock, fall back to the product-wide list
      let n = 0;
      chips.forEach((c, i) => {
        const inStock = sizes ? sizes.includes(c.dataset.size) : anyColour[i];
        c.classList.toggle('out', !inStock);
        if (inStock) { n++; c.removeAttribute('aria-disabled'); c.removeAttribute('title'); }
        else { c.setAttribute('aria-disabled', 'true'); c.title = 'Sold out'; }
      });
      // Only per-SKU stock can say a colour is sold out; without it the link stays live.
      const soldOut = sizes !== null && chips.length > 0 && n === 0;
      buy.classList.toggle('out', soldOut);
      if (soldOut) buy.setAttribute('aria-disabled', 'true'); else buy.removeAttribute('aria-disabled');
      const stock = soldOut ? 'sold out' : `${n} of ${chips.length} sizes`;
      name.textContent = chips.length ? `${b.title} · ${stock}` : b.title;
    }
    document.getElementById('swatches').addEventListener('click', e => {
      const b = e.target.closest('.swatch');
      if (b) select(b);
    });
    select(swatches.find(b => (sizesOf(b) || []).length) || swatches[0]);
  }
}
