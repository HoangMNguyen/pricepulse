# PricePulse repository map

Read `.omp/RULES.md` at task start and retain its requirements throughout the session.

## Purpose and flow

IKEA US offers/last-chance and UNIQLO US catalog tracker: price history and deals, with a
daily email digest for the owner. Python >=3.14, uv, FastAPI/Jinja2/HTMX, SQLAlchemy Core,
PostgreSQL 16 (Neon on AWS), Python 3.14 arm64 Lambda, Terraform >=1.10.

EventBridge Scheduler → scrape → raw gzip JSON in S3 → process → PostgreSQL observations,
alerts and materialized summary → Lambda success destination → notify → SES and CloudFront
invalidation. CloudFront → API Gateway → FastAPI serves pages/API: GET routes only, no
public writes (ADR 0011). Local CLI calls the same services using directory-backed storage.

## Code map

All paths in this list are under `src/pricepulse/`:

- `domain/`: I/O-free models and Decimal pricing arithmetic.
- `sources/base.py`: adapter contract; `fetch` does network I/O, `parse` is pure.
  `sources/__init__.py` registers adapter metadata; ingestion creates source rows.
- Keep business logic in `services/`; `cli.py`, `lambda_handlers/` and API routes delegate.
- `db/repo.py`: ingestion SQL; `api/queries.py`: read model. Use explicit SQL via `text()`,
  not ORM models.
- `db/engine.py` and `config.py`: cached settings/engine; `DATABASE_URL` takes precedence
  over `DATABASE_URL_SSM`. Local/test use pooling; dev/prod use `NullPool`.
- `api/app.py`, `api/deps.py`: app, caching and connections. API uses `app_ro` on AWS and
  read-only transactions. CSP forbids inline CSS/JS and event handlers;
  use `api/static/` for assets and `api/templates/` for HTML. CloudFront adds the CSP
  (`infra/envs/dev/cdn.tf`), so a local server does not enforce it.

## Commands (repository root)

```sh
uv sync --locked
cp .env.example .env                 # only if .env does not exist
make up                             # Docker Compose PostgreSQL on :5433
make migrate                        # uv run alembic upgrade head
make serve                          # reload server on :8000
uv run pricepulse run --source ikea  # live scrape + process; also accepts uniqlo
make test-unit                      # pytest excluding integration
make test                           # uv run pytest -q; requires PostgreSQL
make lint                           # Ruff check and format --check
make fmt                            # Ruff fixes
make build                          # Linux/zip required; build/{app,layer}.zip
make down
make tf-plan                        # terraform -chdir=infra/envs/dev plan
make tf-apply                       # terraform -chdir=infra/envs/dev apply; requires authorization
```

`make lint test` is required before pushing. Integration fixtures in `tests/conftest.py`
reset `pricepulse_test` on :5433 (migrations and table truncation);
`TEST_DATABASE_URL` must name a `*_test` database. Unit tests need no DB.
For infrastructure checks, read `.github/workflows/ci.yml` (Terraform and Checkov);
for packaging changes, read `scripts/build_lambda.sh`.

## Change routing

- Money: `Decimal` / `NUMERIC(10,2)`; time: UTC / `TIMESTAMPTZ`.
  For pricing changes: `src/pricepulse/services/ingest.py`, `src/pricepulse/db/repo.py`,
  `alembic/versions/0012_summary_v6.py`, `tests/unit/test_classify.py`,
  `tests/integration/test_recent_drops.py`.
  Display discounts use list price or prior 90-day mode; drop alerts require a price
  fall since the previous observation, measured against the prior 90-day peak; recent drops
  (`drop_kind`, `dropped_at`) come from the price run in the summary view; an absence starts
  no run for a last-chance product.
- For ingestion changes, read `docs/architecture.md` and `tests/integration/test_ingest.py`.
  Raw-key claims make retries idempotent; chronology follows payload `fetched_at`, not run ID.
  Keep `RUN_LEASE_S` equal to the process Lambda timeout in `infra/envs/dev/functions.tf`.
- For schema/role changes, read `alembic/versions/`, `scripts/bootstrap_db.sh`,
  `tests/integration/test_roles.py` and ADRs 0004/0005/0009/0011 in `docs/adr/`.
  Migrations are hand-written `op.execute` SQL with uppercase keywords; no autogenerate
  or squashing deployed revisions.
- For digest/mail changes, read `src/pricepulse/services/digest.py`,
  `src/pricepulse/services/mail.py`, `src/pricepulse/services/notify.py` and
  `tests/unit/test_digest.py`: mail goes to `ALERT_RECIPIENTS` only; there is no public
  sign-up and no write route (ADR 0011).
- For retailer changes, read `docs/retailers.md`,
  ADR 0007, `src/pricepulse/sources/http.py`, `tests/unit/test_sources.py` and `tests/fixtures/`.
- For IKEA stock per store (`IKEA_STORES`, every US store in
  `infra/envs/dev/dev.auto.tfvars`): the stock stage in `src/pricepulse/sources/ikea.py`
  (parallel store passes, `STOCK_BUDGET_S` inside the scrape Lambda timeout), `replace_stock`
  in `src/pricepulse/db/repo.py`, `alembic/versions/0011_product_stock.py`,
  `_STOCK_IS_CURRENT` in `src/pricepulse/api/queries.py` and `src/pricepulse/domain/places.py`.
  A store nobody asked about, or that went unanswered in the last run, is unknown: never show
  or filter it as out of stock. A list never carries every store per product: only the
  stores asked for with `stock=`. No ZIP code is sent to IKEA, so nothing is known about
  delivery to an address: "Delivery" on the pages means the retailer sells the product online
  (`Source.online_sale_known`, no `in_store_only` label; `row_to_dict` in `api/queries.py`).
- For UI/filter/cache changes, read `docs/ui-design.md`, `src/pricepulse/api/queries.py`,
  `src/pricepulse/api/routes/dashboard.py`, `src/pricepulse/api/app.py`,
  `src/pricepulse/domain/sizes.py`, `infra/envs/dev/cdn.tf` and
  `tests/integration/test_api.py`.
- For deployment read `docs/deployment.md`; for recovery read `docs/RUNBOOK.md`;
  infrastructure lives in `infra/bootstrap/`, `infra/modules/`, `infra/envs/dev/`.
- For commits/architecture changes: `docs/CONTRIBUTING.md` (Conventional Commits and ADRs).
