# Retailer adapters

[Architecture](architecture.md) · [Access policy](adr/0007-respecting-robots-and-rate-limits.md)

These notes describe the implemented adapters and their coverage limits. Retailer endpoints
can change; validate changes against source, saved fixtures and current access rules.

## Coverage and representation


- **UNIQLO price groups.** Prices are per `(productId, priceGroup)`: when some colours of a style
  are marked down, the retailer lists the style twice — group `00` at the regular price and group
  `01`/`02` with the clearance colours. Each group is its own product (`external_id`
  `E424873-000` for group 00, `E424873-000/01` otherwise; the URL already carries the group), so a
  style can be two rows in the deals list. Group 00's base price becomes the sibling groups'
  `list_price` — the only way UNIQLO exposes an original price; the 90-day baseline remains the
  fallback for everything else. `colors[]`/`sizes[]` on the list feed are stock-filtered by the
  retailer (a listed colour has at least one buyable SKU); `colour_total` counts the chip images,
  i.e. every colour the style has had. Size availability depends on the colour, so a second
  stage calls `/products/{id}/price-groups/{pg}/l2s?withPrices=true&withStocks=true` once per
  pair (3 worker threads, each pausing after a request) and records, per
  colour, the sizes with an `IN_STOCK`/`LOW_STOCK` SKU. The l2s body carries codes only, so
  names are looked up in the list feed's stock-filtered `colors[]`/`sizes[]`: an option sold
  out in every colour has no name and is skipped. A pair whose l2s call fails after retries is
  logged and skipped (the product keeps list-level variants); `robots.txt` allows the path but
  disallows `storeId=`, which is never sent.
- **IKEA last chance and in-store offers.** The offers filter only lists Family prices;
  discontinued "while supply lasts" items come from `f-last-chance=true`. That endpoint has no
  offset parameter and its `max` under-reports, so the set is fetched as the union of up to four
  sort orders at the maximum page size (`size=1000`) and de-duplicated per
  `itemNo`. `badge.type == IN_STORE_OFFER_ONLY` is the only location-bound signal in the public
  API (no store id) and maps to the `in_store_only` label.
- **IKEA subtitles.** Many IKEA rows share a name (one bookcase in several colours and sizes),
  so the adapter stores `validDesignText` and `itemMeasureReferenceText` as the product's
  `subtitle` (`white, 14 1/8x27 1/2 "`). UNIQLO sets none: its colours and sizes are in `variants`.
- **Image sizes.** Both retailers' image CDNs resize on request: IKEA takes `?f=<code>` (`xxxs`
  300px up to `l` 750px) and UNIQLO `?width=<px>`. `Source.image_url(url, width)` builds that URL
  and returns a URL that already has a query string unchanged.
- **IKEA As-is (bargain corner) is out of scope.** The only listing is store-scoped and login-gated
  (`/circular/second-hand/`, app path `*/asisonline/*`), every unit is a one-off reserved for 48 h,
  and both the listing path and its backing API are robots-disallowed (`*/asisonline/*`,
  `*?storeId=*`, `web-api.ikea.com`). Nothing under ADR-0007 can observe it; the public
  last-chance/in-store signals above are used instead.

## Adding a retailer


Retailers share a source contract, but adding one also requires registration, fixtures, tests
and deployment configuration.

1. **Adapter.** Add `src/pricepulse/sources/<code>.py` implementing `fetch(self, client)`,
   `parse(self, raw)` and `image_url(self, url, width)` (the CDN's URL for an image at least
   `width` pixels wide; return `url` unchanged when the CDN cannot resize) plus the metadata the
   rest of the system reads: `code`, `name`, `base_url`
   and `layout` (`"list_price"` when the retailer publishes list prices and offer windows,
   `"history"` when it only flags sales and the baseline is our 90-day history). Set
   `ProductSnapshot.subtitle` when rows can share a name. Register it in
   `sources/__init__.py`, record a fixture with `scripts/record_fixtures.py`, and unit-test
   `parse` on it. Honour the retailer's `robots.txt` (see ADR-0007).
2. **Infra.** Add the code to the `sources` Terraform variable (`infra/envs/dev/variables.tf`
   default, or override it in `dev.auto.tfvars`) with its `schedule` cron and `min_products`
   alarm threshold.
3. **Deploy.** The `source` row is created by `ensure_source` on the first run; the dashboard tab,
   stats, categories, sitemap entries, alarms and schedule follow from the data. The base `.badge`
   style applies to any new code; add a brand colour in `api/static/app.css` if wanted.
