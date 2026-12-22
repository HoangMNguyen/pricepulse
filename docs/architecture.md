# Architecture

[Documentation home](../README.md#documentation) · [Configuration](configuration.md) · [Runbook](RUNBOOK.md)

## Data flow

1. **Schedule.** EventBridge Scheduler fires `scrape` once per source at the cron in the
   `sources` Terraform variable (today 13:00 UTC `{"source":"ikea"}`, 13:10 UTC
   `{"source":"uniqlo"}`).
2. **Scrape.** `Source.fetch()` walks the retailer's JSON endpoint (IKEA: one discovery request
   plus one request per offer tag, ~1 page, plus up to four sort orders of the last-chance set;
   UNIQLO: 4 gender paths × ≤ 100 items/page, ~18 pages, then one per-SKU stock request per
   (productId, priceGroup) — ~1,300, tagged `role: l2s` — over 3 worker threads).
   Every response is stored verbatim as `raw/<source>/<YYYY-MM-DD>/<HHMMSS>-<id>.json.gz` in the
   raw bucket. IKEA's discovery request is tagged `role: index` and skipped by `parse()`; its
   last-chance pages are tagged `role: last_chance` and parsed like offer pages. With
   `IKEA_STORES` set, IKEA's product pages are asked again once per store for stock, three
   stores at a time; those responses are the exception to "verbatim": the payload's `stock`
   keeps one status per product and store (see [retailers.md](retailers.md)).
3. **Process.** The S3 `ObjectCreated` event invokes `process`, which:
   - upserts the adapter's `source` row (`ensure_source`: code, name, base URL) and claims the key
     in `ingestion_run` (`ON CONFLICT ... WHERE status='failed' OR running past RUN_LEASE_S`) —
     a key that already `succeeded` returns `skipped=true` and does nothing; a key another
     worker is still processing raises, so a retry never reports work it did not do;
   - parses the raw payload into `ProductSnapshot`s (pure function, unit-tested on fixtures) and
     fails the run if fewer than `MIN_PRODUCTS` came back — a broken response is never published
     as an empty catalog;
   - ensures the month's partition exists, upserts `product` (one `unnest` statement per 500
     products; current-state columns only move forward in payload time), reads the previous
     observation and 90-day peak per product **older than the payload's `fetched_at`**, inserts
     `price_observation` rows (`ON CONFLICT DO NOTHING`), classifies alerts (`price_drop` fires
     when the price fell since the previous observation, sized against the peak), records them
     in `alert`, rewrites the source's `product_stock` rows with the payload's stock per store
     and counts them per store into `stock_place`,
     marks the run `succeeded` — all in one transaction;
   - refreshes `product_price_summary` concurrently and prunes partitions older than
     `RETENTION_MONTHS` (autocommit, outside the transaction but inside the same failure boundary:
     an error here marks the run `failed` too);
   - returns `{run_id, source, products_seen, observations_inserted, alerts[], skipped}`.
4. **Notify.** The Lambda Destination (`on_success`) delivers that return value to `notify`,
   which invalidates the CloudFront cache (`/*`), then builds the digest and sends it via SES v2
   to each address in `ALERT_RECIPIENTS`, one call per recipient. After SES
   accepts a digest an empty marker `sent/<run>/<sha256(email)>` is written to the raw bucket;
   a re-invocation (crash retry, manual re-run) skips marked recipients, so nothing is resent
   except the one recipient in flight when a worker died. A rejected recipient is skipped, the
   rest still go out, and the failures are published to the alarms topic (`ALARMS_TOPIC_ARN`)
   instead of raised — a raise would retry the batch.
5. **Read.** CloudFront → API Gateway → `api` (FastAPI via Mangum). Every route is a GET and
   the function connects as `app_ro`, so the public API cannot modify data
   ([ADR-0011](adr/0011-read-only-public-site.md)). `/` is the home page: a search box across
   retailers, the six biggest discounts among each retailer's products that dropped in the last
   14 days, and one card per source; `/?q=<text>` lists the first ten matches per retailer.
   `/?source=<code>` is that retailer's deals page. It opens on products that dropped in the
   last 14 days (`dropped_within=7|30|all` changes the window); the switcher, stats and
   categories come from the `source` table, and the column layout (`list_price` vs `history`)
   from the adapter's `layout` (see [ui-design.md](ui-design.md)). Thumbnails are requested
   from the retailer's CDN at display size (`Source.image_url`). Page CSS/JS (content-hashed
   query string) and the fonts are served from `/static/`, so the CSP has no `'unsafe-inline'`.
   `/robots.txt` and `/sitemap.xml` (`/`, every retailer page, every current
   product) are generated. Read pages carry `Cache-Control: public, max-age=300, s-maxage=86400`,
   so cache hits can be served without waking the database; cache misses still reach the API.
   `/health` and `/v1/runs*` bypass the cache. Every listing read hits
   the materialized summary filtered on `is_current`; sort keys are index-served and pagination
   is a sort-bound keyset cursor. Product pages and history stay reachable for delisted items.
   A listed deal carries the stock at the stores asked for with `stock=<store code>` and how
   many stores have it, read from `product_stock` by primary key; `stock=<store code>` also
   keeps only the deals in stock at any of those stores. A product carries every store.
   Delivery is not stock: the pages say "Delivery" of a product the retailer sells online (no
   `in_store_only` label), for a retailer that says which ones it does not (IKEA).

## Functions

| Function | Trigger | DB user | Memory / timeout | Notes |
| --- | --- | --- | --- | --- |
| scrape | EventBridge Scheduler | — | 2048 MB / 900 s | `on_failure` → SNS; UNIQLO runs ~6–7 min; IKEA with every store ~5 min on a development machine, its stock stage stops itself after 10 min. The memory is for the CPU it brings |
| process | S3 ObjectCreated | app_rw | 1024 MB / 600 s | `on_success` → notify, `on_failure` → SNS; claims serialize duplicate keys, not different runs |
| notify | Lambda Destination | — | 256 MB / 60 s | SES sandbox: recipients must be verified; invalidates CloudFront; `on_failure` → SNS |
| api | API Gateway HTTP API | app_ro | 1024 MB / 29 s | GET routes only, each in a `READ ONLY` transaction |
| migrate | manual / deploy.yml | app_migrator | 512 MB / 300 s | `alembic upgrade head` |

Every asynchronously invoked function (`scrape`, `process`, `notify`) has
`maximum_retry_attempts = 1` and an `on_failure` Destination to the SNS alarms topic; `api` and
`migrate` are invoked synchronously. No function is in a VPC: the database is Neon, reached over
TLS; each function reads its role's connection URL from SSM at cold start.

## Pricing semantics

The displayed discount and an alert's drop percentage answer different questions.

| Concept | Reference | Behavior |
| --- | --- | --- |
| Retailer discount | Retailer list price, when supplied | Compares the current price with the retailer's reference. |
| Displayed discount | List price, otherwise the mode of prior observations in the 90-day window | Zero when there is no usable reference; the current observation is excluded from the baseline. |
| Price-drop alert | Peak price in the 90 days before the payload timestamp | Requires a fall since the previous observation; compares the new price with the peak and `ALERT_MIN_DISCOUNT_PCT`. |
| Recent drop (`drop_kind`) | The price just before the current price run, or the retailer list price | `fell`: lower than the price before. `new`: no earlier observation and below list price. `back`: returned after 7 or more days away, not lower than before, below list price. A last-chance product is never `back`, and an absence does not start a price run for it: its price holds while it is missing from a payload. Drives "Dropped within" and the "Recently dropped" sort. |

For a history of $100 → $80 → $79 within that window, the last observation is a new drop
because $79 is below $80. Its alert percentage is **21% from the $100 peak**, not the 1.25%
change since the last scrape. A retailer list price of $120 does not change that alert.
The displayed discount may differ because it uses a different reference.

A price run is the stretch of observations at the current price. It starts at the latest
observation of the last 90 days whose price differs from the one before it, that follows an
absence of 7 or more days, or that has no predecessor in a 135-day lookback. The summary
exposes it as `price_since` and `price_before`; `dropped_at` is `price_since` when the run began
with a drop, and `repeat_offer` marks a `fell` whose new price was already seen in the 45 days
before it. A product whose price has not changed for 90 days has no `price_since`.

The summary's history window is relative to refresh time (`now()`); alert history is relative
to the payload timestamp. Inspect [summary SQL](../alembic/versions/0012_summary_v6.py),
[alert classification](../src/pricepulse/services/ingest.py) and
[classification tests](../tests/unit/test_classify.py) before changing these semantics.
Money uses `Decimal`/`NUMERIC`, with percentages rounded to one decimal place.

## Schema

- `source` — one row per retailer adapter, created on the adapter's first run (`id` is an
  identity column since 0005; ids 1–2 were seeded).
- `product` — one row per retailer SKU, `UNIQUE (source_id, external_id)`, trigram index on name.
  `variants JSONB` (since 0006) is the retailer's current colour/size listing —
  `{"colours": [{code, name, image, chip, sizes?: [name, ...]}], "sizes": [{code, name,
  in_stock}], "lengths"?: [...], "colour_total", "stock_at"?}` — `colours[].sizes` is the
  in-stock size names for that colour and `stock_at` the payload's `fetched_at`, both present
  only when per-SKU stock was fetched (UNIQLO); without it every listed size is `in_stock`.
  NULL when the retailer exposes none (IKEA). The deals `size=` filter is jsonb containment on
  `{"sizes": [{"name", "in_stock": true}]}`; `labels JSONB` is the list of availability markers
  (`last_chance`, `in_store_only`, `in_store_offer`, `xl_store_only`, `online_only`,
  `select_variants`, `coming_soon`; vocabulary in `domain/models.py`). Both are current-state
  columns overwritten by every upsert, like `name` and `image_url`, and are read through a PK
  join from the summary —
  they are not part of the materialized view or of `price_observation`. `subtitle` (since 0010)
  is the retailer's variant text (IKEA: design and measurements, `white, 14 1/8x27 1/2 "`), NULL
  when the retailer has none; it tells apart rows that share a name and is searched with it.
- `product_stock` (since 0011) — what a retailer said about a product at a place, which is a
  store, PK `(product_id, place)`: `place` is the retailer's store code, `place_name` the
  store's name, `status` one of `in_stock`, `low`, `order`, `out`, `not_sold`, `note` the
  retailer's own sentence, `checked_at` the payload's `fetched_at`. Until 0013 a `delivery`
  place held IKEA's delivery status for one ZIP code, with a `limited` status the check
  constraint still admits. It mirrors the newest payload per source and keeps
  no history: each run upserts its own rows and then deletes the source's older ones, and a
  payload older than the source's newest succeeded run writes none. Every run therefore
  updates every row (about 169,000 with 62 stores), so the table's pages are left half empty
  (`fillfactor = 50`): the new version fits beside the old one, the index is left alone and
  the table stays its size without waiting for a vacuum. Reads also count a row only for a
  current product and only when `checked_at` is not older than the product's latest
  observation, so a place without an answer in the last run is unknown rather than stale. A
  place nobody asked about has no row. Only IKEA fills it, when stores are configured.
- `stock_place` (since 0011) — per source the places of its latest stock, PK
  `(source_id, place)`, with the place's name and how many products are in stock there.
  Ingestion rewrites it from `product_stock` in the same transaction; the "In stock at"
  filter lists its options from it without scanning the stock rows.
- `ingestion_run` — one row per raw object key (`UNIQUE`), status machine `running → succeeded | failed`;
  `observed_at` is the payload's `fetched_at` and defines run chronology (ids only reflect
  processing order).
- `price_observation` — `PARTITION BY RANGE (observed_at)`, monthly, PK `(product_id, observed_at)`.
- `alert` — what each run raised (`UNIQUE (run_id, product_id, kind)`; kinds `new_deal`,
  `price_drop`, `retailer_flag`).
- `product_price_summary` — materialized: latest observation, previous price, 90-day baseline,
  `discount_pct`, `savings`, `first_seen_at`, `source` (code), `is_current` and, since 0010, the
  price run (`price_since`, `price_before`, `drop_kind`, `dropped_at`, `repeat_offer`); the
  sort/filter indexes are partial on `WHERE is_current`, plus the unique `product_id` index that
  `REFRESH … CONCURRENTLY` needs.
  - `is_current` means "the product's latest observation came from its source's latest
    *succeeded* run by `observed_at`". IKEA's feed is offers and last-chance items only, so an
    item that leaves the feed must leave the deals list instead of lingering with its last sale
    price. Replaying an older raw object later cannot un-current anything: chronology is the
    payload's timestamp, not the run id.
    Consequence: if an adapter ever runs more than once a day, products missing from the newer
    run become non-current until the next run that lists them — accepted.
- Helpers: `ensure_price_partition(timestamptz)`, `refresh_price_summary()`,
  `prune_price_partitions(int)` — `SECURITY DEFINER`, fixed `search_path`, EXECUTE granted to
  `app_rw` only; `prune_price_partitions` raises for `keep_months < 1`. Partitions older than
  13 months are dropped after each run.

## Retailer notes

See [retailer adapters](retailers.md) for coverage, price groups and stock representation.

## Failure modes

| Failure | Handling |
| --- | --- |
| Retailer 429/500/502/503/504 or transport error | 3 attempts with exponential backoff (1–8 s); the run fails loudly (alarm) rather than storing a partial payload |
| Retailer changes response shape | `parse()` raises → run `failed` with the error text; raw payload preserved for a fix + retry |
| S3 delivers the same event twice | key already `succeeded` → `skipped=true`, no email; key still `running` inside `RUN_LEASE_S` → the invocation fails (Lambda retries once, then `on_failure` → SNS) rather than reporting a duplicate as done |
| `process` dies mid-run (timeout) | row stays `running`; `RUN_LEASE_S` equals the function timeout, so Lambda's retry (~1 min later) reclaims it |
| Older raw object processed after a newer one (delayed event, manual re-run) | run gets a higher id but an older `observed_at`; `is_current` and the product's current-state columns follow `observed_at`, so nothing is hidden or overwritten |
| Retailer answers with a structurally valid but empty/partial page | `parse()` raises on a page without `items`; below `MIN_PRODUCTS` the run fails before product/observation writes, the previous catalog stays current |
| Post-processing (refresh/prune) fails | run `failed`; Lambda retries once, the retry reclaims it, inserts nothing new (`ON CONFLICT DO NOTHING`) and recomputes the same alerts (previous observations are read `before` the payload's timestamp), so the digest still goes out |
| Neon compute suspended | first connection retried for up to `DB_CONNECT_WAIT_S` (`wait_for_db`); resume ≈ 1 s |
| Cost creep | the account's $5 budget (owned by the account foundations stack, not this one), all logs 14-day retention; Neon Free hard-stops compute at 100 CU-h |
| Scrape silently missing or short | `no-scrape-<source>` (ScrapeRuns < 1/day, missing = breaching) and `low-products-<source>` (ProductsSeen < the source's `min_products`) alarms → SNS |
| Database down | API answers 503 + `Retry-After: 5` (HTML page for browsers); cached pages keep serving from CloudFront |
| Unhandled exception in `api` | branded 500 page for browsers, `{"detail": "internal server error"}` otherwise, `Cache-Control: no-store` |
| SES rejects one digest recipient | that recipient is skipped, the others are sent and marked in `sent/`, one SNS message lists the failures; the operator re-sends by hand (`pricepulse notify --key-json`), and marked recipients are not resent |
| Neon project replaced by a plan | `prevent_destroy` on `neon_project.main`; every table can be rebuilt by replaying raw payloads, which cover the last 365 days, so only older price history would be lost |
| `api` cannot read a relation (`permission denied` for `app_ro`) | uncached requests answer 500; grant as the migrator ([runbook](RUNBOOK.md#database)) |
| Product sells out (per-SKU stock known, no size in stock) | hidden from the default deals list; `include_sold_out=true` shows it; the product page and history stay reachable |
| An IKEA stock request fails after its retries | that store is left out with a warning in the `scrape` log and the run keeps its prices; the store shows no stock until the next run |
| IKEA keeps failing, or answers slowly | after three failed stores, or ten minutes, the stock stage stops asking (`stopped early` in the `scrape` log) and stores what it has, so the payload is written inside the function's timeout |
| `IKEA_STORES` names a code IKEA does not know | IKEA answers without store entries: a warning in the `scrape` log, and that store never appears on the site |

## Adding a retailer

Follow the [adapter extension guide](retailers.md#adding-a-retailer). Recorded workload and
performance evidence belongs in [measurements](measurements.md).

## Local vs AWS

Same code, different settings: `DATABASE_URL` + `RAW_LOCAL_DIR` locally; `DATABASE_URL_SSM` +
`RAW_BUCKET` on AWS. `PRICEPULSE_ENV` is `local|test|dev|prod`; `local`/`test` use a pooled
engine, every other stage is Lambda and uses `NullPool` (one connection per invocation). The CLI
(`pricepulse scrape|process|run|notify|migrate|serve`) calls the same service functions the
Lambda handlers call; `PUBLIC_BASE_URL` defaults to `http://localhost:8000`.
