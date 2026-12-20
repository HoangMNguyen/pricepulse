# ADR-0004: Monthly range partitioning and a materialized summary view

Status: recorded decision · Documentation reviewed: 2026-09-07

[Decision index](README.md) · [Current architecture](../architecture.md)

## Context

`price_observation` is append-only time series (~1,600 rows/day, ~600k/year). The read side
needs "current price, reference price, discount %" per product with sorting by discount — a
query that touches the latest row per product plus a 90-day aggregate.

## Decision

- `price_observation` is `PARTITION BY RANGE (observed_at)` with monthly partitions created
  on demand by `ensure_price_partition(ts)`; boundaries are fixed in UTC so the layout is
  independent of the server timezone.
- `product_price_summary` is a materialized view (one row per product) refreshed
  `CONCURRENTLY` at the end of every ingestion run. Reference price = retailer list price when
  present, else the 90-day `mode()` of prior observations (ties → lowest, i.e. conservative).
  The baseline excludes the current observation so a fresh drop is measured against what the
  item used to cost. "Prior" and "current" follow the run's `observed_at` (the payload's fetch
  time), never the processing order, so a replayed older payload cannot become the latest row.
- The three DDL-ish operations — `ensure_price_partition`, `refresh_price_summary`,
  `prune_price_partitions` — are `SECURITY DEFINER` functions with a fixed `search_path`,
  executable by `app_rw`, because the app role has DML rights only (see
  `scripts/bootstrap_db.sh`).

## Consequences

- At this volume partitioning is demonstrative, but it makes retention a `DROP TABLE`
  (`prune_price_partitions(keep_months)`, 13 months by default, run after every refresh) and
  keeps the latest-row lookup (`ORDER BY observed_at DESC LIMIT 1` per product) within one
  partition.
- Deals queries are index-only over `(<sort key>, product_id) WHERE is_current` for every
  offered sort (discount, savings, price, newest, ending soon) plus name and category indexes;
  keyset pagination is stable across refreshes because the sort keys are materialized.
- The summary is eventually consistent by design: it reflects the last completed run.
