# ADR-0007: Data access etiquette — robots.txt, rate limits, minimal footprint

Status: recorded decision; amended 2026-12-20 (last section) · Documentation reviewed: 2026-09-07

[Decision index](README.md) · [Current architecture](../architecture.md)

## Context

The project fetches public product listings from two retailers' JSON endpoints for personal,
non-commercial price tracking.

## Decision

- Honour `robots.txt`: UNIQLO disallows the filter query parameters (`flagCodes`,
  `categoryIds`, `priceRanges`, `storeId`, ...), so the adapter sends only `path`, `limit`,
  `offset` and filters client-side. IKEA's search host allows everything.
- Identify ourselves: `User-Agent: pricepulse/0.1`. (UNIQLO's edge resets connections for
  agents containing a URL or parenthetical, so the UA is the bare product token.)
- Be light: one run per retailer per day, a fixed 500 ms pause after every request, bounded
  retries (3 attempts, exponential backoff, only on 429/5xx/transport errors). Measured on
  2026-09-07: IKEA makes 6 requests per run; UNIQLO makes ~1,320 (18 list pages plus one stock
  (`l2s`) call per product/price group for a catalog of ~1,300 current products), spread over
  ~6 minutes by the pause across 3 worker threads.
- Store only what the feature needs: product id, name, category, URL, image URL, prices, sale
  flags and tags, retailer labels (last chance, in-store only), and per-colour size
  availability. No images, reviews, or personal data are downloaded or mirrored.

## Consequences

- Both retailers could change or restrict these endpoints at any time; the raw payloads in S3
  preserve history and the adapters are isolated behind `Source.fetch/parse` so a change is a
  change isolated primarily to the adapter and its fixtures/tests.
- UNIQLO's per-SKU stock stage is the run's cost: ~6 minutes of a 15-minute `scrape` timeout,
  which caps the catalog this design can cover at roughly 5,000 pairs per retailer per run.

## Amendment, 2026-12-20: IKEA stock per store

The text above is the decision as first recorded. Its rules stand; this is what they now cover.

- **The IKEA adapter may ask its product pages again, once per configured store.** With
  `store` in the request, the same search endpoint returns IKEA's stock at that store
  ([retailer notes](../retailers.md)). The search host's `robots.txt` still allows
  everything, and the pause after each request and the retry policy are unchanged.
- **Every US store is asked, three at a time.** The first draft of this amendment capped the
  list at eight stores and recorded asking every US store as not light. The owner reversed
  that the same day: stock is only useful for the stores a visitor can reach, and those differ
  per visitor. On 2026-12-20 a run made 7 requests for prices and 372 for 62 stores, in about
  five minutes. That is fewer requests than UNIQLO's daily ~1,320, but each answer is a page of
  about 5 MB: some 1.9 GB of JSON a day, 54 times the requests of the price pages alone. This
  is the heaviest thing PricePulse asks of a retailer, and it is accepted as such. What bounds
  it: at most 80 stores, three requests in flight, ten minutes for the whole stage, and
  stopping after three failed stores instead of retrying through the list.
- **The stock responses are not stored.** A page is about 5 MB and a run fetches about 370 of
  them, so the raw payload keeps one status per product and store. The price pages are still
  stored whole.
- **One more thing is stored per product and store:** IKEA's status and its sentence for it.
- **No ZIP code is sent (since 2026-12-22).** For two days every store request also carried
  one configured ZIP code, and IKEA's home-delivery status for it was kept per product. The
  owner withdrew that: no specific ZIP code is to be looked up, and the site is to say only
  whether delivery is available. Without a ZIP code IKEA says nothing about delivery, so
  "available" means that IKEA sells the product online
  ([retailer notes](../retailers.md), "IKEA delivery").
- **`api.ingka.ikea.com` stays unused.** It answers for every store at once, with quantities,
  but its `robots.txt` disallows everything.
