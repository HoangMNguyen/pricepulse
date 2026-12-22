# Dashboard UI

Server-rendered (Jinja2 + htmx 2 + Pico CSS 2). No inline CSS/JS: everything lives in
`static/app.css`, `static/app.js` and `static/theme.js`; the CSP has no `'unsafe-inline'`.

## Pages

Every page shares one shell: a sticky top bar (brand, "API docs", "Source", the theme switch)
and a footer. Dates are rendered in UTC inside `<time data-rel>` and rewritten in the browser
("12 min ago", "3 h ago", "yesterday", "5 days ago", then a local date) with the full local time
as the tooltip; the UTC text is what a visitor without scripts reads.

**Home `/`** — top to bottom: `<h1>PricePulse</h1>` with a one-line tagline; a search form
(`#site-search`, a plain GET of `/?q=`); one section per retailer, "<name> · dropped in the last
14 days", holding up to six cards (image, name, subtitle, price, % off, drop line) and a
"See all N →" link to the retailer page, or "Nothing dropped in the last 14 days."; then
"Browse a retailer" with one card per retailer from `stats` (adapter `name`, product count,
on-sale count, when it was last checked, last run status when it is not `succeeded`). Canonical
is `{base}/`.

**Search `/?q=<text>`** (no `source`) — the same form, then one section per retailer,
"<name> · N matches", with the first ten matches among all of that retailer's deals in its
table layout (headers are not sortable here) and "See all N in <name> →", which opens the
retailer page with the query and `dropped_within=all`. "No matches." when there are none. The
page is `noindex`.

**Retailer page `/?source=<code>`** — opens on products whose price dropped in the last 14 days
(see [pricing semantics](architecture.md#pricing-semantics)). Top to bottom:

1. Page head: `<h1>Current deals</h1>` and the retailer switcher (`role="tablist"`, pills with a
   brand dot; the current one has `aria-selected="true"`). Switching drops `category`, `size`,
   `stock` and `cursor` and keeps the other filters.
2. Toolbar (`<form id="filters">`, one row on desktop): search (300 ms debounce), category (this
   retailer's categories only), "Dropped within" (7, 14 or 30 days, or any time), "My sizes"
   and "In stock at" where the retailer has them, sort, and a "More filters" button that
   reveals label, min % off, min $, max $ and the "Retailer sale", "On sale" and "Include sold
   out" chips. "My sizes" appears only when the
   retailer has in-stock sizes: a `<details>` panel of checkboxes with product counts, grouped
   as Clothing, Waist, Shoes & socks, Kids, Baby, Bras, One size, Other
   (`domain/sizes.py`), limited to the selected category; a product matches when any ticked size
   is in stock. "In stock at" appears only when the retailer's last run recorded stock per
   store (IKEA with stores configured): the same kind of panel, one checkbox per store with
   the number of products in stock there, the stores under their state (`domain/places.py`).
   It hangs from the toolbar's right edge, scrolls, and on a phone opens inside the filters.
   A product matches when it is in stock at any ticked store. Delivery is not among them: it
   is not stock at a place.
   Every change re-renders `#deals-wrap` via htmx (`hx-select`, `hx-push-url`) so every view is a
   shareable URL; without JS the form submits as a normal GET. A hidden `source` input pins the
   filters to the current retailer. Defaults stay out of the URL: the 14-day window, 0 % off and
   blank inputs are omitted, `dropped_within=all` means no window, and sizes and stores repeat
   as `size=` and `stock=` (a store code).
3. Active filters (`#active-filters`): one removable chip per filter, the default window
   included ("Dropped: last 14 days ×"), and "Clear all" once anything else is set.
4. Results head: the summary line (`#summary`, `aria-live="polite"`: products, on sale, last
   checked, showing X of Y dropped in the last N days, how many match in all deals with a
   "show all" link, current sort label) and the image-size control.
5. Results table. Layout follows the adapter: `list_price` (IKEA: Now / Was / Off / Save /
   Dropped / Until) or `history` (UNIQLO: Now / Usual / 90-day low / Off / Save / Dropped). The
   name cell carries the subtitle, category, a colours and sizes line, badges (new, ends in
   N days, availability labels, retailer tag) and a line of marks. "Delivery" behind a green
   dot says the retailer sells the product online; it is shown for a retailer that says which
   products it does not (IKEA, whose others carry the "in-store only" label), and its tooltip
   says delivery depends on the address, which nothing here knows. Then each store ticked
   under "In stock at": its short name behind a green dot (in stock), an amber diamond
   (running low, order at the store) or a hollow dot with the name struck (out of stock, not
   sold there). The retailer's own sentence is the tooltip and the status is repeated for
   screen readers. After the marks,
   "in stock at N of M stores" counts every store checked and links to the product's stock
   list. A row never lists every store: with all of IKEA's that would be 62 marks.
   "Dropped" says what happened to the price and when:
   "↓ from $X", "↑ from $X", "same price since …" or "same price for 90+ days", plus a
   "repeat offer" badge when the same price was seen in the 45 days before the drop. A product
   first seen below the retailer's list price, or back below it after a week or more away, has
   no higher price of ours to name: its row says "↓ from" that list price, then "new offer" or
   "back on offer". Sortable headers are plain links to `/?…&sort=<key>` with htmx
   attributes, so they work with or without JS and after any swap; "Now" toggles
   `price_asc`/`price_desc`, "Dropped" sorts by most recent drop, the active column shows ▲/▼ and
   `aria-sort`. The toolbar is re-synced from the URL after each swap. "Load more" appends the
   next keyset page (`/partials/deals?cursor=…`). With nothing in the window the table offers a
   link to all deals.

At 720px and below the toolbar shows search and sort with a "Filters (n)" button for the
rest, and each row becomes a block: thumbnail, name lines, then now / was / % off and the drop
line. Save, 90-day low and Until are hidden there.

Ticked sizes and stores are remembered per retailer in `localStorage` (`pp.sizes.<code>`,
`pp.stock.<code>`). Links to a retailer (`a[data-retailer]`: tabs, home cards, "See all") get
them appended, and a "Use my sizes: …" or "Use my stores: …" button offers them when none is
selected.

**Product page `/products/{id}`** — retailer chip, "no longer listed" badge when not current,
name, subtitle, category, retailer link; hero image (fixed 360px box, contained) beside price,
discount and a facts line (`#price-facts`): the same drop text as the table, "lowest in 90 days"
when it is, and what the percentage is measured against (the retailer's list price or the usual
price). Below it: list price, offer end, retailer tag, usual price and range over 90 days, how
many checks are on record and when the last one was, then "Delivery" for a retailer that says
which products it sells online (`#delivery`: "Available", with a sentence that the retailer
sells it online and that delivery to an address is the retailer's to say, or "Not available",
sold in stores only) and "Stock" when it is known (`#stock`): "In stock at N of M stores", the
stores that have it by state with the same marks as the table, the other stores folded into
"N other stores" with the retailer's sentence each, and a line saying a store that is not
listed was not checked. `app.js` adds a "Your stores" line above the count for the stores
remembered from "In stock at" (`#my-stores`; the page itself is the same for everyone and
stays cacheable). On a phone the block takes the full width under its label. Variants
(UNIQLO): colour swatches are `<button class="swatch">` in a `role="group"`; clicking one
(in-page, no navigation) sets
`aria-pressed`, swaps the hero to that colour's image, writes "GRAY · 3 of 7 sizes" to
`#colour-name` (`aria-live`) and re-marks the `#sizes` chips — every size is listed, sold-out
ones are `.chip.out` (dimmed, struck, `aria-disabled`, title "Sold out"). "Buy this colour ↗"
points at the retailer with `?colorDisplayCode=`. A muted "Sizes as of <local date>" line shows
when per-SKU stock was fetched, otherwise "Size availability per colour not available". Initial
selection is the first colour with an in-stock size; the server-rendered baseline (no JS) shows
product-wide stock. Then the Chart.js price history (180 days), drawn stepped because a price
holds until the check that found a new one; a history of one check is drawn as a dot. Error
pages (404/500/503) reuse the base shell.

## Images

Thumbnails and hero images are requested from the retailer's CDN at display size
(`Source.image_url`; 320px for thumbnails and cards, 720px for the hero and swatch images), not
at the stored full size.

Segmented control "Images: S / M / L" (48 / 96 / 160 px thumbnails, `object-fit: contain`, rounded
tinted background; rows grow with the thumbnail; 48 / 64 / 96 px at 720px and below). Stored in
`localStorage` as `pp.thumbs`, applied as `data-thumbs` on `<html>` at the top of `app.js`
(deferred, so a one-frame flash is possible); default `m`. CSS:
`html[data-thumbs=s|m|l] { --thumb: … }`.

## Visual design

The site wears hoangmnguyen.com's light "glass" theme and a dark sibling of it: a pale green or
green-charcoal background with soft gradients and a topographic line pattern, translucent
blurred surfaces, Fraunces for headings, Inter for text and JetBrains Mono for prices (all three
self-hosted under `static/fonts/`). Light is the default; the "Dark mode" switch stores the
choice in `localStorage` (`pp.theme`), and `theme.js`, loaded before the stylesheets, puts it on
`<html data-theme>` before the first paint. Retailer colours are reserved for small brand
markers. Keep price columns aligned, distinguish unavailable stock without relying only on
colour, and preserve visible keyboard focus and live-region feedback.

[app.css](../src/pricepulse/api/static/app.css) owns colours, spacing, typography and responsive
rules as tokens per theme; [app.js](../src/pricepulse/api/static/app.js) owns client interactions
and reads the chart's colours from those tokens. Do not maintain a second copy of those values
here. When changing the UI, check both themes, keyboard navigation, narrow screens, filter URLs,
stock selection and the server-rendered fallback.
