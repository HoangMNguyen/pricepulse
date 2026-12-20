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
