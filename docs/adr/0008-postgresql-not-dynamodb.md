# ADR-0008: PostgreSQL, not DynamoDB

Status: recorded decision · Documentation reviewed: 2026-09-07

[Decision index](README.md) · [Current architecture](../architecture.md)

## Context

The workload is small and its access patterns are fully known: ~1,600 append-only price
observations per day; reads are top-N products by discount with a few filters, one product's
history over a time range, per-source counts, and tiny watch/run tables. That profile fits
DynamoDB well, and DynamoDB would be operationally simpler than a relational database. The
question was raised after the first deployment; this records the comparison and the decision.

## Comparison

| | PostgreSQL (chosen) | DynamoDB on-demand |
| --- | --- | --- |
| Monthly cost | $0 on Neon Free ([ADR-0009](0009-neon-instead-of-aurora.md)) | ≈ $0.03 (50k writes/month; storage inside the always-free 25 GB) |
| Networking | None: every function outside a VPC, TLS to Neon's public endpoint | None; every function outside a VPC with an IAM policy on the table |
| Auth & roles | Per-role connection URLs in SSM SecureString, `app_migrator`/`app_rw`/`app_ro`, `SECURITY DEFINER` helpers | IAM on the table (optionally key-scoped conditions) |
| Schema evolution | Alembic migrations, partitions, materialized view, `migrate` Lambda | No migrations; key design fixed up front |
| Cold path | ≈ 1 s Neon resume + Lambda init; CloudFront serves cached pages regardless | Lambda init only (milliseconds to the store) |
| Deals: order by discount + filters | Indexed materialized view | GSI `PK=source|ALL`, `SK=discount_pct#product_id`; `min_discount` as a range; `flagged_only` via sparse GSI or filter |
| History for one product | Range scan on `(product_id, observed_at)` partition | Natural fit: `PK=PRODUCT#id`, `SK=OBS#ts` |
| 90-day mode / min / max baseline | One SQL statement (`mode() WITHIN GROUP`, `LATERAL`), refreshed concurrently, redefinable without touching data | Computed in application code at write time and denormalized into the product item; changing the definition means a backfill job |
| Name search | `ILIKE` on a trigram index | Not supported; `Scan` + `contains` works at 1.6k items and stops working at scale, or add OpenSearch |
| Ad-hoc questions | `psql`, any query | Export to S3 + Athena |
| Idempotent run claim | `INSERT … ON CONFLICT … WHERE status = 'failed' OR lease expired` | `PutItem` with `ConditionExpression` (arguably cleaner) |
| What it demonstrates | Relational design, partitioning, materialized views, role/privilege model, secrets handling | Single-table modelling, GSIs, conditional writes |

## Decision

Keep PostgreSQL (on Neon, ADR-0009).

The deciding factor is the project's purpose, not the workload: it exists to demonstrate
relational design and operations for backend/database roles. DynamoDB would remove a third of
the infrastructure — and with it the partitioning, materialized summary, privilege model and
migration discipline that are the substance of the portfolio. Secondary reasons: the discount
definition lives in one SQL statement and can be changed without a backfill; name search and
ad-hoc analysis come for free.

## Consequences

- Accepted: a ≈ 1 s database resume on the first uncached request after idle, a 0.5 GB storage
  ceiling and no SLA on the free plan (ADR-0009).
- The store is behind `pricepulse.db.repo` and `pricepulse.api.queries`; a DynamoDB backend
  could be added behind those interfaces if a target role calls for it.
- If cost ever mattered more than the showcase, the cheapest credible move is not DynamoDB but
  turning the schedules off or `terraform destroy`.
