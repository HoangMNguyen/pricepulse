# ADR-0001: Serverless (Lambda + API Gateway) over containers

Status: recorded decision · Documentation reviewed: 2026-09-07

[Decision index](README.md) · [Current architecture](../architecture.md)

## Context

The workload is two short daily batch jobs (one run per retailer: ~6 requests for IKEA,
~1,320 for UNIQLO, ~1,600 observations) plus a low-traffic read site. The budget is AWS Free
Plan credits (~$0/month target). The project exists to demonstrate production judgement for
backend/database and cloud roles.

## Decision

Run everything on Lambda (Python 3.14, arm64): EventBridge Scheduler → `scrape`, S3 event →
`process`, Lambda Destination → `notify`, S3 event → `mailer`, EventBridge Scheduler → `backup`,
API Gateway HTTP API → `api` (FastAPI via Mangum), and a CI-invoked `migrate`. No ECS, no EC2,
no containers in production. Docker is used only for the local Postgres.

## Consequences

- Idle compute cost is minimized; decommissioning must account for database deletion
  protection and separate bootstrap state (see the [runbook](../RUNBOOK.md#tear-down)).
- Cold starts (~1–2 s) and the database resume (≈ 1 s on Neon, ADR-0009) are acceptable for a
  batch job and a small public site that CloudFront serves from cache between runs (ADR-0010).
- The code is deliberately runtime-agnostic: every handler is a thin wrapper over
  `pricepulse.services`, so moving to a container is a packaging change, not a rewrite.
- Kubernetes/ECS operations are not part of this project.
