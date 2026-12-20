# ADR-0011: A read-only public site — no public watches; the API reads as `app_ro`

Status: accepted · Date: 2026-12-19

[Decision index](README.md) · [Current architecture](../architecture.md)

Supersedes the watch and outbox decisions of [ADR-0010](0010-public-watches-and-cdn.md) and the
"one DB role for the API" decision of
[ADR-0005](0005-history-derived-discount-and-single-db-role-for-api.md). Their other decisions
(CloudFront as the read cache, the optional domain, the discount definition) stand.

## Context

ADR-0010 let strangers subscribe to price alerts by email: double opt-in, an S3 outbox drained
by a `mailer` Lambda, abuse budgets, one-click unsubscribe and admin routes behind an API key.
The `watch` table was the one table raw payloads cannot rebuild, so a daily `backup` Lambda
dumped it (ADR-0009). Because `/v1/watches` wrote, ADR-0005 kept the API on the read-write
database role.

A review of the site in December 2026 put shoppers first. The owner's words for the first
screen: "show me the best real deals that have price drops in the last 2 weeks". It found two
things about the watch:

- It was awkward to use. The email was retyped for every product, no page listed a person's
  watches, a watch could only be created from a product page, and "Min % drop" was measured
  from the 90-day peak without the form saying so.
- Its delivery was unverified. The repository documented only the SES sandbox and recorded no
  production-access request, yet `POST /v1/watches` answered 202 and the page said "Check
  <email> for a confirmation link" whether or not SES could deliver to that address. A rejected
  send was silent to the visitor.

It was also the only reason the public API wrote to the database and the only reason the
system stored strangers' email addresses.

## Decision

- **Remove the public watch and replace it with nothing.** The routes, the `watch` table, the
  `watch_hit` alert kind, the `mailer` and `backup` functions, the outbox trigger, the backup
  schedule and the API key are gone. Considered and rejected: keeping it as it was, improving
  it (a target price and a "My watches" page), and a "Saved" list kept in the browser.
- **The owner's daily digest stays**: `process` → `notify` → SES, to `ALERT_RECIPIENTS` only,
  with the `new_deal`, `price_drop` and `retailer_flag` alerts.
- **The API connects as `app_ro`.** Every route is a GET and CloudFront forwards only GET and
  HEAD. That the public API cannot modify data is now enforced by PostgreSQL grants; the
  per-request `READ ONLY` transaction stays as a second guard.

## Consequences

- The database holds no personal data, and every table can be rebuilt by replaying raw
  payloads. `prevent_destroy` on the Neon project stays: raw payloads expire after 365 days,
  so older price history cannot be rebuilt.
- Migration `0009_drop_watch` deletes every stored watch and `watch_hit` alert. The last
  `backup/watch/` dumps and outbox objects in the raw bucket expire on their own (35 and 7
  days); the lifecycle rules stay for that reason.
- Five functions instead of seven. Mail goes only to the configured recipients, which are
  verified SES identities, so the sandbox is sufficient.
- `app_ro` must be able to read every relation the API queries. `scripts/bootstrap_db.sh`
  grants that through default privileges and the summary migration grants the view explicitly;
  the recovery for a `permission denied` is in the [runbook](../RUNBOOK.md#database).
- The repository no longer demonstrates a commit-then-outbox mail flow, double opt-in, abuse
  budgets under an advisory lock, one-click unsubscribe (RFC 8058) or the backup and restore of
  data that cannot be derived. That code remains in the history up to commit `47e9444`.
