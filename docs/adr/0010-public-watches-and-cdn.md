# ADR-0010: Public watches with double opt-in, and CloudFront in front of the API

Status: recorded decision; the watch and outbox decisions are superseded by
[ADR-0011](0011-read-only-public-site.md) · Documentation reviewed: 2026-12-19

[Decision index](README.md) · [Current architecture](../architecture.md)

## Context

Turning the portfolio into a small public site raised three questions: how strangers may
subscribe to price alerts without turning the sender into a spam source, how to keep the
database asleep under visitor traffic, and how to do both under $5/month with a domain, TLS
termination and security headers under our control.

## Decision

- **Double opt-in, token links, no accounts.** A watch is created unconfirmed with a random
  `token` (`secrets.token_urlsafe(32)`); the API writes an `outbox/watch_confirm/*.json` object and
  the `mailer` Lambda sends the confirmation (S3 event → SES). Only confirmed watches reach
  `classify_alerts`; every digest sent to a watcher carries a per-product
  `/watches/unsubscribe/<token>` link and the `List-Unsubscribe` / `List-Unsubscribe-Post`
  headers, whose one-click target (`/watches/unsubscribe-all/<token>`) removes every watch of
  the address, since mail clients present it as "unsubscribe from this sender". Confirmation and
  unsubscribe links render a page and mutate on POST (mail scanners prefetch GETs); one-click
  unsubscribe per RFC 8058.
  Abuse limits: unique `(product, email)`, at most 5 unconfirmed watches per email, at most 10
  confirmation mails per hour per client (hashed IP, stored only on unconfirmed rows) and 30 per
  hour overall, enforced under one advisory lock; outbox objects expire after 7 days. Admin
  list/delete stay behind the API key.
- **Outbox instead of sending from the API.** The API Lambda never holds SES permissions and never
  waits on SES; a failed send leaves the object in place for a retry. It is the same
  S3-event pattern the ingestion pipeline already uses.
- **CloudFront as the read cache.** The API marks read pages `Cache-Control: public, max-age=300,
  s-maxage=86400`; CloudFront caches them for a day and `notify` invalidates `/*` after each run.
  Watch, confirm, health and run routes use `Managed-CachingDisabled`. A response headers policy
  adds HSTS, CSP (CDN scripts remain SRI-pinned), `X-Frame-Options`, `nosniff`, referrer policy.
- **Optional custom domain** through ACM (DNS validation) + Route 53 aliases; without a domain the
  distribution serves on `*.cloudfront.net`. All resources are `count`-guarded by `domain_name`.

## Consequences

- Strangers can subscribe safely; the owner's SES reputation is protected by opt-in and unsubscribe.
  SES production access is still required for unverified recipients (README).
- Cache hits avoid Neon; cache misses and uncached routes still reach the API and may wake
  the database. Invalidation makes subsequent reads fetch fresh origin responses.
- A mail scanner that prefetches a confirmation link only sees the confirmation page; the watch is
  confirmed by the reader pressing the button.
- Cost: CloudFront and ACM are free at this traffic; a hosted zone is $0.50/month; WAF was rejected
  ($5+/month) — rate limiting is left to API Gateway's default throttling.
