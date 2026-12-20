# ADR-0007: Data access etiquette — robots.txt, rate limits, minimal footprint

Status: recorded decision · Documentation reviewed: 2026-09-07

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
