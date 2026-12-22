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
- **IKEA last chance and in-store labels.** The offers filter lists the current offer tags
  (Family prices; on 2026-12-20 also discontinued items); "while supply lasts" items come from
  `f-last-chance=true`. That endpoint has no offset parameter and its `max` under-reports, so
  the set is fetched as the union of up to four sort orders at the maximum page size
  (`size=1000`) and de-duplicated per `itemNo`. A product with `onlineSellable: false` is kept
  and labelled `in_store_only`: IKEA does not sell it online (56 of 2,718 products on
  2026-12-20). `badge.type == IN_STORE_OFFER_ONLY` maps to `in_store_offer`: the offer price
  applies in stores, which says nothing about where the product is stocked.
- **IKEA stock per store.** Off unless `IKEA_STORES` is set. The search pages carry a
  per-product `availability` when the request has `store` (stock at that store), one store
  per request. So the adapter asks every product page again once per configured store, three
  stores at a time, skipping a page whose products the pass has already covered: six requests
  per store on 2026-12-20, when the price pages took seven and all 62 configured stores
  answered (379 requests in about five minutes).
  A stock response is not stored (a page is about 5 MB). The payload's `stock` keeps, per
  store that answered, its code, its name and each item's entry as `[status, prefix, suffix]`
  (a payload of 2026-12-20 or 21 also holds a delivery status per item, which `parse` does
  not read). A field that is not text is kept as null, and an entry without a text status,
  or a store entry without a store name, is left out. A response that is not a product page
  fails that store's
  pass like a failed request, so an answer of an unexpected shape or type costs a run that
  store's stock, not its prices. Three inputs are accepted as they are, because a price page
  with the same content fails a run the same way: text PostgreSQL cannot store (a NUL
  character, a lone surrogate) and a body nested too deeply to decode.
  `parse` maps IKEA's statuses to `in_stock`, `low`, `order` (order at the store for
  delivery), `out` and `not_sold`, and keeps IKEA's sentence as the note; a status it does
  not know is skipped and logged. The "In stock at" filter accepts `in_stock` and `low`.
  What this can say is bounded by what was asked: the configured stores (at most 80). A
  store that is not configured is unknown, never "out of stock", and so is a product IKEA
  returned no store entry for (21 of 2,718 products had none at any store on
  2026-12-20). A failed stock request does not cost a run its prices: a store whose pass
  fails after its retries is left out with a warning, and after three such stores, or ten
  minutes (`STOCK_BUDGET_S`), the stage stops asking and keeps what it has. A store left out
  shows no stock until the next run. A store code IKEA does not know is answered without
  store entries, which is logged. IKEA publishes no list of store codes on the hosts this adapter
  may use: the configured codes come from a community-maintained list and were each checked
  against IKEA's own answer on 2026-12-20, when 62 of the 63 known US codes answered (716,
  Gaithersburg MD, returned nothing). IKEA's availability API (`api.ingka.ikea.com`: every
  store, with quantities) is robots-disallowed and not used. UNIQLO has no counterpart: its
  store lookup needs `storeId=`.
- **IKEA delivery.** IKEA answers about home delivery only for a ZIP code: with `zip` in the
  request each product carries a delivery entry and the page an "Available for Delivery"
  count, and without it neither. No ZIP code is sent, so the adapter knows only
  `onlineSellable`: whether IKEA sells the product online at all. The pages say "Delivery" of
  a product it does, and one it does not is labelled `in_store_only`.
  That is less than "can be delivered", and the pages do not claim more. One ZIP code was
  sent from 2026-12-20 to 2026-12-22, and on 2026-12-21 IKEA sold 2,665 of the 2,722 tracked
  products online while 799 of those could not be delivered to that ZIP code. Nor does one
  ZIP code stand for another: asked on 2026-12-22 about the same 50 last-chance products,
  IKEA gave Los Angeles (90001) and Houston (77001) a different answer than Philadelphia
  (19145) for 11 of them each, rural Montana (59001) for 14, Chicago (60601) for 27, and
  delivered none to Anchorage (99501). Its "Available for Delivery" count of 1,543
  last-chance items ran from 622 (Montana) to 991 (Los Angeles), with none for Anchorage.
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

1. **Adapter.** Add `src/pricepulse/sources/<code>.py` implementing
   `fetch(self, client, settings)`, `parse(self, raw)` and
   `image_url(self, url, width)` (the CDN's URL for an image at least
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
