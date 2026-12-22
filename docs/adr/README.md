# Architecture decisions

[Documentation home](../../README.md#documentation) · [Current architecture](../architecture.md)

These records explain design choices and tradeoffs. Review dates identify documentation review,
not original acceptance dates, which were not recorded consistently. Current source and
configuration define deployed behavior; dated cost/workload evidence lives in
[measurements](../measurements.md). Numbering gaps are retained rather than renumbering records.

| Record | Status |
| --- | --- |
| [ADR-0001: Serverless (Lambda + API Gateway) over containers](0001-serverless-over-containers.md) | Recorded decision |
| [ADR-0004: Monthly range partitioning and a materialized summary view](0004-partitioning-and-materialized-summary.md) | Recorded decision |
| [ADR-0005: History-derived discounts; one DB role for the API](0005-history-derived-discount-and-single-db-role-for-api.md) | Recorded decision; API role superseded by ADR-0011 |
| [ADR-0006: GitHub OIDC deploy role scope](0006-github-oidc-deploy-role-scope.md) | Recorded decision; amended 2026-11-07 |
| [ADR-0007: Data access etiquette — robots.txt, rate limits, minimal footprint](0007-respecting-robots-and-rate-limits.md) | Recorded decision; amended 2026-12-20 and 2026-12-22 |
| [ADR-0008: PostgreSQL, not DynamoDB](0008-postgresql-not-dynamodb.md) | Recorded decision |
| [ADR-0009: Neon (serverless PostgreSQL) instead of Aurora Serverless v2](0009-neon-instead-of-aurora.md) | Recorded decision |
| [ADR-0010: Public watches with double opt-in, and CloudFront in front of the API](0010-public-watches-and-cdn.md) | Recorded decision; watches superseded by ADR-0011 |
| [ADR-0011: A read-only public site — no public watches; the API reads as `app_ro`](0011-read-only-public-site.md) | Accepted 2026-12-19 |

For a new decision, record its date, status, context, decision and consequences. When replacing
a decision, link the successor and mark the old record superseded instead of rewriting its history.
