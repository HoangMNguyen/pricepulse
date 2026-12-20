# Engineering evidence

Where the repo shows each area of backend, database and cloud engineering work.

| Area | Skill | Where |
| --- | --- | --- |
| Python | Typed Python 3.14, uv packaging, pydantic v2 settings/models, httpx, pytest | [`pyproject.toml`](../pyproject.toml), [`src/pricepulse`](../src/pricepulse), [`tests`](../tests) |
| API | FastAPI, OpenAPI, dependency injection, keyset pagination, error mapping, a read-only public surface | [`api/queries.py`](../src/pricepulse/api/queries.py), [`api/routes`](../src/pricepulse/api/routes), [`api/deps.py`](../src/pricepulse/api/deps.py) |
| PostgreSQL design | Normalized schema, CHECK constraints, identity columns, `NUMERIC` money, `TIMESTAMPTZ` | [`alembic/versions/0001_schema.py`](../alembic/versions/0001_schema.py) |
| PostgreSQL performance | Declarative range partitioning, materialized view + `REFRESH CONCURRENTLY`, `DISTINCT ON`, `mode()` ordered-set aggregate, `lag()` window functions, LATERAL joins, trigram index | [`0010_summary_v5.py`](../alembic/versions/0010_summary_v5.py), [`db/repo.py`](../src/pricepulse/db/repo.py) |
| PostgreSQL ops | Role separation, `SECURITY DEFINER` helpers with fixed `search_path`, Alembic discipline, idempotent `ON CONFLICT` upserts | [`scripts/bootstrap_db.sh`](../scripts/bootstrap_db.sh), [`tests/integration/test_roles.py`](../tests/integration/test_roles.py) |
| SQLAlchemy | Core with explicit SQL (`text()`, no ORM); engine lifecycle in Lambda (NullPool, cold-start SSM lookup, resume retry) | [`db/engine.py`](../src/pricepulse/db/engine.py), [`db/repo.py`](../src/pricepulse/db/repo.py), [`api/queries.py`](../src/pricepulse/api/queries.py) |
| Data pipeline | Raw → curated ETL, idempotent reprocessing, fixtures recorded from live APIs | [`services/ingest.py`](../src/pricepulse/services/ingest.py), [`storage/raw.py`](../src/pricepulse/storage/raw.py), [`scripts/record_fixtures.py`](../scripts/record_fixtures.py) |
| AWS compute | Lambda (arm64, layers, Destinations, event sources), API Gateway HTTP API, EventBridge Scheduler | [`infra/envs/dev/functions.tf`](../infra/envs/dev/functions.tf), [`api.tf`](../infra/envs/dev/api.tf), [`scheduling.tf`](../infra/envs/dev/scheduling.tf) |
| AWS data | S3 events + lifecycle as the durable raw layer; database replayable from it | [`storage.tf`](../infra/envs/dev/storage.tf), [`services/ingest.py`](../src/pricepulse/services/ingest.py) |
| Secrets & least privilege | SSM-held per-role connection URLs (SecureString + KMS, one parameter per database role), least-privilege DB roles on a managed provider, cost/latency-driven database migration with measured evidence | [`database.tf`](../infra/envs/dev/database.tf), [`scripts/bootstrap_db.sh`](../scripts/bootstrap_db.sh), [ADR-0009](adr/0009-neon-instead-of-aurora.md) |
| AWS security | Per-function IAM, per-parameter `ssm:GetParameter`, OIDC for CI with a deploy role scoped by name, tag or id under a permissions boundary, encryption at rest, SES sandbox | [`iam_github.tf`](../infra/envs/dev/iam_github.tf), [`iam_github_deploy.tf`](../infra/envs/dev/iam_github_deploy.tf), [`modules/lambda_function`](../infra/modules/lambda_function) |
| AWS ops | SES, SNS, CloudWatch alarms, Powertools structured logs + EMF metrics | [`observability.tf`](../infra/envs/dev/observability.tf), [`lambda_handlers`](../src/pricepulse/lambda_handlers) |
| IaC | Terraform ≥ 1.10, S3 backend with native lockfile, modules, Checkov checks and documented suppressions | [`infra`](../infra) |
| CI/CD | GitHub Actions with a Postgres service container; plan/apply via OIDC; migration gate | [`.github/workflows`](../.github/workflows) |
| Reliability | Retries with backoff, idempotency keys, stale-run reclaim, on-failure destination, runbook | [`sources/http.py`](../src/pricepulse/sources/http.py), [`db/repo.py`](../src/pricepulse/db/repo.py), [`RUNBOOK.md`](RUNBOOK.md) |
| Cost engineering | Documented cost table, scale-to-zero DB, no NAT | [Measurements](measurements.md), [ADR-0009](adr/0009-neon-instead-of-aurora.md) |
| Communication | ADRs, architecture doc, OpenAPI, this document | [`docs`](.) |
