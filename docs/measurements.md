# Cost and performance measurements

[Documentation home](../README.md#documentation)

This is the previously recorded **2026-09-07** deployment snapshot, not a current pricing
quote or a new measurement. The documentation reorganization did not rerun billing queries,
benchmarks or scrapes. Raw billing exports and benchmark samples are not included in this
repository; treat reported measurements accordingly.

The snapshot predates [ADR-0011](adr/0011-read-only-public-site.md): the outbox, the
confirmation mail and the `mailer` and `backup` functions it counts no longer exist. The $5
budget it mentions now belongs to the account foundations stack rather than this one.

## Recorded workload and cost


Estimated from the account's Cost Explorer and free-tier usage as of 2026-09-07 (the account's
12-month free tiers have expired; only always-free allowances apply). Workload assumed: one
scrape per retailer per day — 6 IKEA and 1,320 UNIQLO requests — over 2,165 current / 2,194
IKEA and 1,302 / 1,361 UNIQLO products, ~10k origin requests and ~60 emails a month. The August
2026 bill was $0.001 unblended: the Route 53 zone was created in September and first appears on
that month's bill, so the table stays an estimate.

| Item | Basis | Monthly |
| --- | --- | --- |
| Route 53 hosted zone for the subdomain | $0.50/zone; alias queries to CloudFront are free | **$0.50** |
| API Gateway HTTP API | ~10k origin requests (cache misses + uncached routes) at $1/M | $0.01 |
| S3 raw + outbox | ~45 MB/month growth, 365-day retention, ≤ 0.5 GB at $0.023/GB | $0.01 |
| SES | ~60 digests + confirmations at $0.10/1k | $0.01 |
| Lambda | ~5k GB-s, ~15k invocations vs. always-free 400k GB-s / 1M | $0 |
| CloudFront + ACM | always-free 1 TB, 10M requests, 1,000 invalidation paths (≈ 60 used) | $0 |
| CloudWatch | 8 custom metrics / 6 alarms (10/10 free), ~50 MB logs (5 GB free) | $0 |
| EventBridge Scheduler, SNS, SSM + KMS, Budgets, data transfer | inside always-free allowances | $0 |
| Neon Free | ≈ 10–25 of 100 included CU-hours, 35 MB of 0.5 GB storage | $0 |
| **Total** | | **≈ $0.55** |

Before the move, Aurora Serverless v2 at 0–1 ACU alone cost ≈ $1–3/month and resumed in 5–15 s;
Neon resumes in ≈ 1 s ([ADR-0009](adr/0009-neon-instead-of-aurora.md)). Cold path: api init
≈ 2.3 s averaged over 120 cold starts in the week to 2026-09-07, then first request ≈ 3 s;
warm 0.1 s; CloudFront serves cached pages regardless.
A $5 AWS Budget with 80 %/100 % notifications guards the account.

## Measurement discipline

For a new snapshot, record the date, commit, region, workload, collection command/tool,
sample count and whether each number is measured or estimated. Keep current workload figures
here rather than duplicating them in architecture and decision documents.

The previous architecture document said approximately 20 IKEA requests per run, while the
README and ADR-0007 recorded six for this snapshot. That discrepancy was not independently
resolved; measure request counts from a complete run before relying on either figure.

No larger-catalog load test is recorded here. Memory, scrape duration, database storage and
summary-refresh duration should be measured before increasing retailer coverage; extrapolated
row-size arithmetic is not a tested capacity limit.

## IKEA run with stock per place, 2026-12-20

Measured once on a development machine (not on Lambda) from the working tree after commit
`f7e0c83`, with `IKEA_ZIP=19145` and the 62 store codes of `dev.auto.tfvars` in `IKEA_STORES`:
`pricepulse scrape --source ikea`, then `pricepulse process` on the stored key into an empty
PostgreSQL 16.

| Figure | Value |
| --- | --- |
| Requests | 379: 7 for prices (discovery, 2 offer tags, 4 last-chance sort orders) and 6 per store for stock, three stores at a time |
| Scrape | 298 s wall time, 629 MB peak resident memory |
| Raw object | 4.82 MB gzip, 44.8 MB JSON, of which `stock` is 8.5 MB (3.91 MB gzip without stock) |
| Products | 2,718, of which 56 are not sold online |
| Process | 6.5 s wall time, 288 MB peak resident memory |
| `product_stock` | 168,882 rows for 63 places (delivery and 62 stores); 40 MB with its index |
| Stores that have a product | median 26 of 62; 21 products had no store entry at any store, 20 of them not sold online |

The four last-chance sort orders listed 737, 582, 85 and 24 products the earlier pages had
not, so no page could be skipped in the stock passes that day: six requests per store.

Processing the same payload twice more as later runs updated all 168,882 stock rows each
time, 100% and then 98.7% of them in place (PostgreSQL's HOT updates, which the table's
`fillfactor = 50` leaves room for). The table's heap went from 34.8 MB to 35.7 MB and its
index stayed at 5.5 MB, and each run took under 5 s.

The scrape was not run on Lambda. There its duration depends on the function's CPU share:
decoding about 1.9 GB of JSON is the stage's only heavy computation, which is why the function
has 2048 MB. If Lambda were as fast as the development machine the IKEA run would use about
18,000 GB-seconds a month.

At this size IKEA alone writes about 147 MB of raw objects a month (119 MB without stock),
which the 365-day retention turns into about 1.8 GB held, or $0.04 a month at $0.023/GB. The
September table above assumed 45 MB a month for both retailers, so its S3 line and its total
understate what the raw bucket costs today. UNIQLO's current object size was not measured.
